"""Device administration and synchronization readiness checks."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import tempfile
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Any

from . import incremental_state as state
from . import incremental_protocol as protocol
from . import incremental_snapshot as snapshot
from . import incremental_journal as journal
from . import incremental_identity as identity
from .config import Config
from .incremental_lock import locked_sync


class AdminError(ValueError):
    """A device-management operation is not safe or not permitted."""


def inspect_sync_state(log_path: Path, password: str) -> dict[str, Any]:
    try:
        current, log = state.read_state(log_path, password)
    except (protocol.ProtocolError, state.StateError) as exc:
        raise AdminError(str(exc)) from exc

    devices: list[dict[str, Any]] = []
    for device_id, device in sorted(current.devices.items()):
        ack = current.ack_vectors.get(device_id, {})
        required_vector = (
            device.retired_vector if device.retired and device.retired_vector is not None
            else current.vector
        )
        missing = {
            actor: sequence
            for actor, sequence in required_vector.items()
            if ack.get(actor, 0) < sequence
        }
        devices.append({
            "device_id": device_id,
            "registered_utc": device.registered_utc,
            "retired": device.retired,
            "ack_vector": dict(sorted(ack.items())),
            "missing": dict(sorted(missing.items())),
            "acknowledged": not missing,
        })

    return {
        "file_id": log.file_id,
        "file_hash": log.file_hash,
        "file_size": log.file_size,
        "frame_count": log.frame_count,
        "vector": dict(sorted(current.vector.items())),
        "devices": devices,
        "can_compact": state.can_compact(current),
        "can_cleanup_legacy": state.can_cleanup_legacy(current),
        "required_device_count": current.required_device_count,
    }


@locked_sync
def retire_device(
    cfg: Config,
    log_path: Path,
    password: str,
    device_id: str,
    *,
    confirmation: str,
) -> dict[str, Any]:
    """Retire an acknowledged device only after explicit user confirmation."""
    if confirmation != "ДА":
        raise AdminError("Для отключения устройства требуется явное подтверждение «ДА».")
    try:
        current, log = state.read_state(log_path, password)
    except (protocol.ProtocolError, state.StateError) as exc:
        raise AdminError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        row = conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()
        if row is None or not row[0]:
            raise AdminError("Локальное устройство не зарегистрировано.")
        retired_by = str(row[0])

    target = current.devices.get(device_id)
    if target is None or target.retired:
        raise AdminError("Устройство не найдено или уже отключено.")
    if device_id == retired_by:
        raise AdminError("Нельзя отключить устройство, с которого выполняется операция.")
    if not state.dominates(current.ack_vectors.get(device_id, {}), current.vector):
        raise AdminError("Устройство ещё не подтвердило все опубликованные изменения.")

    frame = {
        "type": "DEVICE_RETIRE",
        "device_id": device_id,
        "retired_by": retired_by,
        "retired_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    try:
        state.reduce_frame(current, frame)
        updated = protocol.append_frame(
            log_path,
            password,
            frame,
            expected_file_hash=log.file_hash,
        )
        verified, _ = state.read_state(log_path, password)
    except (protocol.ProtocolError, state.StateError) as exc:
        raise AdminError(str(exc)) from exc

    return {
        "device_id": device_id,
        "retired": verified.devices[device_id].retired,
        "can_compact": state.can_compact(verified),
        "file_hash": updated.file_hash,
    }



def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@locked_sync
def compact_log(
    cfg: Config,
    log_path: Path,
    password: str,
) -> dict[str, Any]:
    """Replace a fully acknowledged event history with one verified checkpoint."""
    log_path = Path(log_path)
    try:
        log = protocol.read_log(log_path, password, include_frames=True)
        current = state.reduce_frames(log.frames, file_id=log.file_id)
    except (protocol.ProtocolError, state.StateError) as exc:
        raise AdminError(str(exc)) from exc

    if not state.can_compact(current):
        raise AdminError("Уплотнение запрещено: не все активные устройства подтвердили весь журнал.")

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        device_row = conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()
        if device_row is None or not device_row["value"]:
            raise AdminError("Локальное устройство не зарегистрировано.")
        local_device = str(device_row["value"])
        local_hash, row_counts = snapshot.shared_fingerprint(conn)
        pending = journal.pending_transactions(conn, limit=1)
        last_shared = conn.execute(
            "SELECT value FROM sync_v2_receipts WHERE key='last_shared_fingerprint'"
        ).fetchone()
    if local_device not in current.devices or current.devices[local_device].retired:
        raise AdminError("Уплотнение может выполнять только активное зарегистрированное устройство.")
    if pending:
        raise AdminError("Есть неопубликованные локальные изменения; сначала выполните обмен.")
    if local_hash != (last_shared[0] if last_shared else None):
        raise AdminError("Локальная база не совпадает с последним подтверждённым состоянием.")
    if current.vector == current.checkpoint_vector and (
        local_hash != current.shared_fingerprint or row_counts != current.row_counts
    ):
        raise AdminError("Локальная база не совпадает с исходной контрольной точкой.")

    active_ids = [
        device_id for device_id, device in current.devices.items() if not device.retired
    ]
    if current.vector != current.checkpoint_vector:
        latest_acks: dict[str, dict[str, Any]] = {}
        for frame in log.frames[1:]:
            if frame.get("type") == "ACK":
                latest_acks[str(frame["device_id"])] = frame
        for device_id in active_ids:
            ack = latest_acks.get(device_id)
            if (
                ack is None
                or not state.dominates(ack.get("vector", {}), current.vector)
                or ack.get("shared_fingerprint") != local_hash
            ):
                raise AdminError(
                    "Уплотнение запрещено: нет подтверждения полного итогового состояния от каждого активного устройства."
                )
    elif local_hash != current.shared_fingerprint:
        raise AdminError("Локальная база не совпадает с исходной контрольной точкой.")

    cfg.ensure()
    with tempfile.TemporaryDirectory(prefix="lgr-sync-compact-") as temp_dir:
        checkpoint_path = Path(temp_dir) / "shared.db"
        info = snapshot.build_shared_snapshot(cfg.db_path, checkpoint_path)
        if info.shared_fingerprint != local_hash or info.row_counts != row_counts:
            raise AdminError("Общие данные изменились во время подготовки уплотнения.")
        checkpoint = state.checkpoint_payload(
            checkpoint_path,
            schema_version=info.schema_version,
            schema_fingerprint=info.schema_fingerprint,
            shared_fingerprint=info.shared_fingerprint,
            row_counts=info.row_counts,
            vector=current.vector,
            created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
        )
        temporary_log = log_path.with_name(
            log_path.name + ".compact-" + uuid.uuid4().hex + ".tmp"
        )
        try:
            new_log = protocol.create_log(temporary_log, password, checkpoint)
            active_actor = active_ids[0]
            for device_id, device in sorted(current.devices.items()):
                registration = {
                    "type": "DEVICE_REGISTER",
                    "device_id": device_id,
                    "registered_utc": device.registered_utc,
                    "checkpoint_file_id": new_log.file_id,
                    "checkpoint_shared_fingerprint": info.shared_fingerprint,
                    "base_vector": checkpoint["vector"],
                }
                new_log = protocol.append_frame(
                    temporary_log,
                    password,
                    registration,
                    expected_file_hash=new_log.file_hash,
                )
                if device.retired:
                    retired_frame = {
                        "type": "DEVICE_RETIRE",
                        "device_id": device_id,
                        "retired_by": active_actor,
                        "retired_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                    }
                    new_log = protocol.append_frame(
                        temporary_log,
                        password,
                        retired_frame,
                        expected_file_hash=new_log.file_hash,
                    )

            verified_log = protocol.read_log(
                temporary_log, password, include_frames=True
            )
            verified_state = state.reduce_frames(
                verified_log.frames, file_id=verified_log.file_id
            )
            if (
                not state.can_compact(verified_state)
                or verified_state.vector != current.vector
                or verified_state.shared_fingerprint != info.shared_fingerprint
            ):
                raise AdminError("Новая контрольная точка не прошла итоговую проверку.")

            # Dropbox has no compare-and-swap. Recheck the exact old file hash
            # immediately before replacement; keep a verified local recovery copy.
            latest_old = protocol.read_log(log_path, password)
            if latest_old.file_hash != log.file_hash:
                raise AdminError("Облачный файл изменился во время уплотнения; операция отменена.")
            with sqlite3.connect(cfg.db_path, timeout=10) as conn:
                current_hash, _ = snapshot.shared_fingerprint(conn)
                if current_hash != info.shared_fingerprint or journal.pending_transactions(conn, limit=1):
                    raise AdminError("Локальная база изменилась во время уплотнения; операция отменена.")

            backup_path = cfg.backups_dir / (
                "lifegraph-sync-" + log.file_id + ".lgrsync.bak"
            )
            if backup_path.exists():
                raise AdminError("Резервная копия старого журнала уже существует; перезапись запрещена.")
            shutil.copy2(log_path, backup_path)
            if _sha256_file(backup_path) != _sha256_file(log_path):
                backup_path.unlink(missing_ok=True)
                raise AdminError("Не удалось проверить резервную копию старого журнала.")

            os.replace(temporary_log, log_path)
            try:
                final_log = protocol.read_log(log_path, password, include_frames=True)
                final_state = state.reduce_frames(
                    final_log.frames, file_id=final_log.file_id
                )
                if (
                    final_log.file_id != verified_log.file_id
                    or final_log.file_hash != verified_log.file_hash
                    or not state.can_compact(final_state)
                ):
                    raise AdminError("Новый облачный файл не прошёл проверку после замены.")
            except BaseException:
                shutil.copy2(backup_path, log_path)
                raise

            with sqlite3.connect(cfg.db_path, timeout=10) as conn:
                values = {
                    "file_id": final_log.file_id,
                    "checkpoint_shared_fingerprint": info.shared_fingerprint,
                    "last_shared_fingerprint": info.shared_fingerprint,
                    "last_ack_shared_fingerprint": info.shared_fingerprint,
                    "last_ack_vector": json.dumps(current.vector, sort_keys=True),
                    "last_file_hash": final_log.file_hash,
                    "last_ack_file_hash": final_log.file_hash,
                    "last_frame_count": str(final_log.frame_count),
                }
                conn.executemany(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES(?,?)",
                    list(values.items()),
                )
                conn.commit()

            return {
                "old_file_id": log.file_id,
                "new_file_id": final_log.file_id,
                "backup_path": str(backup_path),
                "file_hash": final_log.file_hash,
                "file_size": final_log.file_size,
                "frame_count": final_log.frame_count,
                "vector": current.vector,
            }
        finally:
            temporary_log.unlink(missing_ok=True)


@locked_sync
def adopt_compacted_log(
    cfg: Config,
    log_path: Path,
    password: str,
) -> dict[str, Any]:
    """Adopt a compacted checkpoint only if this device had acknowledged it."""
    try:
        log = protocol.read_log(log_path, password, include_frames=True)
        checkpoint = incremental_engine._checkpoint_from_log(log)
        current = state.reduce_frames(log.frames, file_id=log.file_id)
    except (protocol.ProtocolError, state.StateError, incremental_engine.ExchangeError) as exc:
        raise AdminError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        device_row = conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()
        if device_row is None or not device_row["value"]:
            raise AdminError("Локальное устройство не зарегистрировано.")
        device_id = str(device_row["value"])
        device = current.devices.get(device_id)
        if device is None or device.retired:
            raise AdminError("Устройство отсутствует в новом журнале или отключено.")
        old_file_id = _receipt(conn, "file_id")
        if old_file_id == log.file_id:
            return {"adopted": False, "file_id": log.file_id}
        try:
            ack_vector = json.loads(_receipt(conn, "last_ack_vector") or "{}")
            ack_vector = state.validate_vector(ack_vector)
        except (TypeError, ValueError, state.StateError) as exc:
            raise AdminError("Локальная квитанция подтверждения повреждена.") from exc
        local_hash, counts = snapshot.shared_fingerprint(conn)
        if (
            not state.dominates(ack_vector, checkpoint["vector"])
            or _receipt(conn, "last_ack_shared_fingerprint")
            != checkpoint["shared_fingerprint"]
            or local_hash != checkpoint["shared_fingerprint"]
            or counts != checkpoint["row_counts"]
        ):
            raise AdminError(
                "Этот компьютер не подтвердил данные новой контрольной точки. "
                "Автоматическое принятие запрещено."
            )
        values = {
            "file_id": log.file_id,
            "checkpoint_shared_fingerprint": checkpoint["shared_fingerprint"],
            "last_shared_fingerprint": checkpoint["shared_fingerprint"],
            "last_ack_shared_fingerprint": checkpoint["shared_fingerprint"],
            "last_ack_vector": json.dumps(checkpoint["vector"], sort_keys=True),
            "last_file_hash": log.file_hash,
            "last_ack_file_hash": log.file_hash,
            "last_frame_count": str(log.frame_count),
        }
        conn.executemany(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES(?,?)",
            list(values.items()),
        )
        conn.commit()

    return {
        "adopted": True,
        "device_id": device_id,
        "old_file_id": old_file_id,
        "new_file_id": log.file_id,
        "shared_fingerprint": checkpoint["shared_fingerprint"],
    }
