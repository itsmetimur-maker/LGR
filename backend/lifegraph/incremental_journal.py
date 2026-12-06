"""Local SQLite transaction journal for incremental LifeGraph synchronization.

Only shared-table row changes are captured. The journal and all of its metadata
remain local to each computer and are never included in a shared checkpoint.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import sqlite3
import uuid
from typing import Iterator, Any

from . import incremental_schema as schema


class JournalError(ValueError):
    """The local transaction journal cannot safely capture this database."""


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone() is not None


def _meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    if not _table_exists(conn, "sync_v2_meta"):
        return default
    row = conn.execute("SELECT value FROM sync_v2_meta WHERE key=?", (key,)).fetchone()
    return str(row[0]) if row else default


def ensure_metadata(conn: sqlite3.Connection, device_id: str | None = None) -> str:
    if not _table_exists(conn, "sync_v2_meta"):
        raise JournalError("Локальная миграция журнала синхронизации не применена.")
    if device_id is not None and (not isinstance(device_id, str) or not device_id.strip()):
        raise JournalError("Некорректный идентификатор устройства.")

    history_exists = False
    for table in (
        "sync_v2_transactions",
        "sync_v2_applied",
        "sync_v2_conflicts",
        "sync_v2_receipts",
    ):
        if _table_exists(conn, table) and conn.execute(
            f"SELECT 1 FROM {schema.quote_identifier(table)} LIMIT 1"
        ).fetchone() is not None:
            history_exists = True
            break

    existing_device = _meta(conn, "device_id")
    existing_sequence = _meta(conn, "next_sequence")
    if history_exists and (not existing_device or not existing_sequence):
        raise JournalError(
            "Локальная идентичность или счётчик журнала отсутствует при наличии истории; требуется восстановление."
        )

    values = {
        "device_id": device_id or uuid.uuid4().hex,
        "next_sequence": "1",
        "active_txid": "",
        "suppress_events": "0",
        "tracking_enabled": "0",
    }
    conn.executemany(
        "INSERT OR IGNORE INTO sync_v2_meta(key,value) VALUES(?,?)",
        values.items(),
    )
    existing = _meta(conn, "device_id")
    if device_id and existing != device_id:
        raise JournalError("Идентификатор устройства уже создан и не может быть заменён автоматически.")
    if not existing:
        raise JournalError("Не удалось создать локальный идентификатор устройства.")

    active = _meta(conn, "active_txid", "")
    if active:
        raise JournalError("В журнале осталась незавершённая локальная транзакция.")
    if _meta(conn, "suppress_events", "0") != "0":
        raise JournalError("В журнале остался включённый режим подавления событий.")
    if _meta(conn, "tracking_enabled", "0") not in {"0", "1"}:
        raise JournalError("Повреждён флаг отслеживания журнала.")

    try:
        next_sequence = int(_meta(conn, "next_sequence", "1") or "1")
    except ValueError as exc:
        raise JournalError("Повреждён локальный счётчик событий.") from exc
    if next_sequence < 1:
        raise JournalError("Локальный счётчик событий должен быть положительным.")
    maximum = conn.execute(
        "SELECT MAX(sequence) FROM sync_v2_transactions WHERE device_id=?",
        (existing,),
    ).fetchone()[0]
    if maximum is not None and next_sequence <= int(maximum):
        raise JournalError("Локальный счётчик событий отстал от уже записанного журнала.")
    return str(existing)


def _json_object(alias: str, columns: list[str]) -> str:
    if not columns:
        raise JournalError("Нельзя журналировать таблицу без столбцов.")
    parts: list[str] = []
    for name in columns:
        parts.append("'" + name.replace("'", "''") + "'")
        parts.append(alias + "." + schema.quote_identifier(name))
    return "json_object(" + ", ".join(parts) + ")"


def _pk_object(alias: str, columns: tuple[str, ...]) -> str:
    parts: list[str] = []
    for name in columns:
        parts.append("'" + name.replace("'", "''") + "'")
        parts.append(alias + "." + schema.quote_identifier(name))
    return "json_object(" + ", ".join(parts) + ")"


def _trigger_sql(table: str, operation: str, columns: list[str], pk: tuple[str, ...]) -> str:
    table_q = schema.quote_identifier(table)
    trigger_name = schema.quote_identifier(f"sync_v2_{table}_{operation}")
    active = "(SELECT value FROM sync_v2_meta WHERE key='active_txid')"
    suppress = "COALESCE((SELECT value FROM sync_v2_meta WHERE key='suppress_events'),'0')"
    row_alias = "OLD" if operation in ("update", "delete") else "NEW"
    key_json = _pk_object(row_alias, pk)
    if operation == "insert":
        before_sql, after_sql = "NULL", _json_object("NEW", columns)
        changed = ""
    elif operation == "delete":
        before_sql, after_sql = _json_object("OLD", columns), "NULL"
        changed = ""
    else:
        before_sql, after_sql = _json_object("OLD", columns), _json_object("NEW", columns)
        changed = " AND (" + " OR ".join(
            f"OLD.{schema.quote_identifier(name)} IS NOT NEW.{schema.quote_identifier(name)}"
            for name in columns
        ) + ")"

    return f"""
