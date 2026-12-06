"""Encrypted append-only log for incremental LifeGraph synchronization.

The file contains one filtered SQLite checkpoint followed by encrypted, compressed
row-change frames. Appending preserves all earlier bytes, allowing the cloud client
to transfer only the newly added logical frame when its block sync supports it.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import uuid
import zlib
from pathlib import Path

from . import cloud_sync as sync

MAGIC = b"LGRDLOG1"
FRAME_LENGTH_SIZE = 8
MAX_FRAME_BYTES = 512 * 1024 * 1024


def digest(path: Path) -> str | None:
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _pack_frame(cipher, salt: bytes, metadata: dict, payload: bytes) -> bytes:
    meta = dict(metadata)
    meta["payloadHash"] = hashlib.sha256(payload).hexdigest()
    encoded = sync._encode(cipher, salt, meta, payload)
    return len(encoded).to_bytes(FRAME_LENGTH_SIZE, "big") + encoded


def _unpack_frame(raw: bytes, cipher, salt: bytes) -> tuple[dict, bytes]:
    prefix = sync.MAGIC
    if len(raw) < len(prefix) + 16 + 4 or raw[:len(prefix)] != prefix:
        raise sync.SyncError("Повреждён заголовок кадра журнала синхронизации.")
    offset = len(prefix)
    if raw[offset:offset + 16] != salt:
        raise sync.SyncError("Кадр использует другую соль шифрования.")
    offset += 16
    meta_size = int.from_bytes(raw[offset:offset + 4], "big")
    offset += 4
    if not 1 <= meta_size <= 65536 or offset + meta_size >= len(raw):
        raise sync.SyncError("Неполная метаинформация кадра.")
    try:
        metadata = json.loads(cipher.decrypt(raw[offset:offset + meta_size]))
        payload = cipher.decrypt(raw[offset + meta_size:])
    except Exception as exc:
        raise sync.SyncError("Не удалось расшифровать кадр журнала. Проверьте пароль и целостность файла.") from exc
    if not isinstance(metadata, dict) or not isinstance(metadata.get("id"), str):
        raise sync.SyncError("Некорректная метаинформация кадра.")
    if hashlib.sha256(payload).hexdigest() != metadata.get("payloadHash"):
        raise sync.SyncError("Контрольная сумма кадра не совпадает.")
    return metadata, payload


def read_log(path: Path, password: str) -> dict:
    """Read and authenticate the complete append-only log."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise sync.SyncError("Не удалось прочитать общий файл синхронизации.") from exc
    if len(data) < len(MAGIC) + 16 or data[:len(MAGIC)] != MAGIC:
        raise sync.SyncError("Общий файл ещё не переведён в формат инкрементального журнала.")
    salt = data[len(MAGIC):len(MAGIC) + 16]
    cipher = sync._key(password, salt)
    offset = len(MAGIC) + 16
    frames = []
    previous_id = None
    previous_hash = None
    while offset < len(data):
        if len(data) - offset < FRAME_LENGTH_SIZE:
            raise sync.SyncError("Общий файл загружен не полностью: отсутствует длина последнего кадра.")
        size = int.from_bytes(data[offset:offset + FRAME_LENGTH_SIZE], "big")
        offset += FRAME_LENGTH_SIZE
        if not 1 <= size <= MAX_FRAME_BYTES or offset + size > len(data):
            raise sync.SyncError("Общий файл загружен не полностью или содержит некорректный кадр.")
        raw = data[offset:offset + size]
        offset += size
        metadata, compressed = _unpack_frame(raw, cipher, salt)
        try:
            payload = zlib.decompress(compressed)
        except zlib.error as exc:
            raise sync.SyncError("Повреждены сжатые данные кадра.") from exc
        if metadata.get("parent") != previous_id:
            raise sync.SyncError("В журнале обнаружен разрыв или ветвление истории.")
        if metadata.get("previousHash") != previous_hash:
            raise sync.SyncError("Контрольная связь между кадрами не совпадает.")
        kind = metadata.get("kind")
        if not frames and kind != "checkpoint":
            raise sync.SyncError("Журнал должен начинаться с базовой контрольной копии.")
        if frames and kind == "checkpoint":
            raise sync.SyncError("В журнале обнаружена неожиданная повторная базовая копия.")
        if kind not in ("checkpoint", "events", "ack"):
            raise sync.SyncError("Неизвестный тип кадра журнала.")
        frame_hash = hashlib.sha256(raw).hexdigest()
        frames.append({
            "meta": metadata,
            "payload": payload,
            "raw": raw,
            "hash": frame_hash,
        })
        previous_id = metadata["id"]
        previous_hash = frame_hash
    if not frames:
        raise sync.SyncError("В общем файле отсутствует базовая контрольная копия.")
    return {
        "path": path,
        "salt": salt,
        "cipher": cipher,
        "frames": frames,
        "stamp": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }


