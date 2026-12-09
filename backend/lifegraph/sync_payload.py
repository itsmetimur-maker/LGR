"""Shared cloud payload projection.

The AI knowledge library, audit log and locally generated embeddings are
device-local. The cloud payload keeps their schema but strips their rows, and
receiving a shared snapshot restores the receiving device's own local-only rows.
"""
from __future__ import annotations

import contextlib
import json
from collections import Counter
import sqlite3
import tempfile
from pathlib import Path

from . import cloud_sync as sync, db

# Extracted book/document text, source metadata, and derived vector indexes can
# be large and are intentionally not exchanged between computers.
LOCAL_ONLY_TABLES = (
    # Audit rows use a device-local AUTOINCREMENT key. Syncing those IDs
    # independently would create false conflicts between computers.
    "change_log",
    "kb_docs",
    "kb_source_metadata",
    "kb_chunks",
    "ai_embeddings",
    "ai_suggestions",
    "ai_messages",
    "ai_summaries",
    "ai_queue",
    "sync_local_meta",
    "sync_events",
    "sync_applied",
)


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _device_local_overview_layout(conn: sqlite3.Connection):
    """Return the receiving device's own Overview block order, if one is stored."""
    if "settings" not in _tables(conn):
        return False, None
    row = conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()
    if not row:
        return False, None
    try:
        value = json.loads(row[0])
    except (TypeError, ValueError):
        return False, None
    if not isinstance(value, dict) or "overviewLayout" not in value:
        return False, None
    return True, value["overviewLayout"]


def _write_overview_layout(conn: sqlite3.Connection, present: bool, layout) -> int:
    """Set or remove the device-local Overview layout in settings.app."""
    if "settings" not in _tables(conn):
        return 0
    row = conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()
    if not row:
        return 0
    try:
        value = json.loads(row[0])
    except (TypeError, ValueError):
        return 0
    if not isinstance(value, dict):
        return 0
    if present:
        value["overviewLayout"] = layout
    else:
        value.pop("overviewLayout", None)
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if encoded == row[0]:
        return 0
    conn.execute("UPDATE settings SET value=? WHERE key='app'", (encoded,))
    return 1


def _shared_rows(conn: sqlite3.Connection, table: str):
    """Read table rows while excluding device-local settings from shared equality."""
    info = [row[1] for row in conn.execute(
        'PRAGMA table_info("' + table.replace('"', '""') + '")'
    )]
    rows = []
    for source in conn.execute('SELECT * FROM "' + table.replace('"', '""') + '"'):
        row = list(source)
        if table == "settings" and "key" in info and "value" in info:
            key_index, value_index = info.index("key"), info.index("value")
            if row[key_index] == "app":
                try:
                    value = json.loads(row[value_index])
                except (TypeError, ValueError):
                    value = None
                if isinstance(value, dict):
                    value.pop("overviewLayout", None)
                    row[value_index] = json.dumps(value, ensure_ascii=False, sort_keys=True)
        rows.append(tuple(row))
    return Counter(rows)


def _strip_local_only(conn: sqlite3.Connection) -> int:
    present = _tables(conn)
    # Device-local triggers are an implementation detail, not shared schema.
    # Older databases do not have them; including them in a logical fingerprint
    # would make equivalent shared data appear different after upgrade.
    local_triggers = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'lgr_sync_%'"
    ).fetchall()
    for (name,) in local_triggers:
        conn.execute('DROP TRIGGER IF EXISTS "' + name.replace('"', '""') + '"')
    # Overview block order is a per-device presentation preference, not shared life data.
    # Excluding it here also keeps old checkpoints compatible with the new projection.
    removed = _write_overview_layout(conn, False, None)
    # Child tables first, although the temporary connection has FK enforcement off.
    for table in (
        "change_log", "kb_chunks", "kb_source_metadata", "kb_docs", "ai_embeddings",
        "ai_suggestions", "ai_messages", "ai_summaries", "ai_queue",
        "sync_events", "sync_applied",
    ):
        if table in present:
            removed += conn.execute('DELETE FROM "' + table + '"').rowcount
    if "sync_local_meta" in present:
        removed += conn.execute("DELETE FROM sync_local_meta").rowcount
        # Keep only the sentinel that disables local change triggers in cloud
        # workspaces and merge outputs. Local device metadata is reattached
        # when the snapshot is received.
        conn.execute(
            "INSERT INTO sync_local_meta(key, value) VALUES ('suppress_events', '1')"
        )
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
    ).fetchone():
        conn.execute(
            "DELETE FROM sqlite_sequence WHERE name IN "
            "('change_log', 'kb_docs', 'kb_chunks', 'sync_events', 'ai_suggestions', 'ai_messages', 'ai_queue')"
        )
    return removed


