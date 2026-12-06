"""Atomic, conflict-detecting application of one remote row-change transaction."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import sqlite3
from typing import Any

from . import incremental_journal as journal
from . import incremental_schema as schema


class ApplyError(ValueError):
    """A remote transaction is malformed or cannot be safely applied."""


class ConflictError(ApplyError):
    """The local row no longer matches the remote transaction's before-image."""

    def __init__(self, conflicts: list[dict[str, Any]]):
        super().__init__("Обнаружен конфликт изменений общей записи.")
        self.conflicts = conflicts


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ApplyError("Событие содержит неподдерживаемые значения.") from exc


def event_hash(batch: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(batch)).hexdigest()


def _validate_row(
    table: str,
    row: Any,
    columns: tuple[str, ...],
) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ApplyError(f"В событии отсутствует образ строки таблицы {table}.")
    if set(row) != set(columns):
        raise ApplyError(f"Набор столбцов строки {table} не совпадает со схемой.")
    for value in row.values():
        if value is not None and type(value) not in (str, int, float):
            raise ApplyError(f"Таблица {table} содержит неподдерживаемый тип значения.")
        if isinstance(value, float) and not math.isfinite(value):
            raise ApplyError(f"Таблица {table} содержит некорректное числовое значение.")
    return row


def _prepare_schema(
    conn: sqlite3.Connection,
) -> tuple[dict[str, tuple[str, ...]], dict[str, tuple[str, ...]]]:
    tables = schema.assert_schema_classified(conn)
    keys: dict[str, tuple[str, ...]] = {}
    columns: dict[str, tuple[str, ...]] = {}
    for table in tables:
        info = schema.table_info(conn, table)
        columns[table] = tuple(str(row["name"]) for row in info)
        keys[table] = schema.primary_key_columns(conn, table)
    return keys, columns


def _where_key(key: dict[str, Any], columns: tuple[str, ...]) -> tuple[str, tuple[Any, ...]]:
    if not isinstance(key, dict) or set(key) != set(columns):
        raise ApplyError("Первичный ключ события не совпадает со схемой таблицы.")
    for value in key.values():
        if value is not None and type(value) not in (str, int, float):
            raise ApplyError("Первичный ключ содержит неподдерживаемое значение.")
        if isinstance(value, float) and not math.isfinite(value):
            raise ApplyError("Первичный ключ содержит некорректное число.")
    where = " AND ".join(f"{schema.quote_identifier(col)} IS ?" for col in columns)
    return where, tuple(key[col] for col in columns)


def _row_by_key(
    conn: sqlite3.Connection,
    table: str,
    key: dict[str, Any],
    columns: tuple[str, ...],
) -> dict[str, Any] | None:
    where, values = _where_key(key, columns)
    row = conn.execute(
        f"SELECT * FROM {schema.quote_identifier(table)} WHERE {where}",
        values,
    ).fetchone()
    return dict(row) if row is not None else None


def _key_from_row(row: dict[str, Any], columns: tuple[str, ...]) -> dict[str, Any]:
    return {column: row[column] for column in columns}


def _conflict(change: dict[str, Any], current: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "table": change["table"],
        "pk": change["pk"],
        "local": current,
        "remote_before": change["before"],
        "remote_after": change["after"],
    }


def _insert_row(conn: sqlite3.Connection, table: str, row: dict[str, Any]) -> None:
    columns = tuple(row)
    names = ",".join(schema.quote_identifier(name) for name in columns)
    placeholders = ",".join("?" for _ in columns)
    conn.execute(
        f"INSERT INTO {schema.quote_identifier(table)} ({names}) VALUES ({placeholders})",
        tuple(row[name] for name in columns),
    )


def _update_row(
    conn: sqlite3.Connection,
    table: str,
    before: dict[str, Any],
    after: dict[str, Any],
    pk_columns: tuple[str, ...],
) -> None:
    old_key = _key_from_row(before, pk_columns)
    where, values = _where_key(old_key, pk_columns)
    set_clause = ",".join(f"{schema.quote_identifier(name)}=?" for name in after)
    conn.execute(
        f"UPDATE {schema.quote_identifier(table)} SET {set_clause} WHERE {where}",
        tuple(after[name] for name in after) + values,
    )


def _delete_row(
    conn: sqlite3.Connection,
    table: str,
    key: dict[str, Any],
    pk_columns: tuple[str, ...],
) -> None:
    where, values = _where_key(key, pk_columns)
    conn.execute(
        f"DELETE FROM {schema.quote_identifier(table)} WHERE {where}",
        values,
    )


