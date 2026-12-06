"""State reducer for the checkpoint, device-registration, event and ACK frames."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import os
import re
from dataclasses import dataclass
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
    registered_utc: str
    checkpoint_file_id: str
    retired: bool = False
    retired_vector: dict[str, int] | None = None


@dataclass
class SyncState:
    schema_version: int
    schema_fingerprint: str
    shared_fingerprint: str
    row_counts: dict[str, int]
    checkpoint_vector: dict[str, int]
    vector: dict[str, int]
    devices: dict[str, DeviceState]
    ack_vectors: dict[str, dict[str, int]]
    required_device_count: int = 2
    legacy_cleanup_manifest: dict[str, Any] | None = None
    frame_count: int = 1
    file_id: str | None = None


def _validate_legacy_cleanup_manifest(
    files: Any,
    required_device_count: Any,
) -> tuple[dict[str, Any], int]:
    if type(required_device_count) is not int or not 1 <= required_device_count <= 16:
        raise StateError("Некорректное число обязательных устройств.")
    if not isinstance(files, list) or not files or len(files) > 1000:
        raise StateError("Манифест старых файлов пуст или содержит слишком много записей.")
    names: set[str] = set()
    normalized: list[dict[str, str]] = []
    for item in files:
        if not isinstance(item, dict) or set(item) != {"name", "sha256"}:
            raise StateError("Некорректная запись в манифесте старых файлов.")
        name, digest = item["name"], item["sha256"]
        if (
            not isinstance(name, str) or not name or len(name) > 255
            or name in {".", ".."} or "/" in name or "\\" in name
            or ".." in Path(name).parts
        ):
            raise StateError("Манифест должен содержать только имена файлов без путей.")
        if name in names:
            raise StateError("Манифест содержит повторное имя файла.")
        if not isinstance(digest, str) or not _HEX_256.fullmatch(digest):
            raise StateError("Манифест содержит некорректную контрольную сумму.")
        names.add(name)
        normalized.append({"name": name, "sha256": digest})
    return {"files": sorted(normalized, key=lambda item: item["name"])}, required_device_count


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
    return dict(sorted(result.items()))


def dominates(left: dict[str, int], right: dict[str, int]) -> bool:
    return all(left.get(device_id, 0) >= sequence for device_id, sequence in right.items())


def merge_vectors(*vectors: dict[str, int]) -> dict[str, int]:
    merged: dict[str, int] = {}
    for vector in vectors:
        for device_id, sequence in validate_vector(vector).items():
            merged[device_id] = max(merged.get(device_id, 0), sequence)
    return dict(sorted(merged.items()))


def checkpoint_payload(
    snapshot_path: Path,
    *,
    schema_version: int,
    schema_fingerprint: str,
    shared_fingerprint: str,
    row_counts: dict[str, int],
    vector: dict[str, int] | None = None,
    created_utc: str | None = None,
) -> dict[str, Any]:
    """Build the checkpoint envelope used by incremental_engine."""
    snapshot_path = Path(snapshot_path)
    if not snapshot_path.is_file():
        raise StateError("Файл общей контрольной точки не найден.")
    if type(schema_version) is not int or schema_version < 1:
        raise StateError("Некорректная версия схемы.")
    for value in (schema_fingerprint, shared_fingerprint):
        if not isinstance(value, str) or not _HEX_256.fullmatch(value):
            raise StateError("Некорректный отпечаток контрольной точки.")
    if set(row_counts) != schema.SHARED_TABLES or any(
        type(count) is not int or count < 0 for count in row_counts.values()
    ):
        raise StateError("Счётчики строк не соответствуют списку общих таблиц.")
    created = created_utc or dt.datetime.now(dt.timezone.utc).isoformat()
    if not isinstance(created, str) or not created:
        raise StateError("Не указано время создания контрольной точки.")
    raw = snapshot_path.read_bytes()
    return {
        "type": "CHECKPOINT",
        "created_utc": created,
        "schema_version": schema_version,
        "schema_fingerprint": schema_fingerprint,
        "shared_fingerprint": shared_fingerprint,
        "row_counts": dict(sorted(row_counts.items())),
        "snapshot_sha256": hashlib.sha256(raw).hexdigest(),
        "snapshot_b64": base64.b64encode(raw).decode("ascii"),
        "vector": validate_vector(vector or {}),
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


def _state_from_checkpoint(
    frame: dict[str, Any],
    *,
    required_device_count: int,
    legacy_cleanup_manifest: dict[str, Any] | None,
) -> SyncState:
    required = {
        "type", "created_utc", "schema_version", "schema_fingerprint",
        "shared_fingerprint", "row_counts", "snapshot_sha256",
        "snapshot_b64", "vector",
    }
    if not isinstance(frame, dict) or set(frame) != required or frame.get("type") != "CHECKPOINT":
        raise StateError("Структура контрольной точки не соответствует протоколу.")
    if not isinstance(frame["created_utc"], str) or not frame["created_utc"]:
        raise StateError("В контрольной точке отсутствует время создания.")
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
    if type(required_device_count) is not int or not 1 <= required_device_count <= 16:
        raise StateError("Некорректное число обязательных устройств.")
    try:
        raw_snapshot = base64.b64decode(frame["snapshot_b64"], validate=True)
    except (ValueError, TypeError) as exc:
        raise StateError("Содержимое контрольной точки повреждено.") from exc
    if hashlib.sha256(raw_snapshot).hexdigest() != frame["snapshot_sha256"]:
        raise StateError("Контрольная сумма SQLite-снимка не совпадает.")
    return SyncState(
        schema_version=version,
        schema_fingerprint=frame["schema_fingerprint"],
        shared_fingerprint=frame["shared_fingerprint"],
        row_counts=dict(row_counts),
        checkpoint_vector=vector,
        vector=dict(vector),
        devices={},
        ack_vectors={},
        required_device_count=required_device_count,
        legacy_cleanup_manifest=legacy_cleanup_manifest,
    )


def reduce_frame(
    state: SyncState | None,
    frame: dict[str, Any],
    *,
    required_device_count: int = 2,
    legacy_cleanup_manifest: dict[str, Any] | None = None,
) -> SyncState:
    if state is None:
        if not isinstance(frame, dict) or frame.get("type") != "CHECKPOINT":
            raise StateError("Первым кадром должен быть CHECKPOINT.")
        return _state_from_checkpoint(
            frame,
            required_device_count=required_device_count,
            legacy_cleanup_manifest=legacy_cleanup_manifest,
        )

    frame_type = frame.get("type")
    if frame_type == "CHECKPOINT":
        raise StateError("Повторная контрольная точка допустима только при полной компактации файла.")

    if frame_type == "DEVICE_REGISTER":
        required = {
            "type", "device_id", "registered_utc", "checkpoint_file_id",
            "checkpoint_shared_fingerprint", "base_vector",
        }
        if set(frame) != required:
            raise StateError("Некорректная структура регистрации устройства.")
        device_id = frame["device_id"]
        file_id = frame["checkpoint_file_id"]
        if (
            not isinstance(device_id, str)
            or not device_id
            or len(device_id) > 128
            or device_id in state.devices
            or len(state.devices) >= 16
            or not isinstance(frame["registered_utc"], str)
            or not frame["registered_utc"]
            or not isinstance(file_id, str)
            or not file_id
            or frame["checkpoint_shared_fingerprint"] != state.shared_fingerprint
        ):
            raise StateError("Устройство зарегистрировано повторно или ссылается на другую контрольную точку.")
        base_vector = validate_vector(frame["base_vector"])
        if base_vector != state.checkpoint_vector:
            raise StateError("Регистрация должна ссылаться на исходный вектор контрольной точки.")
        state.devices[device_id] = DeviceState(
            device_id,
            frame["registered_utc"],
            file_id,
            False,
        )
        state.ack_vectors[device_id] = dict(state.checkpoint_vector)

    elif frame_type == "EVENT_BATCH":
        required = {
            "type", "device_id", "sequence", "transaction_id", "created_utc", "changes"
        }
        if set(frame) != required:
            raise StateError("Некорректная структура транзакции EVENT_BATCH.")
        device_id = frame["device_id"]
        sequence = frame["sequence"]
        if (
            not isinstance(device_id, str)
            or device_id not in state.devices
            or state.devices[device_id].retired
            or type(sequence) is not int
            or sequence != state.vector.get(device_id, 0) + 1
            or not isinstance(frame["transaction_id"], str)
            or not frame["transaction_id"]
            or not isinstance(frame["created_utc"], str)
            or not frame["created_utc"]
            or not isinstance(frame["changes"], list)
            or not frame["changes"]
        ):
            raise StateError("Событие поступило от незарегистрированного устройства или нарушает последовательность.")
        state.vector[device_id] = sequence

    elif frame_type == "ACK":
        required = {
            "type", "device_id", "vector", "shared_fingerprint", "observed_file_hash"
        }
        if set(frame) != required:
            raise StateError("Некорректная структура подтверждения.")
        device_id = frame["device_id"]
        if (
            not isinstance(device_id, str)
            or device_id not in state.devices
            or state.devices[device_id].retired
        ):
            raise StateError("Подтверждение поступило от незарегистрированного устройства.")
        ack = validate_vector(frame["vector"])
        if (
            not isinstance(frame["shared_fingerprint"], str)
            or not _HEX_256.fullmatch(frame["shared_fingerprint"])
            or not isinstance(frame["observed_file_hash"], str)
            or not _HEX_256.fullmatch(frame["observed_file_hash"])
        ):
            raise StateError("Подтверждение содержит некорректные контрольные суммы.")
        if any(source not in state.devices for source in ack):
            raise StateError("Подтверждение ссылается на неизвестное устройство.")
        if not dominates(state.vector, ack):
            raise StateError("Устройство не может подтверждать ещё не опубликованные события.")
        previous = state.ack_vectors.get(device_id, {})
        if not dominates(ack, previous):
            raise StateError("Подтверждение устройства не может откатывать прежний вектор.")
        state.ack_vectors[device_id] = ack

    elif frame_type == "LEGACY_CLEANUP_MANIFEST":
        required = {"type", "files", "required_device_count", "created_utc"}
        if set(frame) != required:
            raise StateError("Некорректная структура манифеста старых файлов.")
        if state.legacy_cleanup_manifest is not None:
            raise StateError("Манифест старых файлов уже зафиксирован и не может быть заменён.")
        if not isinstance(frame["created_utc"], str) or not frame["created_utc"]:
            raise StateError("В манифесте отсутствует время создания.")
        manifest, required_count = _validate_legacy_cleanup_manifest(
            frame["files"], frame["required_device_count"]
        )
        state.legacy_cleanup_manifest = manifest
        state.required_device_count = required_count

    elif frame_type == "DEVICE_RETIRE":
        required = {"type", "device_id", "retired_by", "retired_utc"}
        if set(frame) != required:
            raise StateError("Некорректная структура отключения устройства.")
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
            or not isinstance(frame["retired_utc"], str)
            or not frame["retired_utc"]
        ):
            raise StateError("Отключение устройства не подтверждено или некорректно.")
        if not dominates(state.ack_vectors.get(device_id, {}), state.vector):
            raise StateError("Нельзя отключить устройство, не подтвердившее все текущие события.")
        state.devices[device_id] = DeviceState(
            device_id,
            state.devices[device_id].registered_utc,
            state.devices[device_id].checkpoint_file_id,
            True,
            dict(state.vector),
        )

    else:
        raise StateError("Недопустимый тип кадра для перехода состояния.")

    state.frame_count += 1
    return state


def reduce_frames(
    frames: Iterable[dict[str, Any]],
    *,
    file_id: str | None = None,
    required_device_count: int = 2,
    legacy_cleanup_manifest: dict[str, Any] | None = None,
) -> SyncState:
    state: SyncState | None = None
    for frame in frames:
        state = reduce_frame(
            state,
            frame,
            required_device_count=required_device_count,
            legacy_cleanup_manifest=legacy_cleanup_manifest,
        )
    if state is None:
        raise StateError("Журнал не содержит контрольной точки.")
    if not state.devices:
        raise StateError("В журнале отсутствует регистрация первого устройства.")
    missing = set(state.checkpoint_vector) - set(state.devices)
    if missing:
        raise StateError(
            "В журнале отсутствует регистрация устройств контрольной точки: "
            + ", ".join(sorted(missing))
        )
    if file_id is not None:
        mismatched = [
            device.device_id
            for device in state.devices.values()
            if device.checkpoint_file_id != file_id
        ]
        if mismatched:
            raise StateError("Регистрация устройства ссылается на другой облачный файл.")
        state.file_id = file_id
    return state


def read_state(
    path: Path,
    password: str,
    *,
    required_device_count: int = 2,
    legacy_cleanup_manifest: dict[str, Any] | None = None,
) -> tuple[SyncState, protocol.LogState]:
    holder: dict[str, SyncState] = {}

    def consume(frame: dict[str, Any]) -> None:
        holder["state"] = reduce_frame(
            holder.get("state"),
            frame,
            required_device_count=required_device_count,
            legacy_cleanup_manifest=legacy_cleanup_manifest,
        )

    log_state = protocol.read_log(path, password, on_frame=consume)
    current = holder["state"]
    if not current.devices:
        raise StateError("В журнале отсутствует регистрация первого устройства.")
    missing = set(current.checkpoint_vector) - set(current.devices)
    if missing:
        raise StateError(
            "В журнале отсутствует регистрация устройств контрольной точки: "
            + ", ".join(sorted(missing))
        )
    mismatched = [
        device.device_id
        for device in current.devices.values()
        if device.checkpoint_file_id != log_state.file_id
    ]
    if mismatched:
        raise StateError("Регистрация устройства ссылается на другой облачный файл.")
    current.file_id = log_state.file_id
    return current, log_state


def all_devices_acknowledged(state: SyncState) -> bool:
    if not state.devices:
        return False
    for device_id, device in state.devices.items():
        required_vector = device.retired_vector if device.retired else state.vector
        if required_vector is None or not dominates(
            state.ack_vectors.get(device_id, {}), required_vector
        ):
            return False
    return True


def can_compact(state: SyncState) -> bool:
    active = [
        device_id for device_id, device in state.devices.items() if not device.retired
    ]
    return (
        len(state.devices) >= state.required_device_count
        and bool(active)
        and all(
            dominates(state.ack_vectors.get(device_id, {}), state.vector)
            for device_id in active
        )
    )


def can_cleanup_legacy(state: SyncState) -> bool:
    return (
        state.legacy_cleanup_manifest is not None
        and len(state.devices) >= state.required_device_count
        and all_devices_acknowledged(state)
    )
