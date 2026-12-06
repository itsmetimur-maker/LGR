"""Device administration and synchronization readiness checks."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from . import incremental_state as state
from . import incremental_protocol as protocol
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
        missing = {
            actor: sequence
            for actor, sequence in current.vector.items()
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

    with cfg.db_path.open("rb"):
        pass
    import sqlite3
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
