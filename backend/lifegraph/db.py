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
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def session(cfg: Config) -> Iterator[sqlite3.Connection]:
    """Соединение с транзакцией: всё или ничего.

    When the v2 journal has been enabled, its transaction envelope is created
    and finalized inside the same SQLite transaction as the application write.
    """
    conn = connect(cfg)
    try:
        conn.execute("BEGIN IMMEDIATE")
        from . import incremental_journal
        txid = incremental_journal.begin_transaction(conn)
        yield conn
        if txid is not None:
            incremental_journal.finish_transaction(conn, txid)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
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


def migrate(cfg: Config) -> list[str]:
    """Применяет миграции и безопасно перестраивает локальные sync-триггеры."""
    cfg.ensure()
    existed = cfg.db_path.exists() and cfg.db_path.stat().st_size > 0
    conn = connect(cfg)
    tracking_was_enabled = False
    migrations_succeeded = False
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        # Remove trigger code from the retired sync prototype. Its local journal
        # tables are preserved and classified as local-only; only stale triggers
        # are removed so they cannot write to an obsolete journal.
        legacy_triggers = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND (name LIKE 'lgr_sync_%' OR name LIKE 'sync_v2_%')"
        ).fetchall()
        for trigger in legacy_triggers:
            name = str(trigger[0]).replace('"', '""')
            conn.execute(f'DROP TRIGGER IF EXISTS "{name}"')
        current = schema_version(conn)
        pending = [(n, p) for n, p in available_migrations() if n > current]
        if pending and existed and current > 0:
            backup(cfg, reason=f"before-migration-{pending[0][0]:03d}")

        # Schema migrations are deterministic application upgrades, not user
        # edits. Existing row triggers must not journal their data rewrites.
        has_sync_meta = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_v2_meta'"
        ).fetchone() is not None
        if has_sync_meta:
            row = conn.execute(
                "SELECT value FROM sync_v2_meta WHERE key='tracking_enabled'"
            ).fetchone()
            if row is None or row[0] not in {"0", "1"}:
                raise RuntimeError("Повреждён флаг локального журнала синхронизации; запуск остановлен.")
            tracking_was_enabled = row[0] == "1"
            history_exists = False
            for table in (
                "sync_v2_transactions",
                "sync_v2_applied",
                "sync_v2_conflicts",
                "sync_v2_receipts",
            ):
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (table,),
                ).fetchone()
                if exists and conn.execute(
                    f'SELECT 1 FROM "{table}" LIMIT 1'
                ).fetchone() is not None:
                    history_exists = True
                    break
            if history_exists and not tracking_was_enabled:
                raise RuntimeError(
                    "Журнал содержит историю, но отслеживание выключено; запуск остановлен."
                )
            if tracking_was_enabled:
                conn.execute(
                    "UPDATE sync_v2_meta SET value='1' WHERE key='suppress_events'"
                )

        applied = []
        try:
            for num, path in pending:
                sql = path.read_text(encoding="utf-8")
                conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {num};\nCOMMIT;")
                applied.append(path.name)
            migrations_succeeded = True
        finally:
            if conn.in_transaction:
                conn.rollback()
            if tracking_was_enabled:
                conn.execute(
                    "UPDATE sync_v2_meta SET value='0' WHERE key='suppress_events'"
                )

        if tracking_was_enabled and migrations_succeeded:
            from . import incremental_journal
            incremental_journal.install_tracking(conn)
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
