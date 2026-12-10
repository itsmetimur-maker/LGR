"""Encrypted checkpoint and immutable per-device segments for incremental sync.

The checkpoint is the shared epoch anchor. Each device publishes independent,
encrypted event/ack segment files named with that checkpoint ID; publishers never
rewrite a shared append-only journal. Legacy chained journals remain readable.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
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


def _collection_digest(path: Path) -> str | None:
    """Hash the checkpoint and every published segment for compaction CAS."""
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    for segment in sorted(path.parent.glob(path.name + ".seg-*")):
        if not segment.is_file():
            continue
        h.update(segment.name.encode("utf-8"))
        with segment.open("rb") as stream:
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


def _decode_frame(encoded: bytes, cipher, salt: bytes) -> dict:
    metadata, compressed = _unpack_frame(encoded, cipher, salt)
    try:
        payload = zlib.decompress(compressed)
    except zlib.error as exc:
        raise sync.SyncError("Повреждены сжатые данные кадра.") from exc
    return {
        "meta": metadata, "payload": payload, "raw": encoded,
        "hash": hashlib.sha256(encoded).hexdigest(),
    }


def _read_single_checkpoint(data: bytes, cipher, salt: bytes) -> dict:
    offset = len(MAGIC) + 16
    if len(data) - offset < FRAME_LENGTH_SIZE:
        raise sync.SyncError("В файле отсутствует контрольная копия.")
    size = int.from_bytes(data[offset:offset + FRAME_LENGTH_SIZE], "big")
    offset += FRAME_LENGTH_SIZE
    if not 1 <= size <= MAX_FRAME_BYTES:
        raise sync.SyncError("Некорректный размер контрольной копии.")
    if offset + size > len(data):
        raise sync.SyncError(
            "Общий файл загружен не полностью: контрольная копия обрезана."
        )
    frame = _decode_frame(data[offset:offset + size], cipher, salt)
    if frame["meta"].get("kind") != "checkpoint":
        raise sync.SyncError("Первый кадр не является контрольной копией.")
    return frame


def read_log(path: Path, password: str) -> dict:
    """Read a checkpoint and its immutable per-device event/ack segments.

    Legacy chained files remain readable and writable until their next checkpoint
    compaction. New checkpoints use independent segment files, so devices never
    rewrite a shared growing journal when publishing changes.
    """
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise sync.SyncError("Не удалось прочитать общий файл синхронизации.") from exc
    if len(data) < len(MAGIC) + 16 or data[:len(MAGIC)] != MAGIC:
        raise sync.SyncError("Общий файл ещё не переведён в формат инкрементального журнала.")
    salt = data[len(MAGIC):len(MAGIC) + 16]
    cipher = sync._key(password, salt)
    checkpoint = _read_single_checkpoint(data, cipher, salt)
    checkpoint_meta = checkpoint["meta"]
    frames = [checkpoint]

    if checkpoint_meta.get("storage") == "device-segments-v1":
        checkpoint_id = checkpoint_meta.get("id")
        # Filter by epoch in the filename before decrypting: a late Dropbox
        # delivery from an older checkpoint has a different salt and is obsolete.
        segment_prefix = path.name + ".seg-" + str(checkpoint_id) + "-"
        for segment_path in sorted(path.parent.glob(segment_prefix + "*.lgrseg")):
            try:
                segment_data = segment_path.read_bytes()
                if (len(segment_data) < len(MAGIC) + 16 + FRAME_LENGTH_SIZE
                        or segment_data[:len(MAGIC)] != MAGIC
                        or segment_data[len(MAGIC):len(MAGIC) + 16] != salt):
                    raise sync.SyncError("Некорректный заголовок сегмента журнала.")
                offset = len(MAGIC) + 16
                size = int.from_bytes(segment_data[offset:offset + FRAME_LENGTH_SIZE], "big")
                offset += FRAME_LENGTH_SIZE
                if not 1 <= size <= MAX_FRAME_BYTES or offset + size != len(segment_data):
                    raise sync.SyncError("Неполный или некорректный сегмент журнала.")
                frame = _decode_frame(segment_data[offset:offset + size], cipher, salt)
                meta = frame["meta"]
                if meta.get("checkpointId") != checkpoint_id:
                    continue
                if meta.get("kind") not in ("events", "ack"):
                    raise sync.SyncError("Неизвестный тип сегмента журнала.")
                frames.append(frame)
            except OSError as exc:
                raise sync.SyncError(f"Не удалось прочитать сегмент {segment_path.name}.") from exc
        frames[1:] = sorted(
            frames[1:],
            key=lambda item: (
                item["meta"].get("created", ""),
                0 if item["meta"].get("kind") == "events" else 1,
                item["meta"].get("id", ""),
            ),
        )
    else:
        # Backward compatibility for existing append-only chained files.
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
            frame = _decode_frame(data[offset:offset + size], cipher, salt)
            offset += size
            metadata = frame["meta"]
            if metadata.get("parent") != previous_id or metadata.get("previousHash") != previous_hash:
                raise sync.SyncError("В журнале обнаружен разрыв или ветвление истории.")
            kind = metadata.get("kind")
            if not frames and kind != "checkpoint":
                raise sync.SyncError("Журнал должен начинаться с базовой контрольной копии.")
            if frames and kind == "checkpoint":
                raise sync.SyncError("В журнале обнаружена неожиданная повторная базовая копия.")
            if kind not in ("checkpoint", "events", "ack"):
                raise sync.SyncError("Неизвестный тип кадра журнала.")
            frames.append(frame)
            previous_id, previous_hash = metadata["id"], frame["hash"]
    if not frames:
        raise sync.SyncError("В общем файле отсутствует базовая контрольная копия.")
    return {
        "path": path, "salt": salt, "cipher": cipher, "frames": frames,
        "stamp": hashlib.sha256(data).hexdigest(),
        "historyStamp": _collection_digest(path),
        "size": len(data) + sum(
            len(frame["raw"]) + len(MAGIC) + 16 + FRAME_LENGTH_SIZE
            for frame in frames[1:]
        ),
    }

def checkpoint_bytes(checkpoint: Path, password: str, device: str, actor: str,
                     legacy_head: str | None = None, vector: dict | None = None,
                     devices: list[str] | None = None,
                     ack_vectors: dict | None = None,
                     required_device_count: int = 1,
                     cleanup_files: list[dict] | None = None,
                     retired_devices: list[str] | None = None,
                     device_last_seen: dict | None = None) -> tuple[bytes, dict]:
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
        "storage": "device-segments-v1",
        "parent": None,
        "previousHash": None,
        "logicalHash": logical,
        "schema": schema,
        "created": dt.datetime.now(dt.timezone.utc).isoformat(),
        "device": device,
        "actor": actor,
        "devices": devices,
        "retiredDevices": sorted(set(retired_devices or [])),
        "deviceLastSeen": {
            str(k): str(v) for k, v in (device_last_seen or {}).items()
            if isinstance(k, str) and isinstance(v, str)
        },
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
               retired_devices: list[str] | None = None,
               device_last_seen: dict | None = None,
               replace: bool = False, expected: str | None = None) -> dict:
    """Create or safely replace the file with a filtered checkpoint."""
    actor = actor or device
    encoded, metadata = checkpoint_bytes(
        checkpoint, password, device, actor, legacy_head, vector, devices,
        ack_vectors, required_device_count, cleanup_files, retired_devices,
        device_last_seen
    )
    if expected is not None and _collection_digest(path) != expected:
        raise sync.SyncError("История синхронизации изменилась перед созданием контрольной копии.")
    sync.atomic_bytes(path, encoded, replace=replace)
    # The checkpoint is the epoch boundary. Old and late-arriving segment files
    # are harmless because readers accept only the checkpointId in this header.
    # Remove obsolete segments opportunistically; correctness does not depend on it.
    if replace:
        active_prefix = path.name + ".seg-" + metadata["id"] + "-"
        for stale in path.parent.glob(path.name + ".seg-*"):
            # Never remove a segment already published against the new epoch.
            if active_prefix in stale.name:
                continue
            try:
                stale.unlink()
            except OSError:
                pass
    return {"id": metadata["id"], "hash": metadata["logicalHash"],
            "schema": metadata["schema"], "size": len(encoded), "metadata": metadata}


def append_frame(path: Path, log: dict, kind: str, payload: bytes, metadata: dict) -> dict:
    """Publish an immutable per-device segment without rewriting the checkpoint."""
    if kind not in ("events", "ack"):
        raise ValueError("Only event and acknowledgement frames can be appended.")
    checkpoint_meta = log["frames"][0]["meta"]
    if checkpoint_meta.get("storage") != "device-segments-v1":
        # Compatibility path for journals created before immutable segments.
        if digest(path) != log["stamp"]:
            raise sync.SyncError("Общий файл изменился после чтения. Кадр не добавлен.")
        last = log["frames"][-1]
        meta = {
            **metadata, "id": uuid.uuid4().hex, "kind": kind,
            "parent": last["meta"]["id"], "previousHash": last["hash"],
            "created": dt.datetime.now(dt.timezone.utc).isoformat(),
            "compression": "zlib",
        }
        compressed = zlib.compress(payload, level=6)
        encoded = _pack_frame(log["cipher"], log["salt"], meta, compressed)
        tmp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with path.open("rb") as source, tmp.open("xb") as target:
                shutil.copyfileobj(source, target, 1024 * 1024)
                target.write(encoded)
                target.flush()
                os.fsync(target.fileno())
            if digest(path) != log["stamp"]:
                raise sync.SyncError("Общий файл изменился во время добавления. Повторите синхронизацию.")
            os.replace(tmp, path)
        except OSError as exc:
            raise sync.SyncError("Не удалось добавить пакет в журнал синхронизации.") from exc
        finally:
            tmp.unlink(missing_ok=True)
        return {"id": meta["id"], "hash": hashlib.sha256(encoded[FRAME_LENGTH_SIZE:]).hexdigest(),
                "size": path.stat().st_size, "metadata": meta}

    meta = {
        **metadata,
        "id": uuid.uuid4().hex,
        "kind": kind,
        "checkpointId": checkpoint_meta["id"],
        "parent": None,
        "previousHash": None,
        "created": dt.datetime.now(dt.timezone.utc).isoformat(),
        "compression": "zlib",
    }
    compressed = zlib.compress(payload, level=6)
    encoded = _pack_frame(log["cipher"], log["salt"], meta, compressed)
    actor = str(meta.get("actor") or "unknown")
    actor_key = hashlib.sha256(actor.encode("utf-8")).hexdigest()[:16]
    if kind == "events":
        first_seq, last_seq = int(meta["firstSeq"]), int(meta["lastSeq"])
        stem = f"{path.name}.seg-{checkpoint_meta['id']}-e-{actor_key}-{first_seq:020d}-{last_seq:020d}"
    else:
        stem = f"{path.name}.seg-{checkpoint_meta['id']}-a-{actor_key}"
    segment_path = path.with_name(stem + "-" + meta["id"] + ".lgrseg")
    segment = MAGIC + log["salt"] + encoded
    try:
        with segment_path.open("xb") as stream:
            stream.write(segment)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise sync.SyncError("Идентификатор сегмента уже существует; пакет не опубликован.")
    except OSError as exc:
        raise sync.SyncError(f"Не удалось опубликовать сегмент {segment_path.name}.") from exc
    return {
        "id": meta["id"],
        "hash": hashlib.sha256(encoded[FRAME_LENGTH_SIZE:]).hexdigest(),
        "size": path.stat().st_size + segment_path.stat().st_size,
        "metadata": meta,
        "segment": segment_path.name,
    }

def append_events(path: Path, log: dict, batch: dict) -> dict:
    events = batch.get("events") or []
    if not events:
        return {"appended": False, "size": log["size"]}
    payload = json.dumps(batch, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    first_seq, last_seq = int(events[0]["seq"]), int(events[-1]["seq"])
    # A retry after a successful file write but before the local receipt update
    # must resolve to the already-published immutable segment, not duplicate it.
    if log["frames"][0]["meta"].get("storage") == "device-segments-v1":
        for frame in log["frames"][1:]:
            meta = frame["meta"]
            if (meta.get("kind") == "events" and meta.get("actor") == batch["actor"]
                    and int(meta.get("firstSeq", -1)) == first_seq
                    and int(meta.get("lastSeq", -1)) == last_seq):
                try:
                    existing = json.loads(frame["payload"])
                except (UnicodeDecodeError, ValueError):
                    existing = None
                if existing != batch:
                    raise sync.SyncError("Диапазон событий уже опубликован с другим содержимым.")
                return {
                    "appended": True, "id": meta["id"], "hash": frame["hash"],
                    "size": log["size"], "metadata": meta, "already_present": True,
                }
    return {
        "appended": True,
        **append_frame(path, log, "events", payload, {
            "actor": batch["actor"],
            "firstSeq": first_seq,
            "lastSeq": last_seq,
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
    retired_raw = checkpoint.get("retiredDevices") or []
    if not isinstance(retired_raw, list) or any(not isinstance(x, str) or not x for x in retired_raw):
        raise sync.SyncError("Некорректный список отключённых устройств в checkpoint.")
    retired_devices = set(retired_raw)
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
    if (any(not isinstance(x, str) or not x for x in retired_devices)
            or not retired_devices.issubset(devices)):
        raise sync.SyncError("Некорректный реестр отключённых устройств.")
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
    registration_vectors = {}
    last_seen = {
        str(k): str(v) for k, v in (checkpoint.get("deviceLastSeen") or {}).items()
        if isinstance(k, str) and isinstance(v, str) and k in devices
    }
    checkpoint_created = checkpoint.get("created")
    if checkpoint_actor not in last_seen and isinstance(checkpoint_created, str):
        last_seen[checkpoint_actor] = checkpoint_created
    for frame in frames[1:]:
        meta = frame["meta"]
        seen_actor = meta.get("actor")
        if isinstance(seen_actor, str) and seen_actor:
            previous_seen = last_seen.get(seen_actor)
            created = meta.get("created")
            if isinstance(created, str) and (previous_seen is None or created > previous_seen):
                last_seen[seen_actor] = created
        if meta["kind"] == "events":
            batch = json.loads(frame["payload"])
            actor = batch.get("actor")
            events = batch.get("events")
            if actor not in devices or actor in retired_devices or not isinstance(events, list) or not events:
                raise sync.SyncError("Пакет изменений ссылается на неизвестное или отключённое устройство либо пуст.")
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
            if device not in devices or device in retired_devices:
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
            if isinstance(meta.get("created"), str):
                previous_seen = last_seen.get(device)
                if previous_seen is None or meta["created"] > previous_seen:
                    last_seen[device] = meta["created"]
            retire = ack.get("retire")
            if retire is not None:
                if (not isinstance(retire, str) or not retire or retire == device
                        or retire not in devices or retire in retired_devices):
                    raise sync.SyncError("Некорректная цель отключения устройства.")
                remaining_active = len(devices - retired_devices) - 1
                if remaining_active < 1:
                    raise sync.SyncError("Нельзя отключить последнее активное устройство.")
                # requiredDeviceCount is the minimum active quorum, not a
                # permanent device count. Explicit retirement may lower it,
                # but never below one.
                required_device_count = min(required_device_count, remaining_active)
                if any(normalized.get(actor, 0) < sequence
                       for actor, sequence in vector.items()):
                    raise sync.SyncError(
                        "Отключать устройства может только компьютер, подтвердивший всю текущую историю."
                    )
                retired_devices.add(retire)
            if registering:
                # The registering device was verified against the complete state
                # represented by this checkpoint + event stream. Its own earlier
                # local sequence is therefore a valid replay baseline even though
                # those already-reconciled events are not present in this journal.
                registration_vectors[device] = normalized.get(device, 0)
                vector[device] = max(vector.get(device, 0), normalized.get(device, 0))
    return {
        "devices": sorted(devices), "retiredDevices": sorted(retired_devices),
        "activeDevices": sorted(devices - retired_devices),
        "requiredDeviceCount": required_device_count,
        "vector": vector, "acks": acks, "batches": batches,
        "registrationVectors": registration_vectors,
        "lastSeen": last_seen,
    }


def append_ack(path: Path, log: dict, device: str, vector: dict, *,
               register: bool = False, retire: str | None = None) -> dict:
    payload_data = {"device": device, "vector": vector, "register": register}
    if retire is not None:
        payload_data["retire"] = retire
    payload = json.dumps(
        payload_data,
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
    if len(state.get("activeDevices", state["devices"])) < state.get("requiredDeviceCount", 1):
        return False
    for device in state.get("activeDevices", state["devices"]):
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
        retired_devices=state.get("retiredDevices", []),
        device_last_seen=state.get("lastSeen", {}),
        cleanup_files=log["frames"][0]["meta"].get("cleanupFiles"),
        replace=True, expected=log.get("historyStamp", log["stamp"]),
    )
