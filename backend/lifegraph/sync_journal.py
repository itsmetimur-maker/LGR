"""SQLite row-change journal used by the incremental cloud protocol.

Triggers record before/after row images in a device-local journal. The transport
module reads and applies these events; this module never accesses cloud storage.
"""
from __future__ import annotations

import hashlib
import sqlite3
import uuid


LOCAL_TABLES = frozenset({
    "sync_local_meta",
    "sync_events",
    "sync_applied",
    "change_log",
    "kb_docs",
    "kb_source_metadata",
    "kb_chunks",
    "ai_embeddings",
    "ai_suggestions",
    "ai_messages",
    "ai_summaries",
    "ai_queue",
})

SUPPRESS_KEY = "suppress_events"
DEVICE_KEY = "device_id"
LAST_EXPORTED_KEY = "last_exported_seq"
UNTRACKED_KEY = "untracked_shared_tables"


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def ensure_tracking(conn: sqlite3.Connection) -> str:
    """Create/update row triggers and return this database's stable actor ID."""
    conn.execute(
        "INSERT OR IGNORE INTO sync_local_meta(key, value) VALUES (?, ?)",
        (DEVICE_KEY, uuid.uuid4().hex),
    )
    conn.execute(
        "INSERT OR IGNORE INTO sync_local_meta(key, value) VALUES (?, '0')",
        (SUPPRESS_KEY,),
    )
    conn.execute(
        "INSERT OR IGNORE INTO sync_local_meta(key, value) VALUES (?, '0')",
        (LAST_EXPORTED_KEY,),
    )
    actor = conn.execute(
        "SELECT value FROM sync_local_meta WHERE key=?", (DEVICE_KEY,)
    ).fetchone()[0]

    untracked = []
    tables = [
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    for table in tables:
        if table in LOCAL_TABLES:
            continue
        info = list(conn.execute(f"PRAGMA table_info({_quote(table)})"))
        if not info:
            continue
        # The current LifeGraph schema uses primary keys on shared tables. For a
        # legacy keyless table, rowid is a stable key within the shared baseline.
        pk = [row[1] for row in sorted((x for x in info if x[5]), key=lambda x: x[5])]
        create_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()[0] or ""
        if not pk:
            untracked.append((table, "нет первичного ключа"))
            continue
        columns = [row[1] for row in info]
        if any("BLOB" in str(row[2]).upper() for row in info):
            untracked.append((table, "содержит BLOB-поле"))
            continue
        if len(columns) > 60:
            untracked.append((table, "более 60 столбцов"))
            continue
        digest = hashlib.sha1(table.encode("utf-8")).hexdigest()[:12]
        qtable = _quote(table)
        qcols = ", ".join(_quote(name) for name in columns)

        def json_row(alias: str) -> str:
            pairs = []
            for name in columns:
                pairs.extend((repr(name), f"{alias}.{_quote(name)}"))
            return "json_object(" + ", ".join(pairs) + ")"

        def json_key(alias: str) -> str:
            if pk == ["__rowid__"]:
                return f"json_object('__rowid__', {alias}.rowid)"
            pairs = []
            for name in pk:
                pairs.extend((repr(name), f"{alias}.{_quote(name)}"))
            return "json_object(" + ", ".join(pairs) + ")"

        changed = " OR ".join(
            f"OLD.{_quote(name)} IS NOT NEW.{_quote(name)}" for name in columns
        ) or "0"
        definitions = {
            "insert": (
                f"CREATE TRIGGER lgr_sync_{digest}_i AFTER INSERT ON {qtable} "
                f"WHEN COALESCE((SELECT value FROM sync_local_meta WHERE key='{SUPPRESS_KEY}'),'0')!='1' "
                "BEGIN "
                "INSERT INTO sync_events(table_name,pk_json,before_json,after_json,created) VALUES("
                f"{repr(table)},{json_key('NEW')},NULL,{json_row('NEW')},"
                "CAST(strftime('%s','now') AS INTEGER)*1000); END"
            ),
            "update": (
                f"CREATE TRIGGER lgr_sync_{digest}_u AFTER UPDATE ON {qtable} "
                f"WHEN COALESCE((SELECT value FROM sync_local_meta WHERE key='{SUPPRESS_KEY}'),'0')!='1' "
                f"AND ({changed}) "
                "BEGIN "
                "INSERT INTO sync_events(table_name,pk_json,before_json,after_json,created) VALUES("
                f"{repr(table)},{json_key('OLD')},{json_row('OLD')},{json_row('NEW')},"
                "CAST(strftime('%s','now') AS INTEGER)*1000); END"
            ),
            "delete": (
                f"CREATE TRIGGER lgr_sync_{digest}_d AFTER DELETE ON {qtable} "
                f"WHEN COALESCE((SELECT value FROM sync_local_meta WHERE key='{SUPPRESS_KEY}'),'0')!='1' "
                "BEGIN "
                "INSERT INTO sync_events(table_name,pk_json,before_json,after_json,created) VALUES("
                f"{repr(table)},{json_key('OLD')},{json_row('OLD')},NULL,"
                "CAST(strftime('%s','now') AS INTEGER)*1000); END"
            ),
        }
        for suffix, sql in definitions.items():
            name = f"lgr_sync_{digest}_{suffix[0]}"
            existing = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (name,)
            ).fetchone()
            # Do not rebuild stable triggers on every normal application start.
            if existing and existing[0] == sql:
                continue
            conn.execute(f"DROP TRIGGER IF EXISTS {_quote(name)}")
            conn.execute(sql)

    # A shared checkpoint carries suppress_events=1 so temporary merges do
    # not manufacture local changes. Re-enable recording only on a live DB
    # after its device-local trigger installation is complete.
    conn.execute(
        "UPDATE sync_local_meta SET value='0' WHERE key=?", (SUPPRESS_KEY,)
    )
    import json
    conn.execute(
        "INSERT INTO sync_local_meta(key,value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (UNTRACKED_KEY, json.dumps(untracked, ensure_ascii=False)),
    )
    return actor


