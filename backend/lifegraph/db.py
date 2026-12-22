"""Подключение к SQLite, миграции и резервные копии.

Миграции — нумерованные SQL-файлы в папке migrations/ (001_initial.sql, 002_….sql).
Номер последней применённой хранится в PRAGMA user_version.
Перед применением новых миграций к непустой базе делается резервная копия.
"""
from __future__ import annotations

import datetime as dt
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import Config

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(cfg: Config) -> sqlite3.Connection:
    conn = sqlite3.connect(cfg.db_path, timeout=10, isolation_level=None)  # транзакции управляем сами
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA recursive_triggers = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def session(cfg: Config) -> Iterator[sqlite3.Connection]:
    """Соединение с транзакцией: всё или ничего."""
    conn = connect(cfg)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


@contextmanager
def reader(cfg: Config) -> Iterator[sqlite3.Connection]:
    conn = connect(cfg)
    try:
        yield conn
    finally:
        conn.close()


def available_migrations() -> list[tuple[int, Path]]:
    out = []
    for p in sorted(MIGRATIONS_DIR.glob("*.sql")):
        m = re.match(r"^(\d+)_", p.name)
        if m:
            out.append((int(m.group(1)), p))
    return out


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def apply_migration(conn: sqlite3.Connection, number: int, path: Path) -> None:
    """Apply migrations while tolerating validated additive schema already present.

    Recovery checkpoints and test fixtures can intentionally lower user_version
    while retaining tables or columns introduced by later migrations. Detect
    only complete known structures; never silently accept a partially applied
    migration.
    """
    if number == 21:
        expected_columns = {
            "thought_branches": {
                "id", "thought_id", "parent_branch_id", "fork_event_id",
                "title", "status", "created", "updated",
            },
            "thought_events": {
                "id", "thought_id", "branch_id", "parent_event_id", "kind",
                "title", "text", "author", "source_branch_id", "source_event_id",
                "created", "updated",
            },
        }
        existing = {
            name for name in expected_columns
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (name,),
            ).fetchone()
        }
        if existing:
            if existing != set(expected_columns):
                raise sqlite3.DatabaseError(
                    "Migration 021 has a partial thought-development schema."
                )
            for table, required in expected_columns.items():
                actual = {
                    row[1] for row in conn.execute(
                        f'PRAGMA table_info("{table}")'
                    )
                }
                if not required <= actual:
                    raise sqlite3.DatabaseError(
                        f"Migration 021 has an incomplete {table} table."
                    )
            expected_indexes = {
                "ux_thought_branches_root",
                "ix_thought_branches_parent",
                "ux_thought_events_branch_root",
                "ix_thought_events_thought",
                "ix_thought_events_parent",
                "ix_thought_events_merge_source",
            }
            actual_indexes = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                )
            }
            missing_indexes = expected_indexes - actual_indexes
            if missing_indexes:
                raise sqlite3.DatabaseError(
                    "Migration 021 is missing indexes: "
                    + ", ".join(sorted(missing_indexes))
                )
            conn.execute(f"PRAGMA user_version = {number}")
            return
    if number == 19:
        table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='finance_accounts'"
        ).fetchone()
        if table_exists:
            columns = {
                row[1] for row in conn.execute("PRAGMA table_info(finance_accounts)")
            }
            if "hidden" in columns:
                conn.execute(f"PRAGMA user_version = {number}")
                return

    if number == 21:
        branch_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(thought_branches)")
        }
        event_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(thought_events)")
        }
        if (
            {"id", "thought_id", "parent_branch_id", "fork_event_id", "title", "status", "created", "updated"} <= branch_columns
            and {"id", "thought_id", "branch_id", "parent_event_id", "kind", "title", "text", "author", "source_branch_id", "source_event_id", "created", "updated"} <= event_columns
        ):
            conn.execute(f"PRAGMA user_version = {number}")
            return

    if number == 22:
        link_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(thought_links)")
        }
        if {
            "id", "source_thought_id", "target_thought_id", "kind", "note", "created", "updated"
        } <= link_columns:
            conn.execute(f"PRAGMA user_version = {number}")
            return

    if number == 23:
        field_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='thought_fields'"
        ).fetchone()
        inbox_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(inbox)")
        }
        if field_table and "thought_field_id" in inbox_columns:
            conn.execute(f"PRAGMA user_version = {number}")
            return
    sql = path.read_text(encoding="utf-8")
    conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")


def migrate(cfg: Config) -> list[str]:
    """Применяет недостающие миграции. Возвращает список применённых файлов."""
    cfg.ensure()
    existed = cfg.db_path.exists() and cfg.db_path.stat().st_size > 0
    conn = connect(cfg)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        # Retire triggers from the removed cloud-sync implementation. The
        # legacy local journal tables are deliberately preserved.
        legacy_triggers = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'lgr_sync_%'"
        ).fetchall()
        for trigger in legacy_triggers:
            name = str(trigger[0])
            # Keep current generated triggers; ensure_tracking below validates
            # their SQL and rebuilds only definitions that actually changed.
            if re.fullmatch(r"lgr_sync_[0-9a-f]{12}_[iud]", name):
                continue
            quoted = name.replace('"', '""')
            conn.execute(f'DROP TRIGGER IF EXISTS "{quoted}"')
        current = schema_version(conn)
        pending = [(n, p) for n, p in available_migrations() if n > current]
        if pending and existed and current > 0:
            backup(cfg, reason=f"before-migration-{pending[0][0]:03d}")
        applied = []
        for num, path in pending:
            apply_migration(conn, num, path)
            applied.append(path.name)
        # Install device-local row triggers only after the incremental-sync
        # journal schema exists. migrate() is also used to create/upgrade legacy
        # databases in stages (for example, tests and recovery tooling may apply
        # only migrations up to v4 or v6); those schemas must remain migratable
        # without referencing sync_local_meta before migration 016 creates it.
        journal_tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('sync_local_meta', 'sync_events', 'sync_applied')"
            )
        }
        if journal_tables == {"sync_local_meta", "sync_events", "sync_applied"}:
            from .sync_journal import ensure_tracking
            ensure_tracking(conn)
        return applied
    finally:
        conn.close()


def backup(cfg: Config, reason: str = "manual") -> Path:
    """Копия базы средствами SQLite (безопасно даже во время работы)."""
    cfg.ensure()
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest = cfg.backups_dir / f"lifegraph_{stamp}_{reason}.db"
    src = connect(cfg)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    prune_backups(cfg)
    return dest


def prune_backups(cfg: Config) -> None:
    files = sorted(cfg.backups_dir.glob("lifegraph_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[cfg.backups_keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def daily_backup(cfg: Config) -> Path | None:
    """Одна копия в день — при первом запуске за день, если база не пустая."""
    if not cfg.db_path.exists():
        return None
    today = dt.date.today().isoformat()
    if any(today in p.name for p in cfg.backups_dir.glob("lifegraph_*.db")):
        return None
    with reader(cfg) as conn:
        if conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0] == 0:
            return None
    return backup(cfg, reason="daily")


def list_backups(cfg: Config) -> list[dict]:
    files = sorted(cfg.backups_dir.glob("lifegraph_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"name": p.name, "size": p.stat().st_size,
             "time": dt.datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")} for p in files]