def checkpoint_bytes(checkpoint: Path, password: str, device: str, actor: str,
                     legacy_head: str | None = None, vector: dict | None = None,
                     devices: list[str] | None = None,
                     ack_vectors: dict | None = None,
                     required_device_count: int = 1,
                     cleanup_files: list[dict] | None = None) -> tuple[bytes, dict]:
    """Encode a filtered checkpoint and preserve device acknowledgement state."""
    if len(password) < 12:
        raise sync.SyncError("Пароль должен содержать не менее 12 символов.")
    logical, schema = sync.fingerprint(checkpoint)
    vector = {str(k): int(v) for k, v in (vector or {actor: 0}).items()}
    if type(required_device_count) is not int or required_device_count < 1:
        raise sync.SyncError("Некорректное число обязательных устройств.")
    devices = sorted(set(devices or [actor]))
    if actor not in devices:
        devices.append(actor)
        devices.sort()
    ack_vectors = ack_vectors or {actor: dict(vector)}
    salt = os.urandom(16)
    cipher = sync._key(password, salt)
    raw = zlib.compress(checkpoint.read_bytes(), level=6)
    metadata = {
        "id": uuid.uuid4().hex,
        "kind": "checkpoint",
        "parent": None,
        "previousHash": None,
        "logicalHash": logical,
        "schema": schema,
        "created": dt.datetime.now(dt.timezone.utc).isoformat(),
        "device": device,
        "actor": actor,
        "devices": devices,
        "requiredDeviceCount": required_device_count,
        "vector": vector,
        "ackVectors": ack_vectors,
        "legacyHead": legacy_head,
        "compression": "zlib",
    }
    if cleanup_files is not None:
        if not isinstance(cleanup_files, list) or any(
            not isinstance(item, dict) for item in cleanup_files
        ):
            raise sync.SyncError("Некорректный манифест очистки старых снимков.")
        metadata["cleanupFiles"] = cleanup_files
    encoded = MAGIC + salt + _pack_frame(cipher, salt, metadata, raw)
    return encoded, metadata


def create_log(path: Path, checkpoint: Path, password: str, device: str,
               legacy_head: str | None = None, *, actor: str | None = None,
               vector: dict | None = None, devices: list[str] | None = None,
               ack_vectors: dict | None = None, required_device_count: int = 1,
               cleanup_files: list[dict] | None = None,
               replace: bool = False, expected: str | None = None) -> dict:
    """Create or safely replace the file with a filtered checkpoint."""
    actor = actor or device
    encoded, metadata = checkpoint_bytes(
        checkpoint, password, device, actor, legacy_head, vector, devices,
        ack_vectors, required_device_count, cleanup_files
    )
    if expected is not None and digest(path) != expected:
        raise sync.SyncError("Общий файл изменился перед созданием контрольной копии.")
    sync.atomic_bytes(path, encoded, replace=replace)
    return {"id": metadata["id"], "hash": metadata["logicalHash"],
            "schema": metadata["schema"], "size": len(encoded), "metadata": metadata}


def append_frame(path: Path, log: dict, kind: str, payload: bytes, metadata: dict) -> dict:
    """Atomically append one encrypted frame, refusing a stale local file."""
    if kind not in ("events", "ack"):
        raise ValueError("Only event and acknowledgement frames can be appended.")
    if digest(path) != log["stamp"]:
        raise sync.SyncError("Общий файл изменился после чтения. Кадр не добавлен.")
    last = log["frames"][-1]
    meta = {
        **metadata,
        "id": uuid.uuid4().hex,
        "kind": kind,
        "parent": last["meta"]["id"],
        "previousHash": last["hash"],
        "created": dt.datetime.now(dt.timezone.utc).isoformat(),
        "compression": "zlib",
    }
    compressed = zlib.compress(payload, level=6)
    encoded = _pack_frame(log["cipher"], log["salt"], meta, compressed)

    # Copy the existing log in bounded chunks instead of holding both the full
    # file and the appended copy in memory. The digest accumulated during the
    # copy detects provider-side replacement that happened after the initial
    # read; the second check narrows the replacement race further.
    tmp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    copied_hash = hashlib.sha256()
    try:
        with path.open("rb") as source, tmp.open("xb") as target:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                copied_hash.update(chunk)
                target.write(chunk)
            if copied_hash.hexdigest() != log["stamp"]:
                raise sync.SyncError(
                    "Общий файл изменился во время копирования. Пакет не добавлен."
                )
            target.write(encoded)
            target.flush()
            os.fsync(target.fileno())
        if digest(path) != log["stamp"]:
            raise sync.SyncError(
                "Общий файл изменился во время добавления. Повторите синхронизацию."
            )
        os.replace(tmp, path)
    except OSError as exc:
        raise sync.SyncError(
            "Не удалось атомарно добавить пакет в lifegraph.lgrsync. "
            "Прежний файл сохранён."
        ) from exc
    finally:
        tmp.unlink(missing_ok=True)

    return {"id": meta["id"], "hash": hashlib.sha256(encoded[FRAME_LENGTH_SIZE:]).hexdigest(),
            "size": path.stat().st_size, "metadata": meta}