def actor_id(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT value FROM sync_local_meta WHERE key=?", (DEVICE_KEY,)
    ).fetchone()
    if not row:
        return ensure_tracking(conn)
    return row[0]


def _event_hash(event: dict) -> str:
    import json
    encoded = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _without_overview_layout_image(image):
    """Remove the legacy device-local field from one settings.app row image."""
    import json
    if not isinstance(image, dict) or image.get("key") != "app":
        return image
    try:
        value = json.loads(image.get("value"))
    except (TypeError, ValueError):
        return image
    if not isinstance(value, dict):
        return image
    value.pop("overviewLayout", None)
    # Legacy layout-bearing rows are compacted by migration 019.
    return {**image, "value": json.dumps(value, ensure_ascii=False, separators=(",", ":"))}


def _without_overview_layout_event(event):
    """Normalize only legacy layout-bearing events; preserve other event hashes."""
    import json
    normalized = dict(event)
    if normalized.get("table") == "settings" and normalized.get("key") == {"key": "app"}:
        images = (normalized.get("before"), normalized.get("after"))
        contains_legacy_layout = False
        for image in images:
            if not isinstance(image, dict) or image.get("key") != "app":
                continue
            try:
                value = json.loads(image.get("value"))
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict) and "overviewLayout" in value:
                contains_legacy_layout = True
                break
        if contains_legacy_layout:
            normalized["before"] = _without_overview_layout_image(normalized.get("before"))
            normalized["after"] = _without_overview_layout_image(normalized.get("after"))
            normalized.pop("hash", None)
            normalized["hash"] = _event_hash(normalized)
            return normalized
    if "hash" not in normalized:
        normalized["hash"] = _event_hash(normalized)
    return normalized


