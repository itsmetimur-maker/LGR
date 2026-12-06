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
    "kb_docs",
    "kb_source_metadata",
    "kb_chunks",
    "ai_embeddings",
})

SUPPRESS_KEY = "suppress_events"
DEVICE_KEY = "device_id"
LAST_EXPORTED_KEY = "last_exported_seq"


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
            if "WITHOUT ROWID" in create_sql.upper():
                continue
            pk = ["__rowid__"]
        columns = [row[1] for row in info]
        if any("BLOB" in str(row[2]).upper() for row in info):
            continue
        if len(columns) > 60:
            # Stay under SQLite's function-argument limit for json_object().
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

    return actor


def actor_id(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT value FROM sync_local_meta WHERE key=?", (DEVICE_KEY,)
    ).fetchone()
    if not row:
        return ensure_tracking(conn)
    return row[0]
