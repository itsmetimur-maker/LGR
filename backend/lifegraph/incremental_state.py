"""Reducer for device vectors, acknowledgements and legacy-cleanup barriers."""
from __future__ import annotations

import base64
import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from . import incremental_protocol as protocol
from . import incremental_schema as schema


class StateError(ValueError):
    """The append-only log contains an invalid state transition."""


_HEX_256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class DeviceState:
    device_id: str
    label: str
    registered_utc: str
    retired: bool = False


@dataclass
class SyncState:
    schema_version: int
    schema_fingerprint: str
    shared_fingerprint: str
    row_counts: dict[str, int]
    vector: dict[str, int]
    devices: dict[str, DeviceState]
    ack_vectors: dict[str, dict[str, int]]
    required_device_count: int
    legacy_cleanup_manifest: dict[str, Any] | None
    frame_count: int = 1


def validate_vector(value: Any) -> dict[str, int]:
    if not isinstance(value, dict) or len(value) > 128:
        raise StateError("Некорректный вектор устройств.")
    result: dict[str, int] = {}
    for device_id, sequence in value.items():
        if not isinstance(device_id, str) or not device_id or len(device_id) > 128:
            raise StateError("Вектор содержит некорректный идентификатор устройства.")
        if type(sequence) is not int or sequence < 0:
            raise StateError("Вектор содержит некорректный номер события.")
        if sequence > 0:
            result[device_id] = sequence
    return result


def dominates(left: dict[str, int], right: dict[str, int]) -> bool:
    return all(left.get(device_id, 0) >= sequence for device_id, sequence in right.items())


def merge_vectors(*vectors: dict[str, int]) -> dict[str, int]:
    merged: dict[str, int] = {}
    for vector in vectors:
        for device_id, sequence in validate_vector(vector).items():
            merged[device_id] = max(merged.get(device_id, 0), sequence)
    return dict(sorted(merged.items()))


def _validate_manifest(value: Any, required_device_count: int) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"files"}:
        raise StateError("Некорректный манифест старых снимков.")
    files = value["files"]
    if not isinstance(files, list) or len(files) > 1000:
        raise StateError("Некорректный список старых снимков.")
    names: set[str] = set()
    normalized = []
    for item in files:
        if not isinstance(item, dict) or set(item) != {"name", "sha256"}:
            raise StateError("Некорректная запись старого снимка.")
        name, digest = item["name"], item["sha256"]
        if (
            not isinstance(name, str)
            or not name
            or len(name) > 255
            or "/" in name
            or "\\" in name
            or name in {".", ".."}
            or ".." in Path(name).parts
        ):
            raise StateError("Имя старого снимка должно быть именем файла без пути.")
        if name in names:
            raise StateError("Манифест содержит повторяющееся имя файла.")
        if not isinstance(digest, str) or not _HEX_256.fullmatch(digest):
            raise StateError("Некорректная контрольная сумма старого снимка.")
        names.add(name)
        normalized.append({"name": name, "sha256": digest})
    return {"files": normalized, "required_device_count": required_device_count}