def pending_batch(conn: sqlite3.Connection) -> dict:
    """Return local row changes not yet included in a cloud frame."""
    import json
    actor = actor_id(conn)
    last = int(conn.execute(
        "SELECT value FROM sync_local_meta WHERE key=?", (LAST_EXPORTED_KEY,)
    ).fetchone()[0])
    rows = conn.execute(
        "SELECT seq, table_name, pk_json, before_json, after_json, created "
        "FROM sync_events WHERE seq>? ORDER BY seq", (last,)
    )
    events = []
    last_seq = last
    for row in rows:
        last_seq = row[0]
        event = {
            "seq": row[0],
            "table": row[1],
            "key": json.loads(row[2]),
            "before": json.loads(row[3]) if row[3] is not None else None,
            "after": json.loads(row[4]) if row[4] is not None else None,
            "created": row[5],
        }
        events.append(_without_overview_layout_event(event))
    # Advance across every journal sequence, including normalized no-op layout events.
    return {"actor": actor, "from": last + 1, "to": last_seq, "events": events}


def mark_published(conn: sqlite3.Connection, batch: dict) -> None:
    """Mark a successfully appended local event batch as present in the cloud log."""
    actor = batch["actor"]
    if actor != actor_id(conn):
        raise RuntimeError("The event batch belongs to another device.")
    for event in batch.get("events", []):
        digest = event.get("hash") or _event_hash({k: v for k, v in event.items() if k != "hash"})
        existing = conn.execute(
            "SELECT event_hash FROM sync_applied WHERE actor=? AND seq=?",
            (actor, int(event["seq"])),
        ).fetchone()
        if existing and existing[0] != digest:
            raise RuntimeError("A local event sequence was reused with different contents.")
        conn.execute(
            "INSERT OR IGNORE INTO sync_applied(actor,seq,event_hash) VALUES (?,?,?)",
            (actor, int(event["seq"]), digest),
        )
    conn.execute(
        "UPDATE sync_local_meta SET value=? WHERE key=?",
        (str(int(batch.get("to", 0))), LAST_EXPORTED_KEY),
    )


