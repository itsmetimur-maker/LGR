"""First-stage coordinator for creating a shared checkpoint and publishing local deltas.

This module deliberately does not download/apply remote changes yet. It makes
checkpoint creation and append-only publication crash-recoverable and testable.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from . import incremental_apply
from . import incremental_journal as journal
from . import incremental_protocol as protocol
from . import incremental_snapshot as snapshot
from .config import Config
from .incremental_lock import locked_sync


class ExchangeError(ValueError):
    """The local journal and encrypted shared log cannot be reconciled safely."""


def _checkpoint_from_log(state: protocol.LogState) -> dict[str, Any]:
    if not state.frames:
        raise ExchangeError("Для обмена требуется полностью проверенная контрольная точка.")
    checkpoint = state.frames[0]
    required = {
        "type", "created_utc", "schema_version", "schema_fingerprint",
        "shared_fingerprint", "row_counts", "snapshot_sha256", "snapshot_b64",
        "vector",
    }
    if not isinstance(checkpoint, dict) or set(checkpoint) != required:
        raise ExchangeError("Структура облачной контрольной точки не соответствует протоколу.")
    if checkpoint.get("type") != "CHECKPOINT":
        raise ExchangeError("Первый кадр файла не является контрольной точкой.")
    if not isinstance(checkpoint.get("vector"), dict):
        raise ExchangeError("В контрольной точке отсутствует вектор событий.")
    return checkpoint


def _decode_checkpoint(checkpoint: dict[str, Any], destination: Path) -> snapshot.SnapshotInfo:
    encoded = checkpoint["snapshot_b64"]
    if not isinstance(encoded, str):
        raise ExchangeError("Содержимое контрольной точки имеет неверный формат.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ExchangeError("Содержимое контрольной точки повреждено.") from exc
    if hashlib.sha256(raw).hexdigest() != checkpoint["snapshot_sha256"]:
        raise ExchangeError("Контрольная сумма базы в контрольной точке не совпадает.")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise ExchangeError("Файл для распаковки контрольной точки уже существует.")
    destination.write_bytes(raw)
    try:
        info = snapshot.inspect_shared_snapshot(destination)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    if (
        info.schema_version != checkpoint["schema_version"]
        or info.schema_fingerprint != checkpoint["schema_fingerprint"]
        or info.shared_fingerprint != checkpoint["shared_fingerprint"]
        or info.row_counts != checkpoint["row_counts"]
    ):
        destination.unlink(missing_ok=True)
        raise ExchangeError("Содержимое контрольной точки не совпадает с её метаданными.")
    return info


@locked_sync
def initialize_log(
    cfg: Config,
    log_path: Path,
    password: str,
    *,
    device_id: str | None = None,
) -> protocol.LogState:
    """Create the first encrypted log from the current shared DB; never overwrite."""
    log_path = Path(log_path)
    if log_path.exists():
        raise ExchangeError("Файл синхронизации уже существует; инициализация запрещена.")
    cfg.ensure()

    # Install local-only metadata and triggers before taking the shared snapshot.
    conn = sqlite3.connect(cfg.db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        local_device = journal.ensure_metadata(conn, device_id)
        journal.install_tracking(conn)
        if conn.in_transaction:
            conn.commit()
        pending = journal.pending_transactions(conn)
        max_sequence = max(
            (int(item["sequence"]) for item in pending),
            default=0,
        )
        # The checkpoint contains the current complete shared state, so every
        # transaction already in the local journal is represented by its vector.
        next_sequence = int(
            conn.execute(
                "SELECT value FROM sync_v2_meta WHERE key='next_sequence'"
            ).fetchone()[0]
        )
        max_sequence = max(max_sequence, next_sequence - 1)
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()

    with tempfile.TemporaryDirectory(prefix="lgr-sync-checkpoint-") as temp_dir:
        checkpoint_path = Path(temp_dir) / "shared.db"
        info = snapshot.build_shared_snapshot(cfg.db_path, checkpoint_path)
        raw = checkpoint_path.read_bytes()
        checkpoint = {
            "type": "CHECKPOINT",
            "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "schema_version": info.schema_version,
            "schema_fingerprint": info.schema_fingerprint,
            "shared_fingerprint": info.shared_fingerprint,
            "row_counts": info.row_counts,
            "snapshot_sha256": hashlib.sha256(raw).hexdigest(),
            "snapshot_b64": base64.b64encode(raw).decode("ascii"),
            "vector": {local_device: max_sequence},
        }
        try:
            state = protocol.create_log(log_path, password, checkpoint)
            registration = {
                "type": "DEVICE_REGISTER",
                "device_id": local_device,
                "registered_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                "checkpoint_file_id": state.file_id,
                "checkpoint_shared_fingerprint": info.shared_fingerprint,
                "base_vector": checkpoint["vector"],
            }
            state = protocol.append_frame(
                log_path,
                password,
                registration,
                expected_file_hash=state.file_hash,
            )
            with sqlite3.connect(cfg.db_path, timeout=10) as local:
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('file_id',?)",
                    (state.file_id,),
                )
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('checkpoint_shared_fingerprint',?)",
                    (info.shared_fingerprint,),
                )
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('registered_device_id',?)",
                    (local_device,),
                )
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('last_shared_fingerprint',?)",
                    (info.shared_fingerprint,),
                )
                local.commit()
            return state
        except protocol.ProtocolError as exc:
            raise ExchangeError(str(exc)) from exc


def _validated_event_index(
    state: protocol.LogState,
    checkpoint: dict[str, Any],
    *,
    allow_missing_registrations: set[str] | None = None,
) -> tuple[dict[tuple[str, int], str], dict[str, int]]:
    checkpoint_vector = checkpoint["vector"]
    if not isinstance(checkpoint_vector, dict):
        raise ExchangeError("Вектор контрольной точки имеет неверный формат.")
    last_by_device: dict[str, int] = {}
    for device, sequence in checkpoint_vector.items():
        if (
            not isinstance(device, str) or not device
            or type(sequence) is not int or sequence < 0
        ):
            raise ExchangeError("Вектор контрольной точки содержит некорректные значения.")
        last_by_device[device] = sequence

    registered: set[str] = set()
    retired: set[str] = set()
    event_hashes: dict[tuple[str, int], str] = {}
    register_keys = {
        "type", "device_id", "registered_utc", "checkpoint_file_id",
        "checkpoint_shared_fingerprint", "base_vector",
    }
    ack_keys = {
        "type", "device_id", "vector", "shared_fingerprint", "observed_file_hash",
    }
    retire_keys = {"type", "device_id", "retired_by", "retired_utc"}

    for frame in state.frames[1:]:
        frame_type = frame.get("type")
        if frame_type == "DEVICE_REGISTER":
            if set(frame) != register_keys:
                raise ExchangeError("Некорректная структура регистрации устройства.")
            device = frame["device_id"]
            if not isinstance(device, str) or not device or device in registered:
                raise ExchangeError("Устройство зарегистрировано повторно или с неверным ID.")
            if (
                frame["checkpoint_file_id"] != state.file_id
                or frame["checkpoint_shared_fingerprint"] != checkpoint["shared_fingerprint"]
                or frame["base_vector"] != checkpoint_vector
                or not isinstance(frame["registered_utc"], str)
            ):
                raise ExchangeError("Регистрация устройства ссылается на другую контрольную точку.")
            registered.add(device)
            continue

        if frame_type == "EVENT_BATCH":
            required = {
                "type", "device_id", "sequence", "transaction_id", "created_utc", "changes"
            }
            if set(frame) != required:
                raise ExchangeError("Некорректная структура транзакции в облачном журнале.")
            device = frame["device_id"]
            sequence = frame["sequence"]
            if (
                not isinstance(device, str) or not device or device not in registered
                or device in retired or type(sequence) is not int or sequence < 1
                or not isinstance(frame["transaction_id"], str)
                or not frame["transaction_id"]
                or not isinstance(frame["created_utc"], str)
                or not isinstance(frame["changes"], list) or not frame["changes"]
            ):
                raise ExchangeError("Транзакция ссылается на незарегистрированное устройство или имеет неверные поля.")
            digest = incremental_apply.event_hash(frame)
            key = (device, sequence)
            if key in event_hashes:
                raise ExchangeError("Облачный журнал содержит повторный номер события устройства.")
            expected = last_by_device.get(device, 0) + 1
            if sequence != expected:
                raise ExchangeError(
                    f"Разрыв последовательности событий устройства {device}: ожидалось {expected}, получено {sequence}."
                )
            event_hashes[key] = digest
            last_by_device[device] = sequence
            continue

        if frame_type == "ACK":
            if set(frame) != ack_keys:
                raise ExchangeError("Некорректная структура подтверждения устройства.")
            device = frame["device_id"]
            vector = frame["vector"]
            if (
                not isinstance(device, str) or device not in registered or device in retired
                or not isinstance(vector, dict)
                or not isinstance(frame["shared_fingerprint"], str)
                or len(frame["shared_fingerprint"]) != 64
                or not isinstance(frame["observed_file_hash"], str)
                or len(frame["observed_file_hash"]) != 64
            ):
                raise ExchangeError("Подтверждение устройства содержит неверные поля.")
            for actor, sequence in vector.items():
                if (
                    not isinstance(actor, str) or actor not in last_by_device
                    or type(sequence) is not int or sequence < 0
                    or sequence > last_by_device[actor]
                ):
                    raise ExchangeError("Подтверждение содержит вектор событий, которых ещё нет в журнале.")
            continue

        if frame_type == "DEVICE_RETIRE":
            if set(frame) != retire_keys:
                raise ExchangeError("Некорректная структура исключения устройства.")
            device = frame["device_id"]
            retired_by = frame["retired_by"]
            if (
                not isinstance(device, str) or device not in registered or device in retired
                or not isinstance(retired_by, str) or retired_by not in registered
                or not isinstance(frame["retired_utc"], str)
            ):
                raise ExchangeError("Некорректная операция исключения устройства.")
            retired.add(device)
            continue

        raise ExchangeError("Тип кадра пока не поддерживается механизмом обмена.")

    allowed_missing = allow_missing_registrations or set()
    missing_registrations = set(checkpoint_vector) - registered - allowed_missing
    if missing_registrations:
        raise ExchangeError(
            "В облачном журнале отсутствует регистрация устройств контрольной точки: "
            + ", ".join(sorted(missing_registrations))
        )
    return event_hashes, last_by_device


def _mark_batch_published(
    cfg: Config,
    batch: dict[str, Any],
    digest: str,
) -> None:
    """Atomically mark export and local application of an event already in the log."""
    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        key = (batch["device_id"], batch["sequence"])
        prior = conn.execute(
            "SELECT event_hash FROM sync_v2_applied WHERE device_id=? AND sequence=?",
            key,
        ).fetchone()
        if prior is not None and str(prior["event_hash"]) != digest:
            raise ExchangeError("Локальная квитанция события содержит другое содержимое.")
        conn.execute(
            "INSERT OR IGNORE INTO sync_v2_applied"
            "(device_id,sequence,transaction_id,event_hash,applied_utc) "
            "VALUES(?,?,?,?,?)",
            (
                batch["device_id"],
                batch["sequence"],
                batch["transaction_id"],
                digest,
                dt.datetime.now(dt.timezone.utc).isoformat(),
            ),
        )
        conn.execute(
            "UPDATE sync_v2_transactions SET exported=1 WHERE txid=?",
            (batch["transaction_id"],),
        )
        conn.commit()


@locked_sync
def publish_pending(
    cfg: Config,
    log_path: Path,
    password: str,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    """Append local pending transactions once; recover safely after interrupted marking."""
    log_path = Path(log_path)
    try:
        state = protocol.read_log(log_path, password, include_frames=True)
    except protocol.ProtocolError as exc:
        raise ExchangeError(str(exc)) from exc
    checkpoint = _checkpoint_from_log(state)
    event_hashes, last_by_device = _validated_event_index(state, checkpoint)

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        device_row = conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()
        if device_row is None or not device_row["value"]:
            raise ExchangeError("Локальное устройство ещё не зарегистрировано в журнале.")
        device_id = str(device_row["value"])
        registrations = [
            frame for frame in state.frames[1:]
            if frame.get("type") == "DEVICE_REGISTER"
            and frame.get("device_id") == device_id
        ]
        if len(registrations) != 1:
            raise ExchangeError("В облачном журнале отсутствует однозначная регистрация устройства.")
        local_file_id = conn.execute(
            "SELECT value FROM sync_v2_receipts WHERE key='file_id'"
        ).fetchone()
        local_device_id = conn.execute(
            "SELECT value FROM sync_v2_receipts WHERE key='registered_device_id'"
        ).fetchone()
        if (
            local_file_id is None or str(local_file_id["value"]) != state.file_id
            or local_device_id is None or str(local_device_id["value"]) != device_id
        ):
            raise ExchangeError("Локальная регистрация устройства не завершена.")
        pending = journal.pending_transactions(conn, limit=limit)

    appended = 0
    covered_by_checkpoint = 0
    recovered_existing = 0
    for batch in pending:
        sequence = int(batch["sequence"])
        key = (device_id, sequence)
        digest = incremental_apply.event_hash(batch)
        checkpoint_sequence = int(checkpoint["vector"].get(device_id, 0))

        if sequence <= checkpoint_sequence:
            covered_by_checkpoint += 1
            with sqlite3.connect(cfg.db_path, timeout=10) as conn:
                journal.mark_exported(conn, [batch["transaction_id"]])
            continue

        existing_digest = event_hashes.get(key)
        if existing_digest is not None:
            if existing_digest != digest:
                raise ExchangeError(
                    "Номер локального события уже присутствует в облаке с другим содержимым."
                )
            recovered_existing += 1
            _mark_batch_published(cfg, batch, digest)
            continue

        expected = last_by_device.get(device_id, checkpoint_sequence) + 1
        if sequence != expected:
            raise ExchangeError(
                f"Локальный журнал имеет разрыв последовательности: ожидалось {expected}, получено {sequence}."
            )
        try:
            state = protocol.append_frame(
                log_path,
                password,
                batch,
                expected_file_hash=state.file_hash,
            )
        except protocol.ProtocolError as exc:
            raise ExchangeError(str(exc)) from exc
        # The append has been read back and authenticated before the local
        # journal is marked. If the process stops here, the next run recognizes
        # the already-appended event by its stable device/sequence/hash.
        event_hashes[key] = digest
        last_by_device[device_id] = sequence
        appended += 1
        _mark_batch_published(cfg, batch, digest)

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        remaining = journal.pending_transactions(conn, limit=1)
        if not remaining:
            shared_hash, _ = snapshot.shared_fingerprint(conn)
            conn.execute(
                "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                "VALUES('last_shared_fingerprint',?)",
                (shared_hash,),
            )
            conn.commit()

    return {
        "device_id": device_id,
        "appended": appended,
        "covered_by_checkpoint": covered_by_checkpoint,
        "recovered_existing": recovered_existing,
        "file_hash": state.file_hash,
        "file_size": state.file_size,
        "frame_count": state.frame_count,
    }


def inspect_checkpoint(
    log_path: Path,
    password: str,
    destination: Path,
) -> snapshot.SnapshotInfo:
    """Decode and verify the shared checkpoint to a new disposable file."""
    try:
        state = protocol.read_log(log_path, password, include_frames=True)
    except protocol.ProtocolError as exc:
        raise ExchangeError(str(exc)) from exc
    checkpoint = _checkpoint_from_log(state)
    return _decode_checkpoint(checkpoint, destination)
