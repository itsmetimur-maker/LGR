"""Prepare remote changes in a disposable copy of the local database.

No function in this module writes to the live application database. A separate,
explicit commit step will be added after staging behavior is fully tested.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import incremental_apply
from . import incremental_engine
from . import incremental_journal as journal
from . import incremental_protocol as protocol
from . import incremental_snapshot as snapshot
from . import incremental_schema as schema
from .config import Config


class ReceiveError(ValueError):
    """Remote state cannot safely be prepared against the local database."""


@dataclass(frozen=True)
class ReceivePlan:
    staging_path: Path
    file_id: str
    file_hash: str
    frame_count: int
    applied_transactions: int
    shared_fingerprint: str
    row_counts: dict[str, int]


def _receipt(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM sync_v2_receipts WHERE key=?", (key,)
    ).fetchone()
    return str(row[0]) if row else None


def register_device(
    cfg: Config,
    log_path: Path,
    password: str,
) -> dict[str, Any]:
    """Register an existing local DB only when it exactly matches the checkpoint."""
    try:
        state = protocol.read_log(log_path, password, include_frames=True)
        checkpoint = incremental_engine._checkpoint_from_log(state)
    except (protocol.ProtocolError, incremental_engine.ExchangeError) as exc:
        raise ReceiveError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        device_id = journal.ensure_metadata(conn)
        journal.install_tracking(conn)
        local_hash, local_counts = snapshot.shared_fingerprint(conn)
        if (
            local_hash != checkpoint["shared_fingerprint"]
            or local_counts != checkpoint["row_counts"]
        ):
            raise ReceiveError(
                "Локальная общая база не совпадает с контрольной точкой. "
                "Автоматическая регистрация без сопоставления данных запрещена."
            )
        existing_file = _receipt(conn, "file_id")
        existing_checkpoint = _receipt(conn, "checkpoint_shared_fingerprint")
        if existing_file and (
            existing_file != state.file_id
            or existing_checkpoint != checkpoint["shared_fingerprint"]
        ):
            raise ReceiveError("Устройство уже зарегистрировано в другом облачном журнале.")
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('file_id',?)",
            (state.file_id,),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
            "VALUES('checkpoint_shared_fingerprint',?)",
            (checkpoint["shared_fingerprint"],),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('registered_device_id',?)",
            (device_id,),
        )
        conn.commit()

    return {
        "device_id": device_id,
        "file_id": state.file_id,
        "checkpoint_shared_fingerprint": checkpoint["shared_fingerprint"],
        "local_row_counts": local_counts,
    }


def prepare_receive(
    cfg: Config,
    log_path: Path,
    password: str,
    staging_path: Path,
) -> ReceivePlan:
    """Apply verified remote transactions to a full disposable copy of local DB."""
    log_path = Path(log_path)
    staging_path = Path(staging_path)
    if staging_path.exists():
        raise ReceiveError("Файл временной базы уже существует; перезапись запрещена.")

    try:
        state = protocol.read_log(log_path, password, include_frames=True)
        checkpoint = incremental_engine._checkpoint_from_log(state)
    except (protocol.ProtocolError, incremental_engine.ExchangeError) as exc:
        raise ReceiveError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as local:
        local.row_factory = sqlite3.Row
        file_id = _receipt(local, "file_id")
        checkpoint_hash = _receipt(local, "checkpoint_shared_fingerprint")
        device_id = _receipt(local, "registered_device_id")
        if (
            file_id != state.file_id
            or checkpoint_hash != checkpoint["shared_fingerprint"]
            or not device_id
        ):
            raise ReceiveError("Устройство не зарегистрировано в этой контрольной точке.")

        local_schema = schema.schema_fingerprint(local)
        local_version = int(local.execute("PRAGMA user_version").fetchone()[0])
        if (
            local_schema != checkpoint["schema_fingerprint"]
            or local_version != checkpoint["schema_version"]
        ):
            raise ReceiveError("Версия или структура локальной общей базы отличается от облачной.")

    # Validate the frame sequence before touching even the staging database.
    try:
        event_hashes, _ = incremental_engine._validated_event_index(state, checkpoint)
    except incremental_engine.ExchangeError as exc:
        raise ReceiveError(str(exc)) from exc

    staging_path.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(cfg.db_path, timeout=10)
    target = sqlite3.connect(staging_path, timeout=10)
    target.row_factory = sqlite3.Row
    applied = 0
    try:
        source.backup(target)
        target.execute("PRAGMA foreign_keys=ON")
        target.execute("BEGIN IMMEDIATE")
        for frame in state.frames[1:]:
            if frame.get("type") != "EVENT_BATCH":
                continue
            # Verify each event's canonical hash again at the application boundary.
            key = (str(frame["device_id"]), int(frame["sequence"]))
            if key not in event_hashes:
                raise ReceiveError("Транзакция отсутствует в проверенном индексе журнала.")
            if incremental_apply.apply_batch(target, frame):
                applied += 1
        target.commit()

        integrity = str(target.execute("PRAGMA integrity_check").fetchone()[0])
        if integrity.lower() != "ok":
            raise ReceiveError("Временная база не прошла SQLite integrity_check.")
        violations = target.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise ReceiveError("Временная база содержит нарушения внешних ключей.")
        final_hash, counts = snapshot.shared_fingerprint(target)
        return ReceivePlan(
            staging_path=staging_path,
            file_id=state.file_id,
            file_hash=state.file_hash,
            frame_count=state.frame_count,
            applied_transactions=applied,
            shared_fingerprint=final_hash,
            row_counts=counts,
        )
    except BaseException:
        if target.in_transaction:
            target.rollback()
        target.close()
        source.close()
        staging_path.unlink(missing_ok=True)
        raise
    finally:
        try:
            target.close()
        except sqlite3.Error:
            pass
        source.close()