def apply_batch(conn: sqlite3.Connection, actor: str, events: list[dict]) -> int:
    """Apply one remote event batch transactionally inside the caller's DB transaction.

    A row is changed only when its current image matches the event's before-image.
    Repeated delivery is idempotent; a divergent row blocks the whole transaction.
    """
    import json

    if not isinstance(actor, str) or not actor or len(actor) > 128:
        raise ValueError("Invalid event actor.")
    # A row event batch can temporarily change parent/child rows in any
    # order; validate foreign keys once the caller's transaction commits.
    conn.execute("PRAGMA defer_foreign_keys=ON")
    prepared_events = []
    raw_digests = {}
    for raw_event in events:
        raw_digest = _event_hash({k: v for k, v in raw_event.items() if k != "hash"})
        if raw_event.get("hash") and raw_event["hash"] != raw_digest:
            raise ValueError("Cloud event hash does not match its contents.")
        normalized = _without_overview_layout_event(raw_event)
        seq = int(normalized["seq"])
        raw_digests[seq] = raw_digest
        prepared_events.append(normalized)

    previous_suppression = conn.execute(
        "SELECT value FROM sync_local_meta WHERE key=?", (SUPPRESS_KEY,)
    ).fetchone()
    if previous_suppression is None:
        ensure_tracking(conn)
        previous_suppression = ("0",)
    conn.execute(
        "UPDATE sync_local_meta SET value='1' WHERE key=?", (SUPPRESS_KEY,)
    )
    applied = 0
    skip_paired_event = False
    try:
        for event_index, event in enumerate(prepared_events):
            if skip_paired_event:
                skip_paired_event = False
                continue
            seq = int(event["seq"])
            if seq < 1:
                raise ValueError("Invalid event sequence.")
            digest = _event_hash({k: v for k, v in event.items() if k != "hash"})
            if event.get("hash") and event["hash"] != digest:
                raise ValueError("Cloud event hash does not match its contents.")
            prior = conn.execute(
                "SELECT event_hash FROM sync_applied WHERE actor=? AND seq=?", (actor, seq)
            ).fetchone()
            if prior:
                if prior[0] not in {raw_digests.get(seq), digest}:
                    raise RuntimeError("A cloud event ID was reused with different contents.")
                continue

            table = event.get("table")
            if not isinstance(table, str) or table in LOCAL_TABLES:
                raise ValueError("Invalid synchronized table.")
            table_row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not table_row:
                raise RuntimeError(f"Unknown synchronized table: {table}")
            info = list(conn.execute(f"PRAGMA table_info({_quote(table)})"))
            columns = [row[1] for row in info]
            if any("BLOB" in str(row[2]).upper() for row in info):
                raise RuntimeError(f"Unsupported BLOB table: {table}")
            pk = [row[1] for row in sorted((x for x in info if x[5]), key=lambda x: x[5])]
            key = event.get("key")
            if not isinstance(key, dict):
                raise ValueError("Invalid event key.")
            if not pk:
                if set(key) != {"__rowid__"}:
                    raise ValueError("Invalid rowid event key.")
                where = "rowid=?"
                params = (key["__rowid__"],)
            else:
                if set(key) != set(pk):
                    raise ValueError("Event primary key does not match the table.")
                where = " AND ".join(_quote(name) + " IS ?" for name in pk)
                params = tuple(key[name] for name in pk)

            row = conn.execute(
                "SELECT " + ", ".join(_quote(name) for name in columns) +
                " FROM " + _quote(table) + " WHERE " + where, params
            ).fetchone()
            current = dict(zip(columns, row)) if row is not None else None
            before, after = event.get("before"), event.get("after")
            if before is not None and (not isinstance(before, dict) or set(before) != set(columns)):
                raise ValueError("Invalid event before-image.")
            if after is not None and (not isinstance(after, dict) or set(after) != set(columns)):
                raise ValueError("Invalid event after-image.")

            if current != before and current != after:
                is_app_setting = (
                    table == "settings"
                    and key == {"key": "app"}
                    and current is not None
                    and current.get("key") == "app"
                    and before is not None
                    and before.get("key") == "app"
                )
                if is_app_setting and after is not None:
                    # Reuse the exact recursive three-way JSON merge already used
                    # by single_sync.merge_settings for snapshot synchronization.
                    from .single_sync import merge_app_settings_value
                    try:
                        merged_value = merge_app_settings_value(
                            before["value"], current["value"], after["value"]
                        )
                    except RuntimeError as exc:
                        raise RuntimeError(
                            f"Row conflict: settings (key). {exc}"
                        ) from exc
                    if merged_value is not None:
                        after = dict(current)
                        after["value"] = merged_value
                elif is_app_setting and after is None and event_index + 1 < len(prepared_events):
                    # Settings are commonly persisted as DELETE + INSERT. Treat
                    # that adjacent pair as one logical update so independent
                    # JSON-property edits can be merged instead of conflicting
                    # on the intermediate DELETE.
                    next_event = prepared_events[event_index + 1]
                    next_key = next_event.get("key")
                    next_after = next_event.get("after")
                    paired = (
                        int(next_event.get("seq", -1)) == seq + 1
                        and next_event.get("table") == "settings"
                        and next_key == key
                        and next_event.get("before") is None
                        and isinstance(next_after, dict)
                        and set(next_after) == set(columns)
                        and next_after.get("key") == "app"
                    )
                    if paired:
                        next_digest = _event_hash({
                            k: v for k, v in next_event.items() if k != "hash"
                        })
                        if next_event.get("hash") and next_event["hash"] != next_digest:
                            raise ValueError("Cloud event hash does not match its contents.")
                        next_prior = conn.execute(
                            "SELECT event_hash FROM sync_applied WHERE actor=? AND seq=?",
                            (actor, int(next_event["seq"])),
                        ).fetchone()
                        if next_prior is None:
                            from .single_sync import merge_app_settings_value
                            try:
                                merged_value = merge_app_settings_value(
                                    before["value"], current["value"], next_after["value"]
                                )
                            except RuntimeError as exc:
                                raise RuntimeError(
                                    f"Row conflict: settings (key). {exc}"
                                ) from exc
                            conn.execute(
                                "UPDATE settings SET value=? WHERE key='app'",
                                (merged_value,),
                            )
                            for paired_event, paired_digest in (
                                (event, digest), (next_event, next_digest)
                            ):
                                conn.execute(
                                    "INSERT INTO sync_applied(actor,seq,event_hash) VALUES (?,?,?)",
                                    (actor, int(paired_event["seq"]), paired_digest),
                                )
                            applied += 2
                            skip_paired_event = True
                            continue
                if current != before and current != after:
                    raise RuntimeError(f"Row conflict: {table} ({', '.join(pk) or 'rowid'}).")
            if current != after:
                if after is None:
                    if current is not None:
                        conn.execute(
                            "DELETE FROM " + _quote(table) + " WHERE " + where, params
                        )
                elif current is None:
                    insert_columns = list(columns)
                    insert_values = [after[name] for name in columns]
                    if not pk:
                        insert_columns.insert(0, "rowid")
                        insert_values.insert(0, key["__rowid__"])
                    conn.execute(
                        "INSERT INTO " + _quote(table) + " (" +
                        ", ".join(_quote(name) for name in insert_columns) + ") VALUES (" +
                        ", ".join("?" for _ in insert_columns) + ")",
                        insert_values,
                    )
                else:
                    conn.execute(
                        "UPDATE " + _quote(table) + " SET " +
                        ", ".join(_quote(name) + "=?" for name in columns) +
                        " WHERE " + where,
                        tuple(after[name] for name in columns) + params,
                    )
            conn.execute(
                "INSERT INTO sync_applied(actor,seq,event_hash) VALUES (?,?,?)",
                (actor, seq, digest),
            )
            applied += 1
    finally:
        conn.execute(
            "UPDATE sync_local_meta SET value=? WHERE key=?",
            (previous_suppression[0], SUPPRESS_KEY),
        )
    return applied


