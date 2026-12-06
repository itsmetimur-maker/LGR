"""Stable per-installation identity for the incremental sync journal.

The identity file is deliberately separate from device.json and from the
SQLite database. A database copied without this file cannot impersonate the
original computer.
"""
from __future__ import annotations

import os
import sqlite3
import uuid
from pathlib import Path

from . import incremental_journal as journal
from .config import Config


class IdentityError(RuntimeError):
    """The local sync identity is missing, copied or inconsistent."""


def _meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM sync_v2_meta WHERE key=?", (key,)
    ).fetchone()
    return str(row[0]) if row is not None else None


def _has_immutable_history(conn: sqlite3.Connection) -> bool:
    for table, predicate in (
        ("sync_v2_transactions", "exported=1"),
        ("sync_v2_applied", "1=1"),
        ("sync_v2_conflicts", "1=1"),
        ("sync_v2_receipts", "1=1"),
    ):
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        if exists and conn.execute(
            f'SELECT 1 FROM "{table}" WHERE {predicate} LIMIT 1'
        ).fetchone() is not None:
            return True
    return False


def _set_id(conn: sqlite3.Connection, old_id: str | None, new_id: str) -> None:
    transactions = conn.execute(
        "SELECT DISTINCT device_id FROM sync_v2_transactions"
    ).fetchall()
    old_ids = {str(row[0]) for row in transactions}
    if len(old_ids) > 1:
        raise IdentityError("Локальный журнал содержит несколько идентификаторов устройств.")
    if old_ids and old_id is not None and old_ids != {old_id}:
        raise IdentityError("Идентификаторы транзакций не совпадают с локальной идентичностью.")
    if old_ids and old_id is None:
        raise IdentityError("У транзакций есть история, но отсутствует идентификатор устройства.")

    if old_id and old_id != new_id:
        conn.execute(
            "UPDATE sync_v2_transactions SET device_id=? WHERE device_id=?",
            (new_id, old_id),
        )
    conn.execute(
        "INSERT INTO sync_v2_meta(key,value) VALUES('device_id',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (new_id,),
    )


def _read_file(path: Path) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise IdentityError("Не удалось прочитать локальный идентификатор устройства.") from exc
    if not value or len(value) > 128:
        raise IdentityError("Файл локального идентификатора пуст или повреждён.")
    return value


def _create_file(path: Path, value: str) -> str:
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(value + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return value
    except FileExistsError:
        return _read_file(path)
    except OSError as exc:
        raise IdentityError("Не удалось сохранить локальный идентификатор устройства.") from exc


def ensure_identity(
    cfg: Config,
    conn: sqlite3.Connection,
    requested_id: str | None = None,
) -> str:
    """Get/create this installation's ID and safely reassign unpublished rows."""
    cfg.ensure()
    if requested_id is not None and (
        not isinstance(requested_id, str)
        or not requested_id.strip()
        or len(requested_id) > 128
    ):
        raise IdentityError("Некорректный идентификатор устройства.")

    # Ensure protocol metadata exists before comparing the durable identity.
    journal.ensure_metadata(conn)
    path = cfg.data_dir / ".lifegraph-sync-v2-device-id"
    old_id = _meta(conn, "device_id")
    immutable_history = _has_immutable_history(conn)

    if path.exists():
        file_id = _read_file(path)
        if requested_id is not None and requested_id.strip() != file_id:
            raise IdentityError(
                "Запрошенный идентификатор не совпадает с файлом этого устройства."
            )
        if old_id != file_id:
            if immutable_history:
                raise IdentityError(
                    "Файл и база содержат разные идентификаторы при наличии истории синхронизации."
                )
            _set_id(conn, old_id, file_id)
        return file_id

    if immutable_history:
        raise IdentityError(
            "Отсутствует файл идентичности устройства, но в базе уже есть история синхронизации. "
            "Автоматическая смена ID запрещена."
        )

    new_id = requested_id.strip() if requested_id is not None else uuid.uuid4().hex
    written_id = _create_file(path, new_id)
    if written_id != new_id and requested_id is not None:
        raise IdentityError(
            "Другой процесс уже создал файл идентичности с другим идентификатором."
        )
    if old_id != written_id:
        _set_id(conn, old_id, written_id)
    return written_id