def append_events(path: Path, log: dict, batch: dict) -> dict:
    events = batch.get("events") or []
    if not events:
        return {"appended": False, "size": log["size"]}
    payload = json.dumps(batch, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "appended": True,
        **append_frame(path, log, "events", payload, {
            "actor": batch["actor"],
            "firstSeq": int(events[0]["seq"]),
            "lastSeq": int(events[-1]["seq"]),
            "eventCount": len(events),
        }),
    }


def checkpoint_to_db(log: dict, dest: Path) -> tuple[str, int]:
    """Materialize and verify the filtered checkpoint from the first frame."""
    frame = log["frames"][0]
    meta = frame["meta"]
    if meta.get("kind") != "checkpoint":
        raise sync.SyncError("Первый кадр не является контрольной копией.")
    dest.write_bytes(frame["payload"])
    logical, schema = sync.fingerprint(dest)
    if logical != meta.get("logicalHash") or schema != meta.get("schema"):
        dest.unlink(missing_ok=True)
        raise sync.SyncError("Базовая контрольная копия не прошла проверку целостности.")
    return logical, schema


def event_batches(log: dict) -> list[dict]:
    """Decode all retained row-change batches in the verified file."""
    batches = []
    for frame in log["frames"][1:]:
        if frame["meta"]["kind"] != "events":
            continue
        try:
            batch = json.loads(frame["payload"])
        except (UnicodeDecodeError, ValueError) as exc:
            raise sync.SyncError("Некорректный пакет изменений в облачном журнале.") from exc
        meta = frame["meta"]
        if (not isinstance(batch, dict) or batch.get("actor") != meta.get("actor")
                or not isinstance(batch.get("events"), list)
                or len(batch["events"]) != meta.get("eventCount")):
            raise sync.SyncError("Содержимое пакета изменений не соответствует заголовку.")
        if batch["events"]:
            if (int(batch["events"][0]["seq"]) != meta.get("firstSeq")
                    or int(batch["events"][-1]["seq"]) != meta.get("lastSeq")):
                raise sync.SyncError("Диапазон событий пакета не совпадает.")
        batches.append(batch)
    return batches


