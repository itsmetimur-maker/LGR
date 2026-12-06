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


def create_log(path: Path, checkpoint: Path, password: str, device: str,
               legacy_head: str | None = None) -> dict:
    """Create the initial file with one filtered SQLite checkpoint."""
    if len(password) < 12:
        raise sync.SyncError("Пароль должен содержать не менее 12 символов.")
    logical, schema = sync.fingerprint(checkpoint)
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
        "legacyHead": legacy_head,
        "compression": "zlib",
    }
    encoded = MAGIC + salt + _pack_frame(cipher, salt, metadata, raw)
    sync.atomic_bytes(path, encoded, replace=False)
    return {"id": metadata["id"], "hash": logical, "schema": schema, "size": len(encoded)}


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
    old = path.read_bytes()
    if hashlib.sha256(old).hexdigest() != log["stamp"]:
        raise sync.SyncError("Общий файл изменился во время добавления. Повторите синхронизацию.")
    sync.atomic_bytes(path, old + encoded, replace=True)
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