CREATE TRIGGER {trigger_name}
AFTER {operation.upper()} ON {table_q}
WHEN {suppress} <> '1'{changed}
BEGIN
    SELECT CASE WHEN COALESCE({active}, '') = ''
        THEN RAISE(ABORT, 'sync_v2 transaction context missing') END;
    INSERT INTO sync_v2_changes(
        txid, ordinal, table_name, pk_json, operation, before_json, after_json
    )
    VALUES(
        {active},
        COALESCE((
            SELECT MAX(ordinal) + 1 FROM sync_v2_changes WHERE txid={active}
        ), 0),
        '{table.replace("'", "''")}',
        {key_json},
        '{operation}',
        {before_sql},
        {after_sql}
    );
    UPDATE sync_v2_transactions
    SET event_count=event_count+1
    WHERE txid={active};
END
"""


def install_tracking(conn: sqlite3.Connection) -> int:
    """Install/rebuild triggers for every explicitly classified shared table."""
    tables = schema.assert_schema_classified(conn)
    ensure_metadata(conn)
    try:
        conn.execute("SELECT json_object('probe',1)").fetchone()
    except sqlite3.Error as exc:
        raise JournalError("SQLite не поддерживает JSON-функции, необходимые для журнала.") from exc

    for table in tables:
        trigger_names = (
            f"sync_v2_{table}_insert",
            f"sync_v2_{table}_update",
            f"sync_v2_{table}_delete",
        )
        for name in trigger_names:
            conn.execute(f"DROP TRIGGER IF EXISTS {schema.quote_identifier(name)}")
        columns = [str(row["name"]) for row in schema.table_info(conn, table)]
        pk = schema.primary_key_columns(conn, table)
        if not pk:
            raise JournalError(f"Общая таблица {table} не имеет первичного ключа.")
        for operation in ("insert", "update", "delete"):
            conn.execute(_trigger_sql(table, operation, columns, pk))

    conn.execute(
        "UPDATE sync_v2_meta SET value='1' WHERE key='tracking_enabled'"
    )
    return len(tables) * 3


def begin_transaction(conn: sqlite3.Connection) -> str | None:
    """Reserve one monotonic sequence for the current db.session transaction."""
    if not _table_exists(conn, "sync_v2_meta"):
        return None
    if _meta(conn, "tracking_enabled", "0") != "1":
        return None
    if _meta(conn, "suppress_events", "0") == "1":
        return None
    if _meta(conn, "active_txid", ""):
        raise JournalError("Обнаружена вложенная транзакция журнала синхронизации.")

    device = ensure_metadata(conn)
    try:
        sequence = int(_meta(conn, "next_sequence", "1") or "1")
    except ValueError as exc:
        raise JournalError("Повреждён локальный счётчик событий.") from exc
    if sequence < 1:
        raise JournalError("Локальный счётчик событий должен быть положительным.")
    txid = uuid.uuid4().hex
    created = dt.datetime.now(dt.timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO sync_v2_transactions(txid,device_id,sequence,created_utc,event_count,exported) "
        "VALUES(?,?,?,?,0,0)",
        (txid, device, sequence, created),
    )
    conn.execute(
        "UPDATE sync_v2_meta SET value=? WHERE key='next_sequence'",
        (str(sequence + 1),),
    )
    conn.execute(
        "UPDATE sync_v2_meta SET value=? WHERE key='active_txid'",
        (txid,),
    )
    return txid


def finish_transaction(conn: sqlite3.Connection, txid: str | None) -> str | None:
    """Close the journal context; discard empty transactions without sequence gaps."""
    if txid is None:
        return None
    active = _meta(conn, "active_txid", "")
    if active != txid:
        raise JournalError("Контекст текущей транзакции журнала изменился.")
    row = conn.execute(
        "SELECT sequence,event_count FROM sync_v2_transactions WHERE txid=?",
        (txid,),
    ).fetchone()
    if row is None:
        raise JournalError("Запись текущей транзакции журнала отсутствует.")
    sequence, count = int(row["sequence"]), int(row["event_count"])
    conn.execute("UPDATE sync_v2_meta SET value='' WHERE key='active_txid'")
    if count == 0:
        conn.execute("DELETE FROM sync_v2_transactions WHERE txid=?", (txid,))
        conn.execute(
            "UPDATE sync_v2_meta SET value=? WHERE key='next_sequence' AND value=?",
            (str(sequence), str(sequence + 1)),
        )
        return None
    return txid


@contextlib.contextmanager
def suppress_events(conn: sqlite3.Connection) -> Iterator[None]:
    """Suppress trigger journaling inside a remote-apply transaction."""
    if not _table_exists(conn, "sync_v2_meta"):
        raise JournalError("Локальный журнал синхронизации не инициализирован.")
    previous = _meta(conn, "suppress_events", "0") or "0"
    conn.execute("UPDATE sync_v2_meta SET value='1' WHERE key='suppress_events'")
    try:
        yield
    finally:
        conn.execute(
            "UPDATE sync_v2_meta SET value=? WHERE key='suppress_events'",
            (previous,),
        )


def pending_transactions(
    conn: sqlite3.Connection,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    sql = (
        "SELECT txid,device_id,sequence,created_utc,event_count "
        "FROM sync_v2_transactions WHERE exported=0 AND event_count>0 "
        "ORDER BY sequence"
    )
    params: tuple[Any, ...] = ()
    if limit is not None:
        if type(limit) is not int or limit < 1:
            raise JournalError("Лимит пакета должен быть положительным целым числом.")
        sql += " LIMIT ?"
        params = (limit,)
    transactions = conn.execute(sql, params).fetchall()
    result: list[dict[str, Any]] = []
    for tx in transactions:
        changes = conn.execute(
            "SELECT ordinal,table_name,pk_json,operation,before_json,after_json "
            "FROM sync_v2_changes WHERE txid=? ORDER BY ordinal",
            (tx["txid"],),
        ).fetchall()
        decoded = []
        for change in changes:
            try:
                decoded.append({
                    "ordinal": int(change["ordinal"]),
                    "table": str(change["table_name"]),
                    "pk": json.loads(change["pk_json"]),
                    "operation": str(change["operation"]),
                    "before": json.loads(change["before_json"]) if change["before_json"] is not None else None,
                    "after": json.loads(change["after_json"]) if change["after_json"] is not None else None,
                })
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise JournalError("Локальная запись журнала повреждена.") from exc
        if len(decoded) != int(tx["event_count"]):
            raise JournalError("Число изменений не совпадает с заголовком транзакции.")
        result.append({
            "type": "EVENT_BATCH",
            "device_id": str(tx["device_id"]),
            "sequence": int(tx["sequence"]),
            "transaction_id": str(tx["txid"]),
            "created_utc": str(tx["created_utc"]),
            "changes": decoded,
        })
    return result


def mark_exported(conn: sqlite3.Connection, txids: list[str]) -> None:
    if not txids:
        return
    conn.executemany(
        "UPDATE sync_v2_transactions SET exported=1 WHERE txid=?",
        [(txid,) for txid in txids],
    )