def _upgrade_schema(conn: sqlite3.Connection) -> None:
    """Bring a temporary payload to the current application schema."""
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    migrations = db.available_migrations()
    latest = max((number for number, _ in migrations), default=current)
    if current > latest:
        raise sync.SyncError(
            f"Схема базы версии {current} новее поддерживаемой версии {latest}."
        )
    for number, migration in migrations:
        if number <= current:
            continue
        sql = migration.read_text(encoding="utf-8")
        conn.executescript(
            f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;"
        )
        current = number


def shared_snapshot(source: Path, dest: Path) -> tuple[str, int]:
    """Create a schema-normalized SQLite snapshot containing only shared records."""
    sync.snapshot(source, dest)
    try:
        with contextlib.closing(sqlite3.connect(dest)) as conn:
            _upgrade_schema(conn)
            removed = _strip_local_only(conn)
            conn.commit()
            free_pages = conn.execute("PRAGMA freelist_count").fetchone()[0]
            if removed or free_pages:
                # Reclaim pages occupied by full-text books or deleted source data
                # before encryption, including residual free pages in old databases.
                conn.execute("VACUUM")
        return sync.fingerprint(dest)
    except (OSError, sqlite3.Error, sync.SyncError) as exc:
        dest.unlink(missing_ok=True)
        raise sync.SyncError("Не удалось сформировать компактную общую копию базы.") from exc


def shared_fingerprint(source: Path) -> tuple[str, int]:
    """Fingerprint a full local DB after projecting it to the shared data set."""
    with tempfile.TemporaryDirectory(prefix="lgr-shared-fingerprint-") as tmp:
        projected = Path(tmp) / "shared.db"
        return shared_snapshot(source, projected)


def database_equal(left: Path, right: Path) -> bool:
    """Compare logical SQLite contents without depending on physical row order.

    cloud_sync.fingerprint() remains the authenticated on-disk hash for existing
    snapshot formats. Equality decisions, however, must not treat a different
    insertion order as a data change.
    """
    try:
        with contextlib.ExitStack() as stack:
            a = stack.enter_context(contextlib.closing(
                sqlite3.connect(Path(left).resolve().as_uri() + "?mode=ro", uri=True)
            ))
            b = stack.enter_context(contextlib.closing(
                sqlite3.connect(Path(right).resolve().as_uri() + "?mode=ro", uri=True)
            ))
            if a.execute("PRAGMA user_version").fetchone()[0] != b.execute(
                "PRAGMA user_version"
            ).fetchone()[0]:
                return False
            if a.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return False
            if b.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return False

            objects_sql = (
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name, tbl_name, sql"
            )
            if a.execute(objects_sql).fetchall() != b.execute(objects_sql).fetchall():
                return False

            tables_a, tables_b = _tables(a), _tables(b)
            if tables_a != tables_b:
                return False
            for table in sorted(tables_a):
                quoted = '"' + table.replace('"', '""') + '"'
                rows_a = Counter(tuple(row) for row in a.execute("SELECT * FROM " + quoted))
                rows_b = Counter(tuple(row) for row in b.execute("SELECT * FROM " + quoted))
                if rows_a != rows_b:
                    return False

            def sequences(conn):
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
                ).fetchone()
                if not exists:
                    return []
                return sorted(tuple(row) for row in conn.execute(
                    "SELECT name, seq FROM sqlite_sequence"
                ))

            if sequences(a) != sequences(b):
                return False
            if a.execute("PRAGMA foreign_key_check").fetchall():
                return False
            if b.execute("PRAGMA foreign_key_check").fetchall():
                return False
            return True
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return False



def database_equal_connection(left: sqlite3.Connection, right: Path) -> bool:
    """Compare a live DB transaction with a shared projection.

    Local-only table contents, their AUTOINCREMENT sequences, and per-device
    change-tracking triggers are intentionally excluded. The caller's
    connection is used directly, so uncommitted changes are visible.
    """
    try:
        with contextlib.closing(sqlite3.connect(
            Path(right).resolve().as_uri() + "?mode=ro", uri=True
        )) as b:
            if left.execute("PRAGMA user_version").fetchone()[0] != b.execute(
                "PRAGMA user_version"
            ).fetchone()[0]:
                return False
            if left.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return False
            if b.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return False

            objects_sql = (
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' "
                "AND NOT (type='trigger' AND name LIKE 'lgr_sync_%') "
                "ORDER BY type, name, tbl_name, sql"
            )
            objects_left = [tuple(row) for row in left.execute(objects_sql)]
            objects_right = [tuple(row) for row in b.execute(objects_sql)]
            if objects_left != objects_right:
                return False

            tables_left, tables_right = _tables(left), _tables(b)
            if tables_left != tables_right:
                return False
            shared_tables = tables_left - set(LOCAL_ONLY_TABLES)
            for table in sorted(shared_tables):
                if _shared_rows(left, table) != _shared_rows(b, table):
                    return False

            def shared_sequences(conn: sqlite3.Connection):
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
                ).fetchone()
                if not exists:
                    return []
                return sorted(tuple(row) for row in conn.execute(
                    "SELECT name, seq FROM sqlite_sequence WHERE name NOT IN (" +
                    ", ".join("?" for _ in LOCAL_ONLY_TABLES) + ")",
                    LOCAL_ONLY_TABLES,
                ))

            if shared_sequences(left) != shared_sequences(b):
                return False
            if left.execute("PRAGMA foreign_key_check").fetchall():
                return False
            if b.execute("PRAGMA foreign_key_check").fetchall():
                return False
            return True
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return False