def checkpoint_payload(
    snapshot_path: Path,
    *,
    schema_version: int,
    schema_fingerprint: str,
    shared_fingerprint: str,
    row_counts: dict[str, int],
    device_id: str,
    device_label: str,
    registered_utc: str,
    required_device_count: int = 2,
    legacy_cleanup_files: list[dict[str, str]] | None = None,
    vector: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build the first CHECKPOINT frame from an already verified shared snapshot."""
    snapshot_path = Path(snapshot_path)
    if not snapshot_path.is_file():
        raise StateError("Файл общей контрольной точки не найден.")
    if type(schema_version) is not int or schema_version < 1:
        raise StateError("Некорректная версия схемы.")
    if not isinstance(schema_fingerprint, str) or not _HEX_256.fullmatch(schema_fingerprint):
        raise StateError("Некорректный отпечаток схемы.")
    if not isinstance(shared_fingerprint, str) or not _HEX_256.fullmatch(shared_fingerprint):
        raise StateError("Некорректный отпечаток общих данных.")
    if set(row_counts) != schema.SHARED_TABLES or any(
        type(count) is not int or count < 0 for count in row_counts.values()
    ):
        raise StateError("Счётчики строк не соответствуют списку общих таблиц.")
    if not isinstance(device_id, str) or not device_id or len(device_id) > 128:
        raise StateError("Некорректный идентификатор устройства.")
    if not isinstance(device_label, str) or not 1 <= len(device_label.strip()) <= 80:
        raise StateError("Название устройства должно содержать от 1 до 80 символов.")
    if not isinstance(registered_utc, str) or not registered_utc:
        raise StateError("Не указано время регистрации устройства.")
    if type(required_device_count) is not int or not 1 <= required_device_count <= 16:
        raise StateError("Некорректное число обязательных устройств.")

    raw_snapshot = snapshot_path.read_bytes()
    snapshot_hash = hashlib.sha256(raw_snapshot).hexdigest()
    manifest = None
    if legacy_cleanup_files is not None:
        manifest = _validate_manifest({"files": legacy_cleanup_files}, required_device_count)
    checkpoint_vector = validate_vector(vector or {})
    if any(source not in {device_id} for source in checkpoint_vector):
        raise StateError("Начальная контрольная точка может содержать только вектор первого устройства.")

    return {
        "type": "CHECKPOINT",
        "schema_version": schema_version,
        "schema_fingerprint": schema_fingerprint,
        "shared_fingerprint": shared_fingerprint,
        "row_counts": dict(sorted(row_counts.items())),
        "vector": checkpoint_vector,
        "snapshot_sha256": snapshot_hash,
        "snapshot_b64": base64.b64encode(raw_snapshot).decode("ascii"),
        "devices": [{
            "device_id": device_id,
            "label": device_label.strip(),
            "registered_utc": registered_utc,
            "retired": False,
        }],
        "ack_vectors": {device_id: dict(checkpoint_vector)},
        "required_device_count": required_device_count,
        "legacy_cleanup_manifest": manifest,
    }


def extract_checkpoint_snapshot(payload: dict[str, Any], destination: Path) -> str:
    """Verify and write the checkpoint bytes without overwriting an existing file."""
    if not isinstance(payload, dict) or payload.get("type") != "CHECKPOINT":
        raise StateError("Ожидалась контрольная точка CHECKPOINT.")
    try:
        raw = base64.b64decode(payload["snapshot_b64"], validate=True)
    except (KeyError, ValueError, TypeError) as exc:
        raise StateError("Содержимое контрольной точки повреждено.") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if digest != payload.get("snapshot_sha256"):
        raise StateError("Контрольная сумма SQLite-снимка не совпадает.")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise StateError("Файл назначения уже существует; перезапись запрещена.") from None
    return digest


def _state_from_checkpoint(frame: dict[str, Any]) -> SyncState:
    required = {
        "type",
        "schema_version",
        "schema_fingerprint",
        "shared_fingerprint",
        "row_counts",
        "vector",
        "snapshot_sha256",
        "snapshot_b64",
        "devices",
        "ack_vectors",
        "required_device_count",
        "legacy_cleanup_manifest",
    }
    if not isinstance(frame, dict) or set(frame) != required or frame.get("type") != "CHECKPOINT":
        raise StateError("Структура контрольной точки не соответствует протоколу.")
    version = frame["schema_version"]
    if type(version) is not int or version < 1:
        raise StateError("Некорректная версия схемы в контрольной точке.")
    for key in ("schema_fingerprint", "shared_fingerprint", "snapshot_sha256"):
        if not isinstance(frame[key], str) or not _HEX_256.fullmatch(frame[key]):
            raise StateError("Контрольная точка содержит некорректный хеш.")
    row_counts = frame["row_counts"]
    if not isinstance(row_counts, dict) or set(row_counts) != schema.SHARED_TABLES:
        raise StateError("Счётчики строк не соответствуют общей схеме.")
    if any(type(count) is not int or count < 0 for count in row_counts.values()):
        raise StateError("Контрольная точка содержит некорректный счётчик строк.")
    vector = validate_vector(frame["vector"])
    if type(frame["required_device_count"]) is not int or not 1 <= frame["required_device_count"] <= 16:
        raise StateError("Некорректное число обязательных устройств.")
    try:
        raw_snapshot = base64.b64decode(frame["snapshot_b64"], validate=True)
    except (ValueError, TypeError) as exc:
        raise StateError("Содержимое контрольной точки повреждено.") from exc
    if hashlib.sha256(raw_snapshot).hexdigest() != frame["snapshot_sha256"]:
        raise StateError("Контрольная сумма SQLite-снимка не совпадает.")

    raw_devices = frame["devices"]
    if not isinstance(raw_devices, list) or not raw_devices or len(raw_devices) > 16:
        raise StateError("Контрольная точка должна содержать список устройств.")
    devices: dict[str, DeviceState] = {}
    for item in raw_devices:
        if not isinstance(item, dict) or set(item) != {
            "device_id", "label", "registered_utc", "retired"
        }:
            raise StateError("Некорректная запись устройства.")
        device_id, label, registered, retired = (
            item["device_id"], item["label"], item["registered_utc"], item["retired"]
        )
        if (
            not isinstance(device_id, str)
            or not device_id
            or len(device_id) > 128
            or not isinstance(label, str)
            or not 1 <= len(label) <= 80
            or not isinstance(registered, str)
            or not registered
            or type(retired) is not bool
            or device_id in devices
        ):
            raise StateError("Некорректная или повторная запись устройства.")
        devices[device_id] = DeviceState(device_id, label, registered, retired)

    raw_acks = frame["ack_vectors"]
    if not isinstance(raw_acks, dict) or set(raw_acks) != set(devices):
        raise StateError("Подтверждения должны быть заданы для каждого устройства.")
    if any(device_id not in devices for device_id in vector):
        raise StateError("Вектор контрольной точки ссылается на незарегистрированное устройство.")
    ack_vectors = {device_id: validate_vector(vector) for device_id, vector in raw_acks.items()}
    for device_id, ack in ack_vectors.items():
        if not dominates(vector, ack):
            raise StateError("Контрольная точка содержит подтверждение будущих событий.")
        if any(source not in devices for source in ack):
            raise StateError("Подтверждение ссылается на незарегистрированное устройство.")

    manifest = _validate_manifest(frame["legacy_cleanup_manifest"], frame["required_device_count"])
    return SyncState(
        schema_version=version,
        schema_fingerprint=frame["schema_fingerprint"],
        shared_fingerprint=frame["shared_fingerprint"],
        row_counts=dict(row_counts),
        vector=vector,
        devices=devices,
        ack_vectors=ack_vectors,
        required_device_count=frame["required_device_count"],
        legacy_cleanup_manifest=manifest,
    )


def reduce_frame(state: SyncState | None, frame: dict[str, Any]) -> SyncState:
    if state is None:
        if frame.get("type") != "CHECKPOINT":
            raise StateError("Первым кадром должен быть CHECKPOINT.")
        return _state_from_checkpoint(frame)

    frame_type = frame.get("type")
    if frame_type == "CHECKPOINT":
        raise StateError("Повторная контрольная точка допустима только при полной компактации файла.")

    if frame_type == "EVENT_BATCH":
        required = {
            "type", "device_id", "sequence", "transaction_id", "created_utc", "changes"
        }
        if set(frame) != required:
            raise StateError("Некорректная структура транзакции EVENT_BATCH.")
        device_id = frame.get("device_id")
        sequence = frame.get("sequence")
        if (
            not isinstance(device_id, str)
            or not isinstance(frame.get("transaction_id"), str)
            or not frame["transaction_id"]
            or not isinstance(frame.get("created_utc"), str)
            or not frame["created_utc"]
            or not isinstance(frame.get("changes"), list)
            or not frame["changes"]
        ):
            raise StateError("В транзакции EVENT_BATCH отсутствуют обязательные поля.")
        if device_id not in state.devices or state.devices[device_id].retired:
            raise StateError("Событие поступило от незарегистрированного или отключённого устройства.")
        if type(sequence) is not int or sequence != state.vector.get(device_id, 0) + 1:
            raise StateError("В журнале обнаружен пропуск или повтор номера события.")
        state.vector[device_id] = sequence

    elif frame_type == "DEVICE_REGISTER":
        required = {"type", "device_id", "label", "registered_utc", "base_vector"}
        if set(frame) != required:
            raise StateError("Некорректная запись регистрации устройства.")
        device_id, label, registered = frame["device_id"], frame["label"], frame["registered_utc"]
        if (
            not isinstance(device_id, str)
            or not device_id
            or len(device_id) > 128
            or device_id in state.devices
            or len(state.devices) >= 16
            or not isinstance(label, str)
            or not 1 <= len(label.strip()) <= 80
            or not isinstance(registered, str)
            or not registered
        ):
            raise StateError("Устройство уже зарегистрировано или его данные некорректны.")
        base_vector = validate_vector(frame["base_vector"])
        if base_vector != state.vector:
            raise StateError("Новое устройство должно подтвердить точное текущее состояние журнала.")
        state.devices[device_id] = DeviceState(device_id, label.strip(), registered, False)
        state.ack_vectors[device_id] = dict(state.vector)

    elif frame_type == "ACK":
        required = {"type", "device_id", "ack_vector", "ack_utc"}
        if set(frame) != required:
            raise StateError("Некорректная запись подтверждения.")
        device_id = frame["device_id"]
        if (
            not isinstance(device_id, str)
            or not device_id
            or device_id not in state.devices
            or state.devices[device_id].retired
        ):
            raise StateError("Подтверждение поступило от незарегистрированного устройства.")
        if not isinstance(frame["ack_utc"], str) or not frame["ack_utc"]:
            raise StateError("В подтверждении отсутствует время.")
        ack = validate_vector(frame["ack_vector"])
        if any(source not in state.devices for source in ack):
            raise StateError("Подтверждение ссылается на неизвестное устройство.")
        if not dominates(state.vector, ack):
            raise StateError("Устройство не может подтверждать ещё не опубликованные события.")
        previous = state.ack_vectors.get(device_id, {})
        if not dominates(ack, previous):
            raise StateError("Подтверждение устройства не может откатывать прежний вектор.")
        state.ack_vectors[device_id] = ack

    elif frame_type == "DEVICE_RETIRE":
        required = {"type", "device_id", "retired_by", "retired_utc", "confirmed"}
        if set(frame) != required:
            raise StateError("Некорректная запись отключения устройства.")
        device_id, retired_by = frame["device_id"], frame["retired_by"]
        active_devices = [item for item in state.devices.values() if not item.retired]
        if (
            not isinstance(device_id, str)
            or not isinstance(retired_by, str)
            or len(active_devices) <= 1
            or device_id not in state.devices
            or state.devices[device_id].retired
            or retired_by not in state.devices
            or state.devices[retired_by].retired
            or retired_by == device_id
            or frame["confirmed"] is not True
            or not isinstance(frame["retired_utc"], str)
            or not frame["retired_utc"]
        ):
            raise StateError("Отключение устройства не подтверждено или некорректно.")
        if not dominates(state.ack_vectors.get(device_id, {}), state.vector):
            raise StateError("Нельзя отключить устройство, не подтвердившее все текущие события.")
        state.devices[device_id] = DeviceState(
            device_id,
            state.devices[device_id].label,
            state.devices[device_id].registered_utc,
            True,
        )

    else:
        raise StateError("Недопустимый тип кадра для перехода состояния.")

    state.frame_count += 1
    return state


def reduce_frames(frames: Iterable[dict[str, Any]]) -> SyncState:
    state: SyncState | None = None
    for frame in frames:
        state = reduce_frame(state, frame)
    if state is None:
        raise StateError("Журнал не содержит контрольной точки.")
    return state


def read_state(path: Path, password: str) -> tuple[SyncState, protocol.LogState]:
    holder: dict[str, SyncState] = {}

    def consume(frame: dict[str, Any]) -> None:
        holder["state"] = reduce_frame(holder.get("state"), frame)

    log_state = protocol.read_log(path, password, on_frame=consume)
    return holder["state"], log_state


def all_devices_acknowledged(state: SyncState) -> bool:
    return all(
        dominates(state.ack_vectors.get(device_id, {}), state.vector)
        for device_id in state.devices
    )


def can_compact(state: SyncState) -> bool:
    active = [device_id for device_id, device in state.devices.items() if not device.retired]
    return bool(active) and all(
        dominates(state.ack_vectors.get(device_id, {}), state.vector)
        for device_id in active
    )


def can_cleanup_legacy(state: SyncState) -> bool:
    manifest = state.legacy_cleanup_manifest
    if manifest is None:
        return False
    return (
        len(state.devices) >= state.required_device_count
        and all_devices_acknowledged(state)
    )
