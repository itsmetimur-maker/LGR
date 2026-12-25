"""One atomically replaced encrypted snapshot with a verified three-way merge base.

The cloud folder contains one canonical file. A short-lived sibling temp file is
atomically renamed over it after a complete local write. Dropbox remains transport,
not a distributed lock or delivery receipt; devices must exchange sequentially.
"""
from __future__ import annotations

import contextlib
from collections import Counter
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import uuid
from pathlib import Path

from . import cloud_sync as s, db, repo, modules, sync_payload

NAME = "lifegraph.lgrsync"
MAX_ANCESTORS = 256
RECORDS = {"inbox": ("id", "inbox_nodes", "inbox_id"),
           "discoveries": ("id", "discovery_nodes", "discovery_id"),
           "journal": ("date", "journal_nodes", "date")}
THOUGHT_TABLES = ("thought_branches", "thought_events", "thought_links")
SPECIAL = set(RECORDS) | {v[1] for v in RECORDS.values()} | set(THOUGHT_TABLES) | {
    "checks", "change_log", "settings", "sqlite_sequence",
    "sync_local_meta", "sync_events", "sync_applied", "ai_suggestions",
    "ai_messages", "ai_summaries", "ai_queue",
}
MISSING = object()


def digest(path):
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def base_file(cfg, ident, base_dir: Path | None = None):
    if not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
        raise s.SyncError("Некорректная исходная версия синхронизации.")
    folder = Path(base_dir) if base_dir is not None else cfg.data_dir / "snapshot-sync-base"
    return folder / (ident + ".db")