def restore_preserving_local_tables(shared_source: Path, local_source: Path, dest: Path) -> tuple[str, int]:
    """Restore shared records while retaining the receiving PC's local AI library."""
    sync.snapshot(shared_source, dest)
    try:
        with contextlib.ExitStack() as stack:
            target = stack.enter_context(contextlib.closing(sqlite3.connect(dest)))
            local = stack.enter_context(
                contextlib.closing(sqlite3.connect(local_source.resolve().as_uri() + "?mode=ro", uri=True))
            )
            target.execute("PRAGMA foreign_keys=OFF")
            target.execute("BEGIN")
            target_tables = _tables(target)
            local_tables = _tables(local)
            for table in LOCAL_ONLY_TABLES:
                if table not in local_tables:
                    continue
                if table not in target_tables:
                    raise sync.SyncError(
                        f"Нельзя сохранить локальную таблицу «{table}»: различается версия схемы."
                    )
                target_columns = [row[1] for row in target.execute('PRAGMA table_info("' + table + '")')]
                local_columns = [row[1] for row in local.execute('PRAGMA table_info("' + table + '")')]
                if target_columns != local_columns:
                    raise sync.SyncError(
                        f"Нельзя сохранить локальную таблицу «{table}»: различается структура."
                    )
                target.execute('DELETE FROM "' + table + '"')
                if target_columns:
                    columns = ", ".join('"' + name.replace('"', '""') + '"' for name in target_columns)
                    placeholders = ", ".join("?" for _ in target_columns)
                    rows = local.execute('SELECT ' + columns + ' FROM "' + table + '"')
                    target.executemany(
                        'INSERT INTO "' + table + '" (' + columns + ') VALUES (' + placeholders + ')',
                        rows,
                    )
            # Preserve this device's own Overview block arrangement. It is
            # intentionally excluded from the shared payload and must not be
            # overwritten by another computer's presentation preference.
            layout_present, layout = _device_local_overview_layout(local)
            _write_overview_layout(target, layout_present, layout)
            # Preserve local AUTOINCREMENT high-water marks even when the
            # corresponding local table has been emptied by the user or a
            # previous compaction. In particular, sync_events.seq must remain
            # above last_exported_seq or new changes could be skipped forever.
            sequence_tables = [
                name for name in ("change_log", "kb_docs", "kb_chunks", "ai_suggestions", "ai_messages", "ai_queue", "sync_events")
                if name in local_tables and name in target_tables
            ]
            if sequence_tables:
                local_has_sequence = local.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
                ).fetchone()
                target_has_sequence = target.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
                ).fetchone()
                if local_has_sequence and target_has_sequence:
                    placeholders = ", ".join("?" for _ in sequence_tables)
                    saved_sequences = local.execute(
                        "SELECT name, seq FROM sqlite_sequence WHERE name IN (" +
                        placeholders + ")",
                        sequence_tables,
                    ).fetchall()
                    target.execute(
                        "DELETE FROM sqlite_sequence WHERE name IN (" + placeholders + ")",
                        sequence_tables,
                    )
                    target.executemany(
                        "INSERT INTO sqlite_sequence(name, seq) VALUES (?, ?)",
                        saved_sequences,
                    )
            # Reinstall this device's own journal triggers after copying the
            # trigger-free shared schema. Without this, subsequent local edits
            # would silently stop entering the incremental event journal.
            from .sync_journal import ensure_tracking
            ensure_tracking(target)
            target.commit()
            if target.execute("PRAGMA foreign_key_check").fetchone():
                raise sync.SyncError("Сохранение локальной библиотеки нарушило связи SQLite.")
        return shared_fingerprint(dest)
    except (OSError, sqlite3.Error, sync.SyncError) as exc:
        dest.unlink(missing_ok=True)
        if isinstance(exc, sync.SyncError):
            raise
        raise sync.SyncError("Не удалось восстановить общие данные с сохранением локальной библиотеки ИИ.") from exc
