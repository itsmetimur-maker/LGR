"""One mutable encrypted cloud snapshot, with a verified local three-way merge base.

The cloud client is transport, not a distributed lock. Never overwrite an unknown
branch, or replace a running database. Legacy snapshots are retained unchanged.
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

from . import cloud_sync as s, db, repo, modules

NAME = "lifegraph.lgrsync"
MAX_ANCESTORS = 256
RECORDS = {"inbox": ("id", "inbox_nodes", "inbox_id"),
           "discoveries": ("id", "discovery_nodes", "discovery_id"),
           "journal": ("date", "journal_nodes", "date")}
SPECIAL = set(RECORDS) | {v[1] for v in RECORDS.values()} | {"checks", "change_log", "sqlite_sequence"}
MISSING = object()


def digest(path):
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def base_file(cfg, ident):
    if not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
        raise s.SyncError("Некорректная исходная версия синхронизации.")
    return cfg.data_dir / "sync-base" / (ident + ".db")


def remember(cfg, meta, source):
    dest = base_file(cfg, meta["id"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists() or s.fingerprint(dest)[0] != meta["hash"]:
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            p = Path(tmp) / "base.db"
            s.snapshot(source, p)
            if s.fingerprint(p)[0] != meta["hash"]:
                raise s.SyncError("Не удалось проверить исходную версию.")
            os.replace(p, dest)
    s.mark(cfg, meta)
    # Keep one verified baseline; prior recovery copies are independent.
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
    """A Dropbox conflict copy is not a history node. Authenticate and compare its DB."""
    copies = sorted(p for p in folder.glob("*" + s.EXT)
                    if p != current["path"] and is_provider_conflict_copy(p))
    if not copies:
        return
    with tempfile.TemporaryDirectory(prefix="lgr-conflict-check-") as tmp:
        main_db = Path(tmp) / "current.db"
        s.load_payload(current, cipher, main_db)
        main_hash = s.fingerprint(main_db)[0]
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
                copy_db = Path(tmp) / f"conflict-{index}.db"
                s.load_payload(candidate, cipher, copy_db)
            except s.SyncError:
                raise
            except Exception as exc:
                raise s.SyncError(f"Не удалось проверить конфликтующую копию «{path.name}». Обе версии сохранены.") from exc
            if s.fingerprint(copy_db)[0] == main_hash:
                continue
            differences = database_difference_summary(main_db, copy_db)
            detail = "; ".join(differences) if differences else "различается содержимое или версия схемы"
            raise s.SyncError(
                f"Конфликтующая копия Dropbox «{path.name}» содержит отличающиеся данные: {detail}. "
                "Автоматический обмен остановлен. Основной файл и конфликтующая копия сохранены."
            )


def publish(folder, source, logical, schema, prior, salt, cipher, device, expected, legacy_head):
    path = folder / NAME
    ancestors = ([*prior.get("ancestors", []), [prior["id"],prior["hash"]]]
                 if prior else [])[-MAX_ANCESTORS:]
    payload = source.read_bytes()
    meta = {"id":uuid.uuid4().hex,"parent":None,"single":1,"hash":logical,"schema":schema,
            "payload":hashlib.sha256(payload).hexdigest(),
            "created":dt.datetime.now(dt.timezone.utc).isoformat(),"device":device,
            "ancestors":ancestors,"legacyHead":legacy_head}
    encoded = s._encode(cipher,salt,meta,payload)
    if digest(path) != expected:
        raise s.SyncError("Облачный файл изменился во время обмена. Повторите синхронизацию.")
    s.atomic_bytes(path,encoded)
    return meta


def tables(conn):
    return {name: sql for name,sql in conn.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def quote(name):
    return '"' + name.replace('"','""') + '"'


def other_data(conn):
    return {name: (sql, frozenset(conn.execute("SELECT * FROM "+quote(name))))
            for name,sql in tables(conn).items() if name not in SPECIAL and name not in modules.MERGE_TABLES}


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
    # Versions 9-15 only add finance tables/metadata. Upgrade verified temporary
    # copies, never originals or the live database.
    versions={s.fingerprint(p)[1] for p in (base,local,incoming)}
    if len(versions)>1 and versions <= {8,9,10,11,12,13,14,15}:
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
        records = {t:merged_records(*(record_map(x,t,spec) for x in conns),t)
                   for t,spec in RECORDS.items()}
        checks=merge_checks(*(check_map(x) for x in conns))
        module_rows={}
        for table in modules.MERGE_TABLES:
            if table in schemas[0]:
                if any(table not in schema for schema in schemas):
                    raise s.SyncError("Несовместимые таблицы модулей.")
                module_rows[table]=merged_records(*({row[0]:row for row in conn.execute("SELECT * FROM "+quote(table))} for conn in conns), table)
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


def find_initial_base(cfg, meta, legacy, cipher, dest, schema):
    """Only trust a local backup whose fingerprint is authenticated by the cloud."""
    hashes = {x[1] for x in meta.get("ancestors", [])}
    hashes.update(v["meta"]["hash"] for v in legacy.values())
    if not hashes:
        return False
    candidates = []
    for folder in (cfg.backups_dir, cfg.data_dir/"sync-recovery", cfg.data_dir/"sync-base"):
        if folder.is_dir():
            candidates.extend(folder.glob("*.db"))
    for path in sorted(candidates, key=lambda p:p.stat().st_mtime, reverse=True):
        try:
            fingerprint, ver = s.fingerprint(path)
            if fingerprint in hashes and ver == schema:
                s.snapshot(path,dest)
                if s.fingerprint(dest) == (fingerprint,ver):
                    return True
                dest.unlink(missing_ok=True)
        except (OSError, sqlite3.Error, s.SyncError):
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
                modules.validate(out)
        except (sqlite3.IntegrityError,repo.ValidationError) as e:
            raise s.SyncError("На этом ПК самостоятельная база: объединение нарушает целостность графа. Обе базы сохранены.") from e
    return s.fingerprint(output)


def receive(cfg, incoming, expected_hash, local, logical):
    backup = s.recover(cfg,local) if logical is not None else None
    try:
        s.snapshot(incoming,cfg.db_path)
        if s.fingerprint(cfg.db_path)[0] != expected_hash:
            raise s.SyncError("Проверка восстановленной базы не пройдена.")
    except (s.SyncError,OSError,sqlite3.Error) as exc:
        if backup is not None:
            try:
                s.snapshot(backup,cfg.db_path)
                if s.fingerprint(cfg.db_path)[0] != logical:
                    raise s.SyncError("Проверка возврата прежней базы не пройдена.")
            except (s.SyncError,OSError,sqlite3.Error) as rollback:
                raise s.SyncError(f"Ошибка восстановления. Прежняя база сохранена: {backup}") from rollback
            raise s.SyncError(f"Обмен отменён, прежняя база восстановлена. Копия: {backup}") from exc
        raise s.SyncError("Не удалось принять снимок. Облачная версия сохранена.") from exc


def exchange(cfg,folder,password,device,*,initialize=False,adopt=False,publish_only=False):
    if len(password)<12:
        raise s.SyncError("Пароль должен содержать не менее 12 символов.")
    if not folder.is_dir():
        raise s.SyncError("Облачная папка недоступна.")
    baseline=s.read_json(s.baseline_path(cfg))
    path=folder/NAME
    legacy,heads={},[]
    current=path.exists()
    if current:
        version,salt,cipher,stamp=read_current(path,password)
        m=version["meta"]
        # Old files are untouched; validate their head when present. New files
        # from a legacy client or provider conflict copies must not be ignored.
        conflict_copies = {p.name for p in folder.glob("*" + s.EXT)
                           if p != path and is_provider_conflict_copy(p)}
        validate_provider_conflict_copies(folder, version, salt, cipher)
        if any(p != path and p.name not in conflict_copies for p in folder.glob("*" + s.EXT)):
            legacy,heads,old_salt,_=s.scan(folder,password,legacy_only=True,exclude_names=conflict_copies)
            if heads != [m.get("legacyHead")] or salt!=old_salt:
                raise s.SyncError("Обнаружена дополнительная облачная ветвь. Обе версии сохранены.")
        legacy_head=m.get("legacyHead")
    else:
        legacy,heads,salt,cipher=s.scan(folder,password,legacy_only=True)
        if len(heads)>1:
            raise s.SyncError("Конфликт: несколько ветвей прежней облачной истории. Все снимки сохранены.")
        if baseline and baseline.get("single") and not current:
            raise s.SyncError("Актуальный файл отсутствует. Дождитесь загрузки облака.")
        version=legacy[heads[0]] if heads else None
        m=version["meta"] if version else None
        legacy_head=m["id"] if m else None
        stamp=None
    if publish_only and (initialize or adopt or not baseline or not cfg.db_path.is_file()):
        raise s.SyncError("Отправка доступна только для подключённой локальной базы.")
    if initialize and (m or baseline):
        raise s.SyncError("Общая история уже существует. Используйте обычную синхронизацию.")
    if adopt and baseline:
        raise s.SyncError("Этот компьютер уже связан с общей историей. Принудительная замена запрещена.")
    if adopt and not m:
        raise s.SyncError("Нет облачной базы, которую можно принять.")
    with tempfile.TemporaryDirectory(prefix="lgr-sync-",dir=cfg.data_dir) as work:
        local,incoming,base,output=(Path(work)/name for name in ("local.db","incoming.db","base.db","merged.db"))
        logical,schema=None,None
        if cfg.db_path.is_file():
            s.snapshot(cfg.db_path,local)
            logical,schema=s.fingerprint(local)
            if not 1<=schema<=max(n for n,_ in db.available_migrations()):
                raise s.SyncError("Несовместимая локальная база. Сначала обновите LGR.")
        elif baseline:
            raise s.SyncError("Локальная база исчезла. Проверьте папку данных.")
        if not m:
            if baseline or not initialize or logical is None:
                raise s.SyncError("Нет общей истории. Проверьте папку или создайте её на основном ПК.")
            new=publish(folder,local,logical,schema,None,salt,cipher,device,stamp,None)
            remember(cfg,new,local)
            return "Создан актуальный файл lifegraph.lgrsync."
        s.load_payload(version,cipher,incoming)
        if current and digest(path)!=stamp:
            raise s.SyncError("Облачный файл изменился во время чтения. Повторите обмен.")
        if logical is not None and schema>m["schema"] and logical!=m["hash"]:
            # Allow schema upgrade when the local base has exclusive changes.
            if not baseline or baseline.get("id")!=m["id"]:
                raise s.SyncError("Облачная база старее по схеме. Автоматическое понижение запрещено.")
        ancestor = False
        if baseline:
            bid,bhash=baseline.get("id"),baseline.get("hash")
            ancestor = (bid==m["id"] and bhash==m["hash"]) or [bid,bhash] in m.get("ancestors",[])
            if bid in legacy and legacy[bid]["meta"]["hash"]==bhash:
                ancestor=True
            if not ancestor and logical!=m["hash"]:
                raise s.SyncError("Облачная версия не продолжает локальную исходную версию. Проверьте завершение доставки; базы не изменены.")
        if logical==m["hash"]:
            new=m if current else publish(folder,incoming,m["hash"],m["schema"],m,salt,cipher,device,stamp,legacy_head)
            remember(cfg,new,incoming)
            return "Данные совпадают. Актуальный файл проверен."
        if baseline and baseline.get("id")==m["id"]:
            new=publish(folder,local,logical,schema,m,salt,cipher,device,stamp,legacy_head)
            remember(cfg,new,local)
            return "Актуальный файл lifegraph.lgrsync обновлён."
        clean=baseline and logical==baseline.get("hash")
        if logical is None or clean or (adopt and not baseline):
            if publish_only:
                raise s.SyncError("В облаке более новая версия. Завершите работу и запустите LGR с синхронизацией. Локальная база не заменена.")
            receive(cfg,incoming,m["hash"],local,logical)
            new=m if current else publish(folder,incoming,m["hash"],m["schema"],m,salt,cipher,device,stamp,legacy_head)
            remember(cfg,new,incoming)
            return "Облачная версия получена."
        if publish_only:
            raise s.SyncError("Оба компьютера изменили данные. Завершите работу и запустите LGR с синхронизацией для объединения. Локальная база не заменена.")
        decisions=[]
        if not baseline:
            if find_initial_base(cfg,m,legacy,cipher,base,schema):
                merged_hash,merged_schema=merge(base,local,incoming,output)
            else:
                merged_hash,merged_schema=initial_union(local,incoming,output,decisions)
        else:
            bp=base_file(cfg,baseline["id"])
            if bp.exists() and s.fingerprint(bp)[0]==baseline["hash"]:
                s.snapshot(bp,base)
            elif baseline["id"] in legacy:
                s.load_payload(legacy[baseline["id"]],cipher,base)
            else:
                raise s.SyncError("Не найдена проверенная исходная база для слияния. Обе версии сохранены.")
            merged_hash,merged_schema=merge(base,local,incoming,output)
        # Keep both pre-merge inputs locally before replacing the shared file.
        remote_backup=s.recover(cfg,incoming)
        if decisions:
            local_backup=s.recover(cfg,local)
            report=cfg.data_dir/"sync-recovery"/("initial-merge-"+uuid.uuid4().hex+".json")
            s.atomic_json(report,{"localBackup":local_backup.name,"cloudBackup":remote_backup.name,
                                  "decisions":decisions,"created":dt.datetime.now(dt.timezone.utc).isoformat()})
        if s.fingerprint(cfg.db_path)[0]!=logical:
            raise s.SyncError("Локальная база изменилась во время обмена. Повторите синхронизацию.")
        # Publish first. If reception fails, previous local baseline and both
        # recovery inputs survive; the next exchange can repeat the merge.
        new=publish(folder,output,merged_hash,merged_schema,m,salt,cipher,device,stamp,legacy_head)
        receive(cfg,output,merged_hash,local,logical)
        remember(cfg,new,output)
        result="Записи с обоих компьютеров объединены. Актуальный файл lifegraph.lgrsync обновлён."
        if decisions:
            result+=f" Разрешено расхождений связей и настроек: {len(decisions)}. Исходные варианты и отчёт сохранены в sync-recovery."
        return result