def remember(cfg, meta, source, *, baseline_path: Path | None = None, base_dir: Path | None = None):
    dest = base_file(cfg, meta["id"], base_dir=base_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists() or s.fingerprint(dest)[0] != meta["hash"]:
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            p = Path(tmp) / "base.db"
            s.snapshot(source, p)
            if s.fingerprint(p)[0] != meta["hash"]:
                raise s.SyncError("Не удалось проверить исходную версию.")
            os.replace(p, dest)
    checkpoint = Path(baseline_path) if baseline_path is not None else s.snapshot_baseline_path(cfg)
    s.atomic_json(checkpoint, {"id": meta["id"], "hash": meta["hash"]})
    # Keep one verified base for this history/provider; recovery copies are independent.
    for p in dest.parent.glob("*.db"):
        if p != dest:
            try:
                p.unlink()
            except OSError:
                pass


def read_current(path, password):
    stamp = digest(path)
    salt, token, offset = s._header(path)
    cipher = s._key(password, salt)
    try:
        meta = json.loads(cipher.decrypt(token))
    except Exception as e:
        raise s.SyncError("Неверный пароль или повреждённый заголовок снимка.") from e
    if not isinstance(meta, dict) or meta.get("single") != 1 or meta.get("parent") is not None:
        raise s.SyncError("Неизвестный формат актуального снимка.")
    if not all(isinstance(meta.get(k), str) for k in ("id","hash","payload","created","device")) or type(meta.get("schema")) is not int:
        raise s.SyncError("Некорректная метаинформация снимка.")
    lineage = meta.get("ancestors")
    if not isinstance(lineage, list) or len(lineage) > MAX_ANCESTORS or any(
        not isinstance(x,list) or len(x)!=2 or not isinstance(x[0],str) or not isinstance(x[1],str)
        for x in lineage):
        raise s.SyncError("Некорректная цепочка актуального снимка.")
    if digest(path) != stamp:
        raise s.SyncError("Облачный файл изменился во время чтения. Повторите обмен.")
    return {"meta":meta,"path":path,"offset":offset},salt,cipher,stamp


def is_provider_conflict_copy(path):
    name = path.name.casefold()
    return "конфликт" in name or "conflict" in name


def database_difference_summary(left, right):
    """Describe differing tables and row counts without exposing user data."""
    with contextlib.closing(sqlite3.connect(left)) as a, contextlib.closing(sqlite3.connect(right)) as b:
        ta, tb = tables(a), tables(b)
        changed = []
        for table in sorted(set(ta) | set(tb)):
            if table not in ta or table not in tb:
                changed.append(f"{table}: таблица есть только в одной версии")
                continue
            ca = Counter(tuple(row) for row in a.execute("SELECT * FROM " + quote(table)))
            cb = Counter(tuple(row) for row in b.execute("SELECT * FROM " + quote(table)))
            removed = sum((ca - cb).values())
            added = sum((cb - ca).values())
            if ta[table] != tb[table] or added or removed:
                changed.append(f"{table}: в копии +{added}/-{removed} строк")
        return changed[:12]


def validate_provider_conflict_copies(folder, current, salt, cipher):
    """Validate Dropbox conflict copies against their original immutable snapshot."""
    copies = sorted(p for p in folder.glob("*" + s.EXT)
                    if p != current["path"] and is_provider_conflict_copy(p))
    if not copies:
        return set()
    handled = set()
    with tempfile.TemporaryDirectory(prefix="lgr-conflict-check-") as tmp:
        checked = {}
        for index, path in enumerate(copies):
            try:
                copy_salt, token, offset = s._header(path)
                if copy_salt != salt:
                    raise s.SyncError("Конфликтующая копия использует другую историю шифрования.")
                meta = json.loads(cipher.decrypt(token))
                if not isinstance(meta, dict) or not all(
                    isinstance(meta.get(k), str) for k in ("id", "hash", "payload", "created", "device")
                ) or type(meta.get("schema")) is not int:
                    raise s.SyncError("Некорректные метаданные конфликтующей копии.")
                candidate = {"meta": meta, "path": path, "offset": offset}
                root_copy = path.name.casefold().startswith("lifegraph ")
                target = current if root_copy else None
                if target is None:
                    canonical = folder / (meta["id"] + s.EXT)
                    if canonical.exists() and canonical != path:
                        original_salt, original_token, original_offset = s._header(canonical)
                        if original_salt != salt:
                            raise s.SyncError("Исходный снимок использует другую историю шифрования.")
                        original_meta = json.loads(cipher.decrypt(original_token))
                        if original_meta != meta:
                            raise s.SyncError(
                                f"Конфликтующая копия «{path.name}» имеет другие метаданные. "
                                "Обе версии сохранены."
                            )
                        target = {"meta": original_meta, "path": canonical, "offset": original_offset}
                if target is None:
                    # An orphaned conflict copy is a candidate history node. The
                    # history scanner below will validate its parent and payload.
                    continue
                # A duplicate ID must identify the exact same encrypted snapshot,
                # not merely a database with an equal logical fingerprint.
                if candidate["meta"]["id"] == target["meta"]["id"]:
                    if candidate["meta"] != target["meta"] or path.read_bytes() != target["path"].read_bytes():
                        raise s.SyncError(
                            f"Конфликтующая копия «{path.name}» использует тот же ID, "
                            "но отличается от исходного зашифрованного снимка. Обе версии сохранены."
                        )
                target_db = Path(tmp) / f"target-{index}.db"
                copy_db = Path(tmp) / f"copy-{index}.db"
                target_key = target["meta"]["id"]
                if target_key not in checked:
                    s.load_payload(target, cipher, target_db)
                    checked[target_key] = target_db
                else:
                    target_db = checked[target_key]
                s.load_payload(candidate, cipher, copy_db)
            except s.SyncError:
                raise
            except Exception as exc:
                raise s.SyncError(
                    f"Не удалось проверить конфликтующую копию «{path.name}». Обе версии сохранены."
                ) from exc
            if s.fingerprint(copy_db)[0] != s.fingerprint(target_db)[0]:
                differences = database_difference_summary(target_db, copy_db)
                detail = "; ".join(differences) if differences else "различается содержимое или версия схемы"
                raise s.SyncError(
                    f"Конфликтующая копия Dropbox «{path.name}» содержит отличающиеся данные: {detail}. "
                    "Автоматический обмен остановлен. Основной файл и конфликтующая копия сохранены."
                )
            handled.add(path.name)
    return handled


def build_ancestors(prior, legacy_head):
    """Keep the original legacy head pinned while bounding recent ancestry."""
    if not prior:
        return []
    lineage = [*prior.get("ancestors", []), [prior["id"], prior["hash"]]]
    if not legacy_head:
        return lineage[-MAX_ANCESTORS:]
    pinned = next((item for item in lineage if item[0] == legacy_head), None)
    if pinned is None:
        raise s.SyncError("Не найдена подтверждённая исходная версия старой облачной истории.")
    recent = [item for item in lineage if item != pinned]
    return [pinned, *recent[-(MAX_ANCESTORS - 1):]]

def publish(folder, source, logical, schema, prior, salt, cipher, device,
            expected=None, legacy_head=None):
    """Atomically overwrite the one permanent encrypted snapshot.

    The temporary file is created beside the canonical file and atomically
    replaces it only after the full encrypted payload is written and flushed.
    The expected digest is a stale-read guard; it is not a distributed lock.
    Dropbox must finish transferring the file before another device publishes.
    """
    path = folder / NAME
    ancestors = build_ancestors(prior, legacy_head)
    payload = source.read_bytes()
    meta = {
        "id": uuid.uuid4().hex,
        "parent": None,
        "single": 1,
        "hash": logical,
        "schema": schema,
        "payload": hashlib.sha256(payload).hexdigest(),
        "created": dt.datetime.now(dt.timezone.utc).isoformat(),
        "device": device,
        "ancestors": ancestors,
        "legacyHead": legacy_head,
    }
    encoded = s._encode(cipher, salt, meta, payload)
    if digest(path) != expected:
        raise s.SyncError("Облачный снимок изменился во время обмена. Повторите синхронизацию.")
    try:
        # atomic_bytes writes one short-lived sibling temp file, fsyncs it,
        # then atomically replaces the canonical file. No version file remains.
        s.atomic_bytes(path, encoded, replace=expected is not None)
    except OSError as exc:
        raise s.SyncError(
            "Не удалось атомарно заменить lifegraph.lgrsync. "
            "Прежний снимок сохранён; проверьте доступность папки."
        ) from exc
    return meta

def scan_history(folder, password):
    """Validate one canonical file and any provider-generated conflict copy."""
    current_path = folder / NAME
    if not current_path.exists():
        extras = sorted(folder.glob("*" + s.EXT))
        if extras:
            names = ", ".join(path.name for path in extras[:3])
            raise s.SyncError(
                "Основной файл lifegraph.lgrsync отсутствует, но в каталоге "
                f"найдены другие файлы синхронизации: {names}. "
                "Автоматическая инициализация запрещена; сохраните их для проверки."
            )
        versions, heads, salt, cipher = s.scan(folder, password)
        return versions, heads, salt, cipher, {}

    current, salt, cipher, stamp = read_current(current_path, password)
    handled_conflicts = validate_provider_conflict_copies(folder, current, salt, cipher)

    # The active folder has one canonical file. Only a byte-identical provider
    # duplicate is tolerated; every other additional .lgrsync file is ambiguous.
    extras = sorted(
        path for path in folder.glob("*" + s.EXT)
        if path != current_path and path.name not in handled_conflicts
    )
    if extras:
        names = ", ".join(path.name for path in extras[:3])
        raise s.SyncError(
            "В каталоге кроме основного файла обнаружены дополнительные файлы "
            f"синхронизации: {names}. Ничего не удалено; требуется проверка."
        )
    legacy = {}
    legacy_heads = []
    old_salt = salt

    expected_legacy_head = current["meta"].get("legacyHead")
    if expected_legacy_head:
        if legacy_heads == [expected_legacy_head]:
            pass
        elif not legacy and any(
            isinstance(item, list) and len(item) == 2 and item[0] == expected_legacy_head
            for item in current["meta"].get("ancestors", [])
        ):
            # Older snapshots may be removed only after every device has
            # accepted this permanent file. Its authenticated ancestry remains.
            pass
        else:
            raise s.SyncError("Старая облачная история загружена не полностью или содержит другую ветвь.")
    elif legacy_heads:
        raise s.SyncError("Обнаружена дополнительная облачная ветвь. Все снимки сохранены.")

    if digest(current_path) != stamp:
        raise s.SyncError("Облачный файл изменился во время чтения. Повторите обмен.")

    current["stamp"] = stamp
    ident = current["meta"]["id"]
    return {ident: current}, [ident], salt, cipher, legacy

def is_ancestor(versions, legacy, ancestor_id, ancestor_hash, head_id):
    """Confirm that a baseline belongs to the selected immutable history."""
    cursor = head_id
    seen = set()
    while cursor and cursor not in seen:
        seen.add(cursor)
        entry = versions.get(cursor)
        if entry is None:
            break
        meta = entry["meta"]
        if cursor == ancestor_id:
            return meta.get("hash") == ancestor_hash
        if [ancestor_id, ancestor_hash] in meta.get("ancestors", []):
            return True
        parent = meta.get("parent")
        if parent is None:
            legacy_head = meta.get("legacyHead")
            while legacy_head and legacy_head not in seen:
                legacy_entry = legacy.get(legacy_head)
                if legacy_entry is None:
                    break
                legacy_meta = legacy_entry["meta"]
                if legacy_head == ancestor_id:
                    return legacy_meta.get("hash") == ancestor_hash
                legacy_head = legacy_meta.get("parent")
            break
        cursor = parent
    return False

def tables(conn):
    return {name: sql for name,sql in conn.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def _tables_for_validation(conn):
    return {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def quote(name):
    return '"' + name.replace('"','""') + '"'


def other_data(conn):
    return {name: (sql, frozenset(conn.execute("SELECT * FROM "+quote(name))))
            for name,sql in tables(conn).items() if name not in SPECIAL and name not in modules.MERGE_TABLES}


def _merge_atomic_value(base, local, incoming, label):
    if local == incoming:
        return local
    if local == base:
        return incoming
    if incoming == base:
        return local
    raise s.SyncError(
        f"Конфликт настройки «{label}». Обе базы сохранены; автоматическое объединение остановлено."
    )


def _merge_json_value(base, local, incoming, label):
    """Three-way merge JSON objects by property, preserving independent edits."""
    if local == incoming:
        return local
    if local == base:
        return incoming
    if incoming == base:
        return local
    if all(value is MISSING or isinstance(value, dict)
           for value in (base, local, incoming)):
        base_map = {} if base is MISSING else base
        local_map = {} if local is MISSING else local
        incoming_map = {} if incoming is MISSING else incoming
        merged = {}
        for key in sorted(set(base_map) | set(local_map) | set(incoming_map)):
            value = _merge_json_value(
                base_map.get(key, MISSING),
                local_map.get(key, MISSING),
                incoming_map.get(key, MISSING),
                f"{label}.{key}",
            )
            if value is not MISSING:
                merged[key] = value
        return merged
    return _merge_atomic_value(base, local, incoming, label)


def merge_app_settings_value(base, local, incoming):
    """Apply the existing snapshot-sync three-way merge to settings.app JSON."""
    decoded = []
    all_objects = True
    for value in (base, local, incoming):
        if value is MISSING:
            decoded.append(MISSING)
            continue
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            all_objects = False
            break
        if not isinstance(parsed, dict):
            all_objects = False
            break
        decoded.append(parsed)
    if all_objects:
        # The Overview block arrangement belongs to this device's screen and
        # should survive a merge unchanged. All other app settings retain the
        # normal recursive three-way merge semantics.
        local_has_layout = (
            isinstance(decoded[1], dict) and "overviewLayout" in decoded[1]
        )
        local_layout = decoded[1].get("overviewLayout") if local_has_layout else None
        # Remove the device-local key before recursion so simultaneous edits
        # cannot raise a conflict for a preference that is not shared.
        for item in decoded:
            if isinstance(item, dict):
                item.pop("overviewLayout", None)
        value = _merge_json_value(*decoded, "settings.app")
        if value is MISSING:
            return MISSING
        if isinstance(value, dict):
            if local_has_layout:
                value["overviewLayout"] = local_layout
            else:
                value.pop("overviewLayout", None)
        return json.dumps(value, ensure_ascii=False)
    return _merge_atomic_value(base, local, incoming, "settings.app")


def merge_settings(base_conn, local_conn, incoming_conn):
    """Merge settings rows independently; merge the app JSON recursively."""
    snapshots = [
        dict(conn.execute("SELECT key, value FROM settings"))
        for conn in (base_conn, local_conn, incoming_conn)
    ]
    base, local, incoming = snapshots
    merged = {}
    for key in sorted(set(base) | set(local) | set(incoming)):
        values = [snapshot.get(key, MISSING) for snapshot in snapshots]
        if key == "app":
            value = merge_app_settings_value(*values)
            if value is not MISSING:
                merged[key] = value
            continue
        value = _merge_atomic_value(*values, f"settings.{key}")
        if value is not MISSING:
            merged[key] = value
    return merged


def record_map(conn, table, spec):
    key, links, foreign = spec
    idx = next(i for i,row in enumerate(conn.execute("PRAGMA table_info("+quote(table)+")")) if row[1]==key)
    refs = {}
    for ident,nid in conn.execute("SELECT "+quote(foreign)+",node_id FROM "+quote(links)):
        refs.setdefault(ident,set()).add(nid)
    return {row[idx]:(row,frozenset(refs.get(row[idx],()))) for row in conn.execute("SELECT * FROM "+quote(table))}


def merged_records(base, local, remote, label):
    result = {}
    for ident in set(base)|set(local)|set(remote):
        a,b,c = (x.get(ident,MISSING) for x in (base,local,remote))
        if b == c:
            value = b
        elif b == a:
            value = c
        elif c == a:
            value = b
        else:
            raise s.SyncError(f"Конфликт одной записи ({label}). Обе базы сохранены; автоматической перезаписи нет.")
        if value is not MISSING:
            result[ident] = value
    return result


def merge_thought_development_rows(conns):
    """Three-way merge append-only thought branches and events by stable IDs."""
    present = [
        {table for table in THOUGHT_TABLES
         if conn.execute(
             "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
             (table,),
         ).fetchone()}
        for conn in conns
    ]
    if not any(present):
        return {}
    if any(tableset != set(THOUGHT_TABLES) for tableset in present):
        raise s.SyncError("Несовместимая схема истории веток мыслей. Обе базы сохранены.")

    merged = {}
    for table in THOUGHT_TABLES:
        maps = [
            {row[0]: tuple(row) for row in conn.execute("SELECT * FROM " + quote(table))}
            for conn in conns
        ]
        merged[table] = merged_records(*maps, table)

    branches = merged["thought_branches"]
    events = merged["thought_events"]
    # Semantic links are merged independently by stable ID and validated
    # against the resulting Inbox after all rows have been restored.

    # Two independent roots for one source thought cannot be silently selected.
    root_by_thought = {}
    for ident, row in branches.items():
        thought_id, parent_branch_id = row[1], row[2]
        if parent_branch_id is None:
            previous = root_by_thought.setdefault(thought_id, ident)
            if previous != ident:
                raise s.SyncError(
                    "Оба компьютера начали отдельную основную линию одной мысли. "
                    "Обе базы сохранены; выберите одну основную линию вручную."
                )

    # A branch is a single sequence. Concurrent continuations from the same
    # parent are a genuine reasoning conflict, not a list that can be flattened.
    successor_by_parent = {}
    for ident, row in events.items():
        key = (row[2], row[3])
        previous = successor_by_parent.setdefault(key, ident)
        if previous != ident:
            raise s.SyncError(
                "Оба компьютера продолжили одну ветку от одного и того же узла. "
                "Обе базы сохранены; разведите варианты по разным веткам и повторите обмен."
            )
    return merged


def insert_thought_development_rows(conn, rows):
    """Insert a merged thought graph in branch and event dependency order."""
    if not rows:
        return
    branches = rows.get("thought_branches", {})
    events = rows.get("thought_events", {})
    conn.execute("PRAGMA defer_foreign_keys=ON")
    # Remove dependent records first; ON DELETE CASCADE also clears descendants.
    conn.execute("DELETE FROM thought_events")
    conn.execute("DELETE FROM thought_branches")

    pending_branches = dict(branches)
    inserted_branches = set()
    while pending_branches:
        progressed = False
        for ident, row in list(pending_branches.items()):
            parent_id = row[2]
            if parent_id is not None and parent_id not in inserted_branches:
                continue
            conn.execute(
                "INSERT INTO thought_branches VALUES (" +
                ",".join("?" for _ in row) + ")",
                row,
            )
            inserted_branches.add(ident)
            pending_branches.pop(ident)
            progressed = True
        if not progressed:
            raise s.SyncError(
                "В объединённой истории обнаружена циклическая или отсутствующая родительская ветка."
            )

    pending_events = dict(events)
    inserted_events = set()
    while pending_events:
        progressed = False
        for ident, row in list(pending_events.items()):
            branch_id, parent_event_id = row[2], row[3]
            source_branch_id, source_event_id = row[8], row[9]
            if branch_id not in inserted_branches:
                continue
            if parent_event_id is not None and parent_event_id not in inserted_events:
                continue
            if source_branch_id is not None and source_branch_id not in inserted_branches:
                continue
            if source_event_id is not None and source_event_id not in inserted_events:
                continue
            conn.execute(
                "INSERT INTO thought_events VALUES (" +
                ",".join("?" for _ in row) + ")",
                row,
            )
            inserted_events.add(ident)
            pending_events.pop(ident)
            progressed = True
        if not progressed:
            raise s.SyncError(
                "В объединённой истории обнаружена циклическая или отсутствующая ссылка на этап мысли."
            )

    for ident, row in sorted(rows.get("thought_links", {}).items()):
        conn.execute(
            "INSERT INTO thought_links VALUES (" + ",".join("?" for _ in row) + ")",
            row,
        )

    repo.validate_thought_development(conn)
    repo.validate_thought_links(conn)


def resolve_check(local, remote):
    """Same date/node: timestamps represent the user's most recent mark.
    A timestamp-only difference is not a conflict. An ambiguous tie is.
    """
    if local[2] == remote[2]:
        return max((local,remote), key=lambda row: (row[3] or 0, row[3] is not None))
    lt,rt=local[3] or 0,remote[3] or 0
    if lt != rt:
        return local if lt>rt else remote
    raise s.SyncError("Неоднозначные отметки: разные результаты с одинаковым временем. Обе базы сохранены.")


def check_map(conn):
    return {(r[0],r[1]):r for r in conn.execute("SELECT date,node_id,result,t FROM checks")}


def merge_checks(base, local, remote):
    result={}
    for key in set(base)|set(local)|set(remote):
        a,b,c=(x.get(key,MISSING) for x in (base,local,remote))
        if b==c:
            value=b
        elif b==a:
            value=c
        elif c==a:
            value=b
        elif b is not MISSING and c is not MISSING:
            value=resolve_check(b,c)
        else:
            raise s.SyncError("Конфликт снятия и изменения отметки. Обе базы сохранены.")
        if value is not MISSING:
            result[key]=value
    return result


def same_payload(table, left, right, info):
    """Ignore non-semantic metadata differences when comparing independent copies."""
    names=[col[1] for col in info]
    a,b=dict(zip(names,left)),dict(zip(names,right))
    if table=="nodes":
        for key in ("created","updated"):
            a.pop(key,None); b.pop(key,None)
    elif table=="edges":
        a.pop("created",None); b.pop("created",None)
    elif table in ("inbox","discoveries"):
        a.pop("updated",None); b.pop("updated",None)
    json_fields={"nodes":("tags","props"),"settings":("value",),
                 "journal":("tags",),"reviews":("data",)}
    for key in json_fields.get(table,()):
        try:
            a[key]=json.loads(a[key]); b[key]=json.loads(b[key])
        except (ValueError,TypeError,KeyError):
            return False
    return a==b


def merge(base, local, incoming, output):
    # Versions 9-16 add finance metadata and the local sync journal schema.
    # Upgrade verified temporary copies, never originals or the live database.
    versions={s.fingerprint(p)[1] for p in (base,local,incoming)}
    if len(versions)>1 and versions <= set(range(8,17)):
        target=max(versions)
        migrations=db.available_migrations()
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            copies=[]
            for i,path in enumerate((base,local,incoming)):
                copy=Path(tmp)/f"{i}.db"
                s.snapshot(path,copy)
                with contextlib.closing(sqlite3.connect(copy)) as conn:
                    current=conn.execute("PRAGMA user_version").fetchone()[0]
                    for n,migration in migrations:
                        if current<n<=target:
                            conn.executescript("BEGIN;\n"+migration.read_text(encoding="utf-8")+f"\nPRAGMA user_version={n};\nCOMMIT;")
                copies.append(copy)
            return merge(*copies,output)
    # Merge each plugin record independently by ID.

    # Records and their links merge as a unit. Other changes can be carried from
    # either computer if only one changed them (or both have identical changes).
    with contextlib.ExitStack() as stack:
        conns = [stack.enter_context(contextlib.closing(sqlite3.connect(p))) for p in (base,local,incoming)]
        a,b,c = conns
        if len({s.fingerprint(p)[1] for p in (base,local,incoming)}) != 1:
            raise s.SyncError("Разные версии схемы при параллельных изменениях. Обновите оба компьютера; базы сохранены.")
        schemas = [tables(x) for x in conns]
        if any(not SPECIAL-{ "sqlite_sequence" } <= set(t) for t in schemas):
            raise s.SyncError("Для слияния записей необходима актуальная схема БД.")
        oa,ob,oc = (other_data(x) for x in conns)
        if ob == oc or oc == oa:
            source = local
        elif ob == oa:
            source = incoming
        else:
            raise s.SyncError("Оба компьютера изменили данные вне записей. Обе базы сохранены; требуется согласование.")
        settings = merge_settings(*conns)
        records = {t:merged_records(*(record_map(x,t,spec) for x in conns),t)
                   for t,spec in RECORDS.items()}
        checks=merge_checks(*(check_map(x) for x in conns))
        module_rows={}
        for table in modules.MERGE_TABLES:
            if table in schemas[0]:
                if any(table not in schema for schema in schemas):
                    raise s.SyncError("Несовместимые таблицы модулей.")
                module_rows[table]=merged_records(*({row[0]:row for row in conn.execute("SELECT * FROM "+quote(table))} for conn in conns), table)
        thought_rows = merge_thought_development_rows(conns)
        logs = set()
        for conn in conns:
            logs.update(conn.execute("SELECT t,label,ids,origin FROM change_log"))
        s.snapshot(source,output)
        with contextlib.closing(sqlite3.connect(output)) as out:
            out.row_factory = sqlite3.Row
            out.execute("PRAGMA foreign_keys=ON")
            try:
                with out:
                    for table,(_,links,_) in RECORDS.items():
                        out.execute("DELETE FROM "+quote(links))
                        out.execute("DELETE FROM "+quote(table))
                    for table,(_,links,_) in RECORDS.items():
                        for ident,(row,ids) in sorted(records[table].items()):
                            out.execute("INSERT INTO "+quote(table)+" VALUES ("+",".join("?" for _ in row)+")",row)
                            out.executemany("INSERT INTO "+quote(links)+" VALUES (?,?)",[(ident,nid) for nid in sorted(ids)])
                    for table in reversed(module_rows):
                        out.execute("DELETE FROM "+quote(table))
                    for table,rows in module_rows.items():
                        for row in rows.values():
                            out.execute("INSERT INTO "+quote(table)+" VALUES ("+",".join("?" for _ in row)+")",row)
                    insert_thought_development_rows(out, thought_rows)
                    out.execute("DELETE FROM settings")
                    out.executemany(
                        "INSERT INTO settings (key, value) VALUES (?, ?)",
                        sorted(settings.items()),
                    )
                    out.execute("DELETE FROM checks")
                    out.executemany("INSERT INTO checks(date,node_id,result,t) VALUES (?,?,?,?)",[checks[k] for k in sorted(checks)])
                    out.execute("DELETE FROM change_log")
                    out.executemany("INSERT INTO change_log(t,label,ids,origin) VALUES (?,?,?,?)",sorted(logs))
                    if out.execute("PRAGMA foreign_key_check").fetchone():
                        raise s.SyncError("При объединении обнаружены отсутствующие связанные элементы.")
                    repo.validate_graph(out)
                    modules.validate(out)
            except (sqlite3.IntegrityError, repo.ValidationError) as e:
                raise s.SyncError("Слияние записей нарушает связи графа. Обе базы сохранены.") from e
    return s.fingerprint(output)


def find_initial_base(cfg, meta, legacy, cipher, dest, schema, versions=None, *, preferred_base_dir=None):
    """Only trust a local backup whose fingerprint is authenticated by the cloud."""
    hashes = {x[1] for x in meta.get("ancestors", [])}
    hashes.update(v["meta"]["hash"] for v in legacy.values())
    hashes.update(v["meta"]["hash"] for v in (versions or {}).values())
    if not hashes:
        return False
    candidates = []
    base_folders = [
        cfg.backups_dir,
        cfg.data_dir / "sync-recovery",
        cfg.data_dir / "snapshot-sync-base",
        cfg.data_dir / "sync-base",
    ]
    if preferred_base_dir is not None:
        base_folders.insert(2, Path(preferred_base_dir))
    for folder in dict.fromkeys(base_folders):
        if folder.is_dir():
            candidates.extend(folder.glob("*.db"))
    for path in sorted(candidates, key=lambda p:p.stat().st_mtime, reverse=True):
        try:
            # Backups made by newer clients contain per-device AI tables and
            # journal triggers. Their full fingerprint is therefore different
            # from an authenticated shared cloud version. Compare both the
            # original database and its normalized shared projection.
            fingerprint, _ = s.fingerprint(path)
            sync_payload.shared_snapshot(path, dest)
            shared_hash, shared_schema = s.fingerprint(dest)
            if shared_schema == schema and (
                fingerprint in hashes or shared_hash in hashes
            ):
                return True
            dest.unlink(missing_ok=True)
        except (OSError, sqlite3.Error, s.SyncError):
            dest.unlink(missing_ok=True)
            continue
    return False


LOCAL_APPEARANCE={"theme","uiFont","uiFontSize"}


def initial_settings(local, remote):
    """Keep local appearance, preserve cloud shared preferences, add missing keys."""
    a,b=json.loads(local[1]),json.loads(remote[1])
    if not isinstance(a,dict) or not isinstance(b,dict):
        raise ValueError("Invalid app settings")
    result={**a,**b}
    for key in LOCAL_APPEARANCE:
        if key in a:
            result[key]=a[key]
    return (remote[0],json.dumps(result,ensure_ascii=False,sort_keys=True))


def initial_union(local,incoming,output,decisions=None):
    """No known common base: additive join, with explicit exceptions for
    checks, presentation settings and same-ID edges. Never infer a deletion.
    Conflicting edge variants are retained in recovery copies and diagnostics.
    """
    if decisions is None:
        decisions=[]
    labels={"nodes":"элементы графа","edges":"связи графа","checks":"отметки",
            "metric_values":"метрики","journal":"прежние записи дня",
            "inbox":"записи","discoveries":"открытия","settings":"настройки",
            "reviews":"обзоры","ai_messages":"история ИИ","ai_queue":"очередь ИИ",
            "kb_docs":"библиотека","kb_chunks":"фрагменты библиотеки"}
    def conflict(table):
        return s.SyncError("На этом ПК самостоятельная база: конфликт при первичном объединении ("+
                           labels.get(table,table)+"). Обе базы сохранены.")
    if s.fingerprint(local)[1]!=s.fingerprint(incoming)[1]:
        raise s.SyncError("Разные версии схемы при первом подключении. Обновите оба компьютера.")
    with contextlib.closing(sqlite3.connect(local)) as a, contextlib.closing(sqlite3.connect(incoming)) as b:
        ta,tb=tables(a),tables(b)
        if ta!=tb:
            raise s.SyncError("На этом ПК самостоятельная база: различается структура таблиц. Обе базы сохранены.")
        # Build a complete plan before changing even the temporary output.
        additions={}
        check_updates=[]
        settings_updates=[]
        conflicts=set()
        for table in sorted(ta):
            if table=="change_log":
                continue
            info=list(a.execute("PRAGMA table_info("+quote(table)+")"))
            pk=[i for _,i in sorted((col[5],i) for i,col in enumerate(info) if col[5])]
            if not pk:
                if set(a.execute("SELECT * FROM "+quote(table)))!=set(b.execute("SELECT * FROM "+quote(table))):
                    conflicts.add(table)
                continue
            key=lambda row:tuple(row[i] for i in pk)
            remote={key(row):row for row in b.execute("SELECT * FROM "+quote(table))}
            additions[table]=[]
            for row in a.execute("SELECT * FROM "+quote(table)):
                ident=key(row)
                if ident not in remote:
                    additions[table].append(row)
                elif remote[ident]!=row:
                    if table=="checks":
                        try:
                            selected=resolve_check(row,remote[ident])
                            if selected!=remote[ident]:
                                check_updates.append(selected)
                        except s.SyncError:
                            conflicts.add(table)
                    elif table=="edges":
                        if not same_payload(table,row,remote[ident],info):
                            decisions.append({"table":"edges","id":row[0],
                                              "policy":"cloud","local":list(row),"cloud":list(remote[ident])})
                    elif table=="settings" and ident==("app",):
                        try:
                            selected=initial_settings(row,remote[ident])
                            if not same_payload(table,row,remote[ident],info):
                                decisions.append({"table":"settings","id":"app",
                                                  "policy":"local appearance, cloud shared preferences"})
                            if selected!=remote[ident]:
                                settings_updates.append(selected)
                        except (ValueError,TypeError):
                            conflicts.add(table)
                    elif not same_payload(table,row,remote[ident],info):
                        conflicts.add(table)
        if conflicts:
            raise s.SyncError("На этом ПК самостоятельная база: конфликт при первичном объединении ("+
                              ", ".join(labels.get(t,t) for t in sorted(conflicts))+
                              "). Обе базы сохранены.")
        # Keep audit events from both inputs, without relying on local integer IDs.
        logs=set(a.execute("SELECT t,label,ids,origin FROM change_log"))
        logs.update(b.execute("SELECT t,label,ids,origin FROM change_log"))
    s.snapshot(incoming,output)
    with contextlib.closing(sqlite3.connect(output)) as out:
        out.row_factory=sqlite3.Row
        out.execute("PRAGMA foreign_keys=ON")
        try:
            with out:
                out.execute("BEGIN")
                out.execute("PRAGMA defer_foreign_keys=ON")
                for table,rows in additions.items():
                    for row in rows:
                        out.execute("INSERT INTO "+quote(table)+" VALUES ("+",".join("?" for _ in row)+")",row)
                out.executemany("UPDATE checks SET result=?,t=? WHERE date=? AND node_id=?",
                                [(r[2],r[3],r[0],r[1]) for r in check_updates])
                out.executemany("UPDATE settings SET value=? WHERE key=?",
                                [(r[1],r[0]) for r in settings_updates])
                out.execute("DELETE FROM change_log")
                out.executemany("INSERT INTO change_log(t,label,ids,origin) VALUES (?,?,?,?)",sorted(logs))
                if out.execute("PRAGMA foreign_key_check").fetchone():
                    raise s.SyncError("На этом ПК самостоятельная база: при объединении нарушаются привязки. Обе базы сохранены.")
                repo.validate_graph(out)
                if "thought_branches" in _tables_for_validation(out):
                    repo.validate_thought_development(out)
                if "thought_links" in _tables_for_validation(out):
                    repo.validate_thought_links(out)
                modules.validate(out)
        except (sqlite3.IntegrityError,repo.ValidationError) as e:
            raise s.SyncError("На этом ПК самостоятельная база: объединение нарушает целостность графа. Обе базы сохранены.") from e
    return s.fingerprint(output)


def receive(cfg, incoming, expected_hash, local, logical):
    # Recovery copies are full local databases and must retain the AI knowledge
    # library even though that library is not part of the shared cloud payload.
    full_logical = s.fingerprint(cfg.db_path)[0] if cfg.db_path.is_file() else None
    backup = s.recover(cfg, cfg.db_path) if full_logical is not None else None
    try:
        with tempfile.TemporaryDirectory(prefix="lgr-receive-", dir=cfg.data_dir) as tmp:
            restored = Path(tmp) / "restored.db"
            if cfg.db_path.is_file():
                sync_payload.restore_preserving_local_tables(incoming, cfg.db_path, restored)
            else:
                s.snapshot(incoming, restored)
            s.snapshot(restored, cfg.db_path)
        # Reinstall local-only event triggers if the accepted legacy snapshot
        # was upgraded from a schema that predates the incremental journal.
        db.migrate(cfg)
        with tempfile.TemporaryDirectory(prefix="lgr-receive-check-", dir=cfg.data_dir) as check_dir:
            projected = Path(check_dir) / "shared.db"
            actual_hash, _ = sync_payload.shared_snapshot(cfg.db_path, projected)
            if actual_hash != expected_hash:
                differences = database_difference_summary(incoming, projected)
                detail = "; ".join(differences) if differences else "не совпадает логический отпечаток"
                raise s.SyncError("Проверка восстановленной общей базы не пройдена: " + detail)
    except (s.SyncError, OSError, sqlite3.Error) as exc:
        if backup is not None:
            try:
                s.snapshot(backup, cfg.db_path)
                if s.fingerprint(cfg.db_path)[0] != full_logical:
                    raise s.SyncError("Проверка возврата прежней базы не пройдена.")
            except (s.SyncError, OSError, sqlite3.Error) as rollback:
                raise s.SyncError(f"Ошибка восстановления. Прежняя база сохранена: {backup}") from rollback
            raise s.SyncError(f"Обмен отменён, прежняя база восстановлена. Копия: {backup}. Причина: {exc}") from exc
        raise s.SyncError("Не удалось принять снимок. Облачная версия сохранена.") from exc


def _exchange_staged(
    cfg, folder, password, device, *,
    initialize=False, adopt=False, publish_only=False,
    provider=None, object_key="lifegraph-sync-v1/lifegraph.lgrsync",
    remote_revision=None, baseline_path=None, base_dir=None,
):
    if len(password)<12:
        raise s.SyncError("Пароль должен содержать не менее 12 символов.")
    if not folder.is_dir():
        raise s.SyncError("Облачная папка недоступна.")
    checkpoint = Path(baseline_path) if baseline_path is not None else s.snapshot_baseline_path(cfg)
    baseline=s.read_json(checkpoint)
    versions,heads,salt,cipher,legacy=scan_history(folder,password)
    current_path=folder/NAME
    current=current_path.exists()

    def publish_snapshot(source, logical, schema, prior, expected_local, legacy_head=None):
        nonlocal remote_revision
        metadata = publish(
            folder, source, logical, schema, prior, salt, cipher, device,
            expected=expected_local, legacy_head=legacy_head,
        )
        if provider is not None:
            from .storage.base import StorageError, StorageConflict

            try:
                uploaded = provider.publish(
                    object_key, current_path, expected_revision=remote_revision
                )
                observed = provider.stat(object_key)
                if observed is None or observed.revision != uploaded.revision:
                    raise StorageConflict(
                        "Удалённая ревизия изменилась сразу после публикации."
                    )
                with tempfile.TemporaryDirectory(
                    prefix="lgr-provider-verify-", dir=cfg.data_dir
                ) as verify_dir:
                    verified_path = Path(verify_dir) / NAME
                    downloaded = provider.download(object_key, verified_path)
                    if (
                        downloaded.revision != uploaded.revision
                        or digest(verified_path) != digest(current_path)
                    ):
                        raise StorageConflict(
                            "Повторное чтение облачного снимка не подтвердило опубликованные байты."
                        )
                remote_revision = uploaded.revision
            except StorageError as exc:
                raise s.SyncError(str(exc)) from exc
        return metadata
    if current:
        if len(heads)!=1:
            raise s.SyncError("Не удалось однозначно определить актуальный облачный файл.")
        version=versions[heads[0]]
        stamp=version["stamp"]
        m=version["meta"]
        legacy_head=m.get("legacyHead")
    else:
        if len(heads)>1:
            raise s.SyncError(
                "В облаке обнаружены параллельные ветви снимков. Все версии сохранены; "
                "автоматическая перезапись и выбор одной из ветвей запрещены. "
                "Требуется согласование обеих баз."
            )
        version=versions[heads[0]] if heads else None
        stamp=None
        m=version["meta"] if version else None
        legacy_head=m["id"] if m else None

    if baseline.get("single") and not current:
        raise s.SyncError("Актуальный файл отсутствует. Дождитесь загрузки облака.")
    if publish_only and (initialize or adopt or not baseline or not cfg.db_path.is_file()):
        raise s.SyncError("Отправка доступна только для подключённой локальной базы.")
    if initialize and (m or baseline):
        raise s.SyncError("Общая история уже существует. Используйте обычную синхронизацию.")
    if adopt and baseline:
        raise s.SyncError("Этот компьютер уже связан с общей историей. Принудительная замена запрещена.")
    if adopt and not m:
        raise s.SyncError("Нет облачной базы, которую можно принять.")

    with tempfile.TemporaryDirectory(prefix="lgr-sync-",dir=cfg.data_dir) as work:
        local,incoming,incoming_raw,base,base_raw,output=(Path(work)/name for name in
            ("local.db","incoming.db","incoming-raw.db","base.db","base-raw.db","merged.db"))
        logical,schema=None,None
        if cfg.db_path.is_file():
            sync_payload.shared_snapshot(cfg.db_path, local)
            logical,schema=s.fingerprint(local)
            if not 1<=schema<=max(n for n,_ in db.available_migrations()):
                raise s.SyncError("Несовместимая локальная база. Сначала обновите LGR.")
        elif baseline:
            raise s.SyncError("Локальная база исчезла. Проверьте папку данных.")

        if not m:
            if baseline or not initialize or logical is None:
                raise s.SyncError("Нет общей истории. Проверьте папку или создайте её на основном ПК.")
            new=publish_snapshot(local,logical,schema,None,stamp,None)
            remember(cfg,new,local,baseline_path=checkpoint,base_dir=base_dir)
            return "Создан первый неизменяемый снимок новой истории."

        s.load_payload(version,cipher,incoming_raw)
        sync_payload.shared_snapshot(incoming_raw, incoming)
        if current and digest(current_path)!=stamp:
            raise s.SyncError("Облачный файл изменился во время чтения. Повторите обмен.")

        # The incoming payload has already been migrated in a temporary
        # workspace to the current schema by shared_snapshot(). Do not reject
        # a legacy cloud snapshot solely because its authenticated metadata
        # records the older on-disk schema version.

        if baseline:
            bid,bhash=baseline.get("id"),baseline.get("hash")
            if not is_ancestor(versions,legacy,bid,bhash,m["id"]):
                raise s.SyncError(
                    "Локальная исходная версия отсутствует в текущей облачной истории. "
                    "Возможно, Dropbox показывает неполный или устаревший набор файлов. "
                    "Обе базы сохранены; автоматический обмен остановлен."
                )

        remote_hash, remote_schema = s.fingerprint(incoming)
        if logical == remote_hash or sync_payload.database_equal(local, incoming):
            # A no-op exchange must not append another full database snapshot.
            # The authenticated head is already the shared state.
            remember(cfg, m, incoming,baseline_path=checkpoint,base_dir=base_dir)
            return "Данные совпадают. Актуальный снимок проверен."

        if baseline and baseline.get("id")==m["id"]:
            new=publish_snapshot(local,logical,schema,m,stamp,legacy_head)
            remember(cfg,new,local,baseline_path=checkpoint,base_dir=base_dir)
            return "Новый неизменяемый снимок опубликован."

        clean=baseline and logical==baseline.get("hash")
        if logical is None or clean or (adopt and not baseline):
            if publish_only:
                raise s.SyncError("В облаке более новая версия. Завершите работу и запустите LGR с синхронизацией. Локальная база не заменена.")
            receive(cfg,incoming,remote_hash,local,logical)
            # Receiving the current head does not create another version.
            # The next publication happens only after a real local change.
            remember(cfg,m,incoming,baseline_path=checkpoint,base_dir=base_dir)
            return "Облачная версия получена."

        if publish_only:
            raise s.SyncError("Оба компьютера изменили данные. Завершите работу и запустите LGR с синхронизацией для объединения. Локальная база не заменена.")

        decisions=[]
        if not baseline:
            if find_initial_base(cfg,m,legacy,cipher,base,schema,versions,preferred_base_dir=base_dir):
                merged_hash,merged_schema=merge(base,local,incoming,output)
            else:
                merged_hash,merged_schema=initial_union(local,incoming,output,decisions)
        else:
            bp=base_file(cfg,baseline["id"],base_dir=base_dir)
            if bp.exists() and s.fingerprint(bp)[0]==baseline["hash"]:
                sync_payload.shared_snapshot(bp, base)
            elif baseline["id"] in versions:
                s.load_payload(versions[baseline["id"]],cipher,base_raw)
                sync_payload.shared_snapshot(base_raw, base)
            elif baseline["id"] in legacy:
                s.load_payload(legacy[baseline["id"]],cipher,base_raw)
                sync_payload.shared_snapshot(base_raw, base)
            else:
                raise s.SyncError("Не найдена проверенная исходная база для слияния. Обе версии сохранены.")
            merged_hash,merged_schema=merge(base,local,incoming,output)

        remote_backup=s.recover(cfg,incoming)
        if decisions:
            local_backup=s.recover(cfg,cfg.db_path)
            report=cfg.data_dir/"sync-recovery"/("initial-merge-"+uuid.uuid4().hex+".json")
            s.atomic_json(report,{"localBackup":local_backup.name,"cloudBackup":remote_backup.name,
                                  "decisions":decisions,"created":dt.datetime.now(dt.timezone.utc).isoformat()})
        if sync_payload.shared_fingerprint(cfg.db_path)[0]!=logical:
            raise s.SyncError("Локальная база изменилась во время обмена. Повторите синхронизацию.")

        new=publish_snapshot(output,merged_hash,merged_schema,m,stamp,legacy_head)
        receive(cfg,output,merged_hash,local,logical)
        remember(cfg,new,output,baseline_path=checkpoint,base_dir=base_dir)
        result="Изменения объединены. Новый неизменяемый снимок опубликован."
        if decisions:
            result+=f" Разрешено расхождений связей и настроек: {len(decisions)}. Исходные варианты и отчёт сохранены в sync-recovery."
        return result



def exchange(cfg, folder, password, device, *, initialize=False, adopt=False, publish_only=False):
    """Legacy local-folder exchange. Retained for backward compatibility."""
    return _exchange_staged(
        cfg, folder, password, device,
        initialize=initialize, adopt=adopt, publish_only=publish_only,
    )


def exchange_with_provider(
    cfg, provider, password, device, *,
    initialize=False, adopt=False, publish_only=False,
    object_key="lifegraph-sync-v1/lifegraph.lgrsync",
):
    """Run the same encrypted snapshot protocol over a revision-aware provider.

    The provider's opaque server revision is the publication precondition. The
    local baseline is advanced only after the provider accepts the write and a
    read-back confirms both the same revision and exact encrypted bytes.
    """
    from .storage.base import StorageError, StorageConflict, normalize_key

    try:
        provider.require_multi_device_safety()
        cfg.ensure()
        key = normalize_key(object_key)
        with tempfile.TemporaryDirectory(
            prefix="lgr-provider-stage-", dir=cfg.data_dir
        ) as stage_dir:
            stage = Path(stage_dir)
            remote = provider.stat(key)
            expected_revision = remote.revision if remote is not None else None
            if remote is not None:
                staged_path = stage / NAME
                downloaded = provider.download(key, staged_path)
                if downloaded.revision != expected_revision:
                    raise StorageConflict(
                        "Объект изменился во время получения облачного снимка."
                    )
            provider_id = getattr(provider, "provider_id", "")
            baseline_path = s.provider_snapshot_baseline_path(cfg, provider_id)
            base_dir = cfg.data_dir / ("snapshot-sync-base-" + provider_id)
            return _exchange_staged(
                cfg, stage, password, device,
                initialize=initialize, adopt=adopt, publish_only=publish_only,
                provider=provider, object_key=key,
                remote_revision=expected_revision,
                baseline_path=baseline_path, base_dir=base_dir,
            )
    except StorageError as exc:
        raise s.SyncError(str(exc)) from exc