def record_diff(conn: sqlite3.Connection, before_path, after_path) -> int:
    """Record a verified shared-data reconciliation as ordinary row events."""
    import json
    from contextlib import closing
    from pathlib import Path

    before_path, after_path = Path(before_path), Path(after_path)
    with closing(sqlite3.connect(before_path.resolve().as_uri() + "?mode=ro", uri=True)) as before, \
         closing(sqlite3.connect(after_path.resolve().as_uri() + "?mode=ro", uri=True)) as after:
        before_tables = {
            row[0] for row in before.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        after_tables = {
            row[0] for row in after.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if before_tables != after_tables:
            raise RuntimeError("Cannot journal a reconciliation with different table sets.")
        events = []
        for table in sorted(before_tables - LOCAL_TABLES):
            info_before = list(before.execute(f"PRAGMA table_info({_quote(table)})"))
            info_after = list(after.execute(f"PRAGMA table_info({_quote(table)})"))
            if info_before != info_after:
                raise RuntimeError(f"Cannot journal a reconciliation across schema changes: {table}")
            if any("BLOB" in str(row[2]).upper() for row in info_before):
                continue
            columns = [row[1] for row in info_before]
            pk = [row[1] for row in sorted((x for x in info_before if x[5]), key=lambda x: x[5])]
            if not pk:
                continue
            select = "SELECT " + ", ".join(_quote(name) for name in columns) + " FROM " + _quote(table)
            left = {tuple(row[columns.index(name)] for name in pk): dict(zip(columns, row))
                    for row in before.execute(select)}
            right = {tuple(row[columns.index(name)] for name in pk): dict(zip(columns, row))
                     for row in after.execute(select)}
            for key in sorted(set(left) | set(right), key=lambda x: tuple(str(v) for v in x)):
                old, new = left.get(key), right.get(key)
                if old == new:
                    continue
                key_obj = dict(zip(pk, key))
                events.append((table, key_obj, old, new))
        for table, key_obj, old, new in events:
            conn.execute(
                "INSERT INTO sync_events(table_name,pk_json,before_json,after_json,created) "
                "VALUES (?,?,?,?,CAST(strftime('%s','now') AS INTEGER)*1000)",
                (
                    table,
                    json.dumps(key_obj, ensure_ascii=False, sort_keys=True),
                    json.dumps(old, ensure_ascii=False, sort_keys=True) if old is not None else None,
                    json.dumps(new, ensure_ascii=False, sort_keys=True) if new is not None else None,
                ),
            )
    return len(events)


def event_cursor(conn: sqlite3.Connection) -> int:
    """Return the last allocated local sequence, including rows pruned by compaction."""
    row = conn.execute("SELECT COALESCE(MAX(seq),0) FROM sync_events").fetchone()
    sequence_row = conn.execute(
        "SELECT seq FROM sqlite_sequence WHERE name='sync_events'"
    ).fetchone()
    exported_row = conn.execute(
        "SELECT value FROM sync_local_meta WHERE key=?", (LAST_EXPORTED_KEY,)
    ).fetchone()
    return max(
        int(row[0] or 0),
        int(sequence_row[0]) if sequence_row else 0,
        int(exported_row[0]) if exported_row else 0,
    )


def set_exported_cursor(conn: sqlite3.Connection, sequence: int) -> None:
    current = conn.execute(
        "SELECT value FROM sync_local_meta WHERE key=?", (LAST_EXPORTED_KEY,)
    ).fetchone()
    value = max(int(current[0]) if current else 0, int(sequence))
    conn.execute(
        "INSERT INTO sync_local_meta(key,value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (LAST_EXPORTED_KEY, str(value)),
    )


def mark_batches_applied(conn: sqlite3.Connection, batches: list[dict]) -> int:
    """Record events already represented by a verified current database image."""
    count = 0
    for batch in batches:
        actor = batch["actor"]
        for event in batch.get("events", []):
            body = {k: v for k, v in event.items() if k != "hash"}
            digest = _event_hash(body)
            if event.get("hash") and event["hash"] != digest:
                raise RuntimeError("A cloud event hash does not match its contents.")
            existing = conn.execute(
                "SELECT event_hash FROM sync_applied WHERE actor=? AND seq=?",
                (actor, int(event["seq"])),
            ).fetchone()
            if existing and existing[0] != digest:
                raise RuntimeError("An event sequence was reused with different contents.")
            conn.execute(
                "INSERT OR IGNORE INTO sync_applied(actor,seq,event_hash) VALUES (?,?,?)",
                (actor, int(event["seq"]), digest),
            )
            count += 1
    return count


def prune_compacted(conn: sqlite3.Connection, vector: dict[str, int]) -> tuple[int, int]:
    """Discard local journal rows only after the compacted checkpoint covers them."""
    local_actor = actor_id(conn)
    local_cursor = int(vector.get(local_actor, 0))
    if local_cursor:
        deleted_events = conn.execute(
            "DELETE FROM sync_events WHERE seq<=?", (local_cursor,)
        ).rowcount
        set_exported_cursor(conn, local_cursor)
    else:
        deleted_events = 0

    deleted_applied = 0
    for actor, sequence in vector.items():
        if sequence > 0:
            deleted_applied += conn.execute(
                "DELETE FROM sync_applied WHERE actor=? AND seq<=?",
                (actor, int(sequence)),
            ).rowcount
    return deleted_events, deleted_applied


def assert_trackable(conn: sqlite3.Connection) -> None:
    """Stop cloud exchange, but not local application startup, for unsupported tables."""
    import json
    row = conn.execute(
        "SELECT value FROM sync_local_meta WHERE key=?", (UNTRACKED_KEY,)
    ).fetchone()
    untracked = json.loads(row[0]) if row else []
    if untracked:
        descriptions = "; ".join(
            f"{table}: {reason}" for table, reason in untracked
        )
        raise RuntimeError(
            "Инкрементальная синхронизация остановлена: есть таблицы, "
            "которые не включены в журнал изменений (" + descriptions + ")."
        )