def log_state(log: dict) -> dict:
    """Validate device vectors and derive event/acknowledgement state."""
    frames = log["frames"]
    checkpoint = frames[0]["meta"]
    devices = set(checkpoint.get("devices") or [checkpoint.get("actor", checkpoint.get("device"))])
    required_device_count = checkpoint.get("requiredDeviceCount", 1)
    if type(required_device_count) is not int or required_device_count < 1:
        raise sync.SyncError("Некорректное число обязательных устройств в checkpoint.")
    vector = {str(k): int(v) for k, v in (checkpoint.get("vector") or {}).items()}
    acks = {
        str(device): {str(k): int(v) for k, v in values.items()}
        for device, values in (checkpoint.get("ackVectors") or {}).items()
    }
    if not devices or any(not isinstance(x, str) or not x for x in devices):
        raise sync.SyncError("В контрольной копии нет корректного списка устройств.")
    cleanup_files = checkpoint.get("cleanupFiles")
    if cleanup_files is not None and not isinstance(cleanup_files, list):
        raise sync.SyncError("Повреждён манифест очистки старых снимков.")
    checkpoint_actor = checkpoint.get("actor", checkpoint.get("device"))
    if checkpoint_actor not in devices:
        raise sync.SyncError("Устройство контрольной копии отсутствует в реестре.")
    if any(actor not in devices or sequence < 0 for actor, sequence in vector.items()):
        raise sync.SyncError("Вектор версий содержит неизвестное устройство или отрицательный номер.")
    if any(item not in devices for item in acks):
        raise sync.SyncError("Квитанция относится к неизвестному устройству.")
    for item, ack in acks.items():
        if any(actor not in devices or sequence < 0 or sequence > vector.get(actor, 0)
               for actor, sequence in ack.items()):
            raise sync.SyncError("Начальная квитанция содержит неподтверждённую версию.")
    if checkpoint_actor not in acks:
        acks[checkpoint_actor] = dict(vector)

    batches = []
    for frame in frames[1:]:
        meta = frame["meta"]
        if meta["kind"] == "events":
            batch = json.loads(frame["payload"])
            actor = batch.get("actor")
            events = batch.get("events")
            if actor not in devices or not isinstance(events, list) or not events:
                raise sync.SyncError("Пакет изменений ссылается на неизвестное устройство или пуст.")
            expected = vector.get(actor, 0) + 1
            for event in events:
                if int(event.get("seq", -1)) != expected:
                    raise sync.SyncError("В журнале пропущен номер события устройства.")
                expected += 1
            if (meta.get("actor") != actor or int(meta.get("firstSeq", -1)) != int(events[0]["seq"])
                    or int(meta.get("lastSeq", -1)) != int(events[-1]["seq"])):
                raise sync.SyncError("Заголовок пакета изменений не соответствует его содержимому.")
            vector[actor] = int(events[-1]["seq"])
            batches.append(batch)
        elif meta["kind"] == "ack":
            try:
                ack = json.loads(frame["payload"])
            except (UnicodeDecodeError, ValueError) as exc:
                raise sync.SyncError("Повреждён пакет подтверждения устройства.") from exc
            device = ack.get("device")
            ack_vector = ack.get("vector")
            registering = bool(ack.get("register"))
            if not isinstance(device, str) or not device or not isinstance(ack_vector, dict):
                raise sync.SyncError("Некорректный пакет подтверждения устройства.")
            if meta.get("actor") != device:
                raise sync.SyncError("Идентификатор устройства в заголовке подтверждения не совпадает.")
            if registering:
                if device in devices:
                    raise sync.SyncError("Устройство уже зарегистрировано в журнале.")
                devices.add(device)
            if device not in devices:
                raise sync.SyncError("Подтверждение получено от незарегистрированного устройства.")
            normalized = {str(k): int(v) for k, v in ack_vector.items()}
            previous = acks.get(device, {})
            if any(normalized.get(actor, 0) < seq for actor, seq in previous.items()):
                raise sync.SyncError("Вектор подтверждения устройства уменьшился.")
            for actor, sequence in normalized.items():
                if actor not in devices or sequence < 0:
                    raise sync.SyncError("Вектор подтверждения содержит неизвестное устройство или номер.")
                if sequence > vector.get(actor, 0) and not (registering and actor == device):
                    raise sync.SyncError("Устройство подтвердило данные, которых ещё нет в облачном журнале.")
            acks[device] = normalized
            if registering:
                # The registering device was verified against the complete state
                # represented by this checkpoint + event stream.
                vector[device] = max(vector.get(device, 0), normalized.get(device, 0))
    return {
        "devices": sorted(devices), "requiredDeviceCount": required_device_count,
        "vector": vector, "acks": acks, "batches": batches,
    }


def append_ack(path: Path, log: dict, device: str, vector: dict, *, register: bool = False) -> dict:
    payload = json.dumps(
        {"device": device, "vector": vector, "register": register},
        ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return append_frame(path, log, "ack", payload, {"actor": device, "register": register})


def needs_compaction(log: dict, state: dict, *, max_bytes: int = 16 * 1024 * 1024,
                     max_events: int = 1000, max_age_days: int = 30) -> bool:
    event_count = sum(len(batch["events"]) for batch in state["batches"])
    # The checkpoint may itself exceed the growth threshold. Compact only the
    # appended history, otherwise every sync would rewrite a large base forever.
    checkpoint_size = (
        len(MAGIC) + 16 + FRAME_LENGTH_SIZE
        + len(log["frames"][0]["raw"])
    )
    appended_bytes = max(0, int(log["size"]) - checkpoint_size)
    checkpoint_time = dt.datetime.fromisoformat(log["frames"][0]["meta"]["created"])
    old = (dt.datetime.now(dt.timezone.utc) - checkpoint_time).days >= max_age_days
    return appended_bytes >= max_bytes or event_count >= max_events or old


def all_devices_acknowledged(state: dict) -> bool:
    if len(state["devices"]) < state.get("requiredDeviceCount", 1):
        return False
    for device in state["devices"]:
        ack = state["acks"].get(device, {})
        for actor, sequence in state["vector"].items():
            if ack.get(actor, 0) < sequence:
                return False
    return True


def compact_log(path: Path, log: dict, state: dict, checkpoint: Path,
                password: str, device_name: str, actor: str) -> dict:
    """Replace the append-only history only after all registered devices caught up."""
    if not all_devices_acknowledged(state):
        raise sync.SyncError("Компактизация запрещена: не все зарегистрированные компьютеры подтвердили получение данных.")
    return create_log(
        path, checkpoint, password, device_name,
        log["frames"][0]["meta"].get("legacyHead"),
        actor=actor, vector=state["vector"], devices=state["devices"],
        ack_vectors={device: dict(state["vector"]) for device in state["devices"]},
        required_device_count=state.get("requiredDeviceCount", 1),
        cleanup_files=log["frames"][0]["meta"].get("cleanupFiles"),
        replace=True, expected=log["stamp"],
    )