def _validate_change(
    change: Any,
    table_keys: dict[str, tuple[str, ...]],
    table_columns: dict[str, tuple[str, ...]],
) -> dict[str, Any]:
    required = {"ordinal", "table", "pk", "operation", "before", "after"}
    if not isinstance(change, dict) or set(change) != required:
        raise ApplyError("Некорректная структура изменения строки.")
    if type(change["ordinal"]) is not int or change["ordinal"] < 0:
        raise ApplyError("Некорректный порядок изменений в транзакции.")
    table = change["table"]
    if not isinstance(table, str) or table not in table_keys:
        raise ApplyError("Событие ссылается на неизвестную общую таблицу.")
    operation = change["operation"]
    before, after = change["before"], change["after"]
    pk = change["pk"]
    keys = table_keys[table]
    _where_key(pk, keys)

    if operation == "insert":
        if before is not None:
            raise ApplyError("Вставка не должна содержать образ строки до изменения.")
        after = _validate_row(table, after, table_columns[table])
        if _key_from_row(after, keys) != pk:
            raise ApplyError("Первичный ключ вставляемой строки не совпадает с событием.")
    elif operation == "update":
        before = _validate_row(table, before, table_columns[table])
        after = _validate_row(table, after, table_columns[table])
        if _key_from_row(before, keys) != pk:
            raise ApplyError("Ключ обновляемой строки не совпадает с исходным образом.")
    elif operation == "delete":
        if after is not None:
            raise ApplyError("Удаление не должно содержать образ строки после изменения.")
        before = _validate_row(table, before, table_columns[table])
        if _key_from_row(before, keys) != pk:
            raise ApplyError("Первичный ключ удаляемой строки не совпадает с событием.")
    else:
        raise ApplyError("Неизвестный тип изменения строки.")
    return change


def _apply_change(
    conn: sqlite3.Connection,
    change: dict[str, Any],
    pk_columns: tuple[str, ...],
) -> dict[str, Any] | None:
    table, operation = change["table"], change["operation"]
    pk, before, after = change["pk"], change["before"], change["after"]
    current = _row_by_key(conn, table, pk, pk_columns)

    if operation == "insert":
        if current == after:
            return None
        if current is not None:
            return _conflict(change, current)
        _insert_row(conn, table, after)
        return None

    if operation == "update":
        if current == after:
            return None
        if current is None:
            new_key = _key_from_row(after, pk_columns)
            if new_key != pk:
                current_at_new_key = _row_by_key(conn, table, new_key, pk_columns)
                if current_at_new_key == after:
                    return None
            return _conflict(change, None)
        if current != before:
            return _conflict(change, current)
        _update_row(conn, table, before, after, pk_columns)
        return None

    # A delete is idempotent if the row is already absent.
    if current is None:
        return None
    if current != before:
        return _conflict(change, current)
    _delete_row(conn, table, pk, pk_columns)
    return None


def apply_batch(conn: sqlite3.Connection, batch: dict[str, Any]) -> bool:
    """Apply one remote transaction inside the caller's db.session transaction.

    Returns False for an already-applied identical event. Any conflict or
    constraint failure raises and causes the caller's transaction to roll back.
    """
    required_batch_keys = {
        "type", "device_id", "sequence", "transaction_id", "created_utc", "changes"
    }
    if not isinstance(batch, dict) or set(batch) != required_batch_keys or batch.get("type") != "EVENT_BATCH":
        raise ApplyError("Ожидалась корректная транзакция EVENT_BATCH.")
    device_id = batch.get("device_id")
    sequence = batch.get("sequence")
    transaction_id = batch.get("transaction_id")
    created = batch.get("created_utc")
    changes = batch.get("changes")
    if not isinstance(device_id, str) or not device_id.strip() or len(device_id) > 128:
        raise ApplyError("В событии отсутствует корректный идентификатор устройства.")
    if type(sequence) is not int or sequence < 1:
        raise ApplyError("Некорректный номер события.")
    if not isinstance(transaction_id, str) or not transaction_id or len(transaction_id) > 128:
        raise ApplyError("В событии отсутствует корректный идентификатор транзакции.")
    if not isinstance(created, str) or not created:
        raise ApplyError("В событии отсутствует время создания.")
    if not isinstance(changes, list) or not changes or len(changes) > 100_000:
        raise ApplyError("Число изменений в транзакции недопустимо.")
    digest = event_hash(batch)

    prior = conn.execute(
        "SELECT event_hash FROM sync_v2_applied WHERE device_id=? AND sequence=?",
        (device_id, sequence),
    ).fetchone()
    if prior is not None:
        if prior["event_hash"] == digest:
            return False
        raise ApplyError("Один номер события устройства содержит разные данные.")

    table_keys, table_columns = _prepare_schema(conn)
    normalized = [
        _validate_change(change, table_keys, table_columns) for change in changes
    ]
    if [change["ordinal"] for change in normalized] != list(range(len(normalized))):
        raise ApplyError("Нарушена последовательность строк внутри транзакции.")

    conflicts: list[dict[str, Any]] = []
    conn.execute("PRAGMA defer_foreign_keys=ON")
    try:
        with journal.suppress_events(conn):
            for change in normalized:
                conflict = _apply_change(conn, change, table_keys[change["table"]])
                if conflict is not None:
                    conflicts.append(conflict)
                    break
            if conflicts:
                raise ConflictError(conflicts)
            conn.execute(
                "INSERT INTO sync_v2_applied(device_id,sequence,transaction_id,event_hash,applied_utc) "
                "VALUES(?,?,?,?,?)",
                (
                    device_id,
                    sequence,
                    transaction_id,
                    digest,
                    dt.datetime.now(dt.timezone.utc).isoformat(),
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise ConflictError([{
            "table": None,
            "pk": None,
            "local": None,
            "remote_before": None,
            "remote_after": None,
            "constraint_error": str(exc),
        }]) from exc
    return True
