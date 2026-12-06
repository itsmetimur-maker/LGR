"""Authenticated append-only container for the next LifeGraph sync protocol.

This module deliberately knows nothing about SQLite, Dropbox, device registration,
or conflict resolution. It only owns the encrypted frame container.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import struct
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


MAGIC = b"LGRSYNC2"
FORMAT_VERSION = 2
CIPHER_NAME = "AES-256-GCM"
KDF_NAME = "scrypt"
KDF_N = 1 << 15
KDF_R = 8
KDF_P = 1
SALT_BYTES = 16
NONCE_BYTES = 12
TAG_BYTES = 16
MAX_HEADER_BYTES = 16 * 1024
MAX_FRAME_BYTES = 64 * 1024 * 1024
MAX_PAYLOAD_BYTES = 128 * 1024 * 1024
HEADER_LENGTH = struct.Struct(">I")
FRAME_LENGTH = struct.Struct(">I")
FRAME_PREFIX = struct.Struct(">Q32s12s")
ZERO_HASH = bytes(32)

FRAME_TYPES = frozenset({
    "CHECKPOINT",
    "EVENT_BATCH",
    "DEVICE_REGISTER",
    "ACK",
    "DEVICE_RETIRE",
    "COMPACTION",
})


class ProtocolError(ValueError):
    """The file is invalid, unsupported, or cannot be authenticated."""


class IncompleteTail(ProtocolError):
    """The final frame is truncated; earlier verified frames remain intact."""

    def __init__(self, message: str, *, last_good_offset: int):
        super().__init__(message)
        self.last_good_offset = last_good_offset


class ConcurrentModification(ProtocolError):
    """The file changed after the caller inspected it."""


@dataclass(frozen=True)
class LogState:
    file_id: str
    frame_count: int
    last_hash: str
    file_hash: str
    file_size: int
    frames: tuple[dict[str, Any], ...]


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ProtocolError("Кадр содержит неподдерживаемые данные.") from exc


def _password_bytes(password: str) -> bytes:
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise ProtocolError("Пароль должен содержать от 12 до 1024 символов.")
    return password.encode("utf-8")


def _derive_key(password: str, salt: bytes) -> bytes:
    if len(salt) != SALT_BYTES:
        raise ProtocolError("Некорректная соль ключа.")
    try:
        return Scrypt(
            salt=salt,
            length=32,
            n=KDF_N,
            r=KDF_R,
            p=KDF_P,
        ).derive(_password_bytes(password))
    except (TypeError, ValueError) as exc:
        raise ProtocolError("Не удалось получить ключ шифрования.") from exc


def _new_header(password: str) -> tuple[bytes, AESGCM, dict[str, Any]]:
    salt = os.urandom(SALT_BYTES)
    key = _derive_key(password, salt)
    header = {
        "version": FORMAT_VERSION,
        "file_id": uuid.uuid4().hex,
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "cipher": CIPHER_NAME,
        "kdf": {
            "name": KDF_NAME,
            "n": KDF_N,
            "r": KDF_R,
            "p": KDF_P,
            "salt": base64.b64encode(salt).decode("ascii"),
        },
    }
    raw = _canonical_json(header)
    if len(raw) > MAX_HEADER_BYTES:
        raise ProtocolError("Заголовок файла слишком велик.")
    return raw, AESGCM(key), header


def _read_header(stream, file_hasher) -> tuple[bytes, dict[str, Any], AESGCM, int]:
    magic = stream.read(len(MAGIC))
    if magic != MAGIC:
        raise ProtocolError("Неизвестный формат файла синхронизации.")
    file_hasher.update(magic)
    raw_len = stream.read(HEADER_LENGTH.size)
    if len(raw_len) != HEADER_LENGTH.size:
        raise IncompleteTail("Неполный заголовок файла.", last_good_offset=0)
    file_hasher.update(raw_len)
    header_len = HEADER_LENGTH.unpack(raw_len)[0]
    if not 1 <= header_len <= MAX_HEADER_BYTES:
        raise ProtocolError("Недопустимый размер заголовка.")
    raw = stream.read(header_len)
    if len(raw) != header_len:
        raise IncompleteTail("Заголовок файла загружен не полностью.", last_good_offset=0)
    file_hasher.update(raw)
    try:
        header = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Заголовок файла повреждён.") from exc
    if not isinstance(header, dict) or header.get("version") != FORMAT_VERSION:
        raise ProtocolError("Версия файла синхронизации не поддерживается.")
    if header.get("cipher") != CIPHER_NAME:
        raise ProtocolError("Алгоритм шифрования файла не поддерживается.")
    kdf = header.get("kdf")
    if not isinstance(kdf, dict) or (
        kdf.get("name"), kdf.get("n"), kdf.get("r"), kdf.get("p")
    ) != (KDF_NAME, KDF_N, KDF_R, KDF_P):
        raise ProtocolError("Параметры получения ключа не поддерживаются.")
    try:
        salt = base64.b64decode(kdf["salt"], validate=True)
    except (KeyError, ValueError, TypeError) as exc:
        raise ProtocolError("Соль ключа повреждена.") from exc
    if len(salt) != SALT_BYTES:
        raise ProtocolError("Некорректная длина соли ключа.")
    if not isinstance(header.get("file_id"), str) or not header["file_id"]:
        raise ProtocolError("В заголовке отсутствует идентификатор файла.")
    # Re-serialization must be byte-identical: the authenticated header has one
    # canonical representation and cannot be changed by whitespace/key ordering.
    if _canonical_json(header) != raw:
        raise ProtocolError("Заголовок файла неканонический.")
    key = _derive_key_from_salt_placeholder(salt)
    # The placeholder is replaced by read_log after it validates the password.
    return raw, header, key, len(MAGIC) + HEADER_LENGTH.size + header_len


def _derive_key_from_salt_placeholder(salt: bytes) -> AESGCM:
    """Internal sentinel; read_log replaces this with the password-derived cipher."""
    return AESGCM(bytes(32))


def _encode_frame(
    cipher: AESGCM,
    header_raw: bytes,
    ordinal: int,
    previous_hash: bytes,
    payload: dict[str, Any],
) -> tuple[bytes, bytes]:
    frame_type = payload.get("type") if isinstance(payload, dict) else None
    if frame_type not in FRAME_TYPES:
        raise ProtocolError("Неизвестный тип кадра.")
    raw = _canonical_json(payload)
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise ProtocolError("Содержимое кадра превышает допустимый размер.")
    compressed = zlib.compress(raw, level=6)
    nonce = os.urandom(NONCE_BYTES)
    ordinal_raw = struct.pack(">Q", ordinal)
    aad = MAGIC + header_raw + ordinal_raw + previous_hash
    encrypted = cipher.encrypt(nonce, compressed, aad)
    body = FRAME_PREFIX.pack(ordinal, previous_hash, nonce) + encrypted
    if len(body) > MAX_FRAME_BYTES:
        raise ProtocolError("Размер зашифрованного кадра превышает допустимый.")
    length_raw = FRAME_LENGTH.pack(len(body))
    frame = length_raw + body
    return frame, hashlib.sha256(frame).digest()


def _decode_payload(cipher: AESGCM, compressed: bytes, *, max_size: int) -> dict[str, Any]:
    decompressor = zlib.decompressobj()
    try:
        raw = decompressor.decompress(compressed, max_size + 1)
        if len(raw) > max_size or decompressor.unconsumed_tail:
            raise ProtocolError("Распакованный кадр превышает допустимый размер.")
        tail = decompressor.flush()
        if len(raw) + len(tail) > max_size:
            raise ProtocolError("Распакованный кадр превышает допустимый размер.")
        raw += tail
        if not decompressor.eof or decompressor.unused_data:
            raise ProtocolError("Сжатый кадр повреждён.")
        payload = json.loads(raw.decode("utf-8"))
    except ProtocolError:
        raise
    except (zlib.error, UnicodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Содержимое кадра повреждено.") from exc
    if not isinstance(payload, dict) or payload.get("type") not in FRAME_TYPES:
        raise ProtocolError("В кадре отсутствует корректный тип операции.")
    return payload


def create_log(path: Path, password: str, checkpoint: dict[str, Any]) -> LogState:
    """Create a new file. Existing files are never overwritten."""
    if not isinstance(checkpoint, dict) or checkpoint.get("type") != "CHECKPOINT":
        raise ProtocolError("Первым кадром должен быть CHECKPOINT.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header_raw, cipher, header = _new_header(password)
    frame, digest = _encode_frame(cipher, header_raw, 0, ZERO_HASH, checkpoint)
    prefix = MAGIC + HEADER_LENGTH.pack(len(header_raw)) + header_raw
    content = prefix + frame
    try:
        with path.open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise ProtocolError("Файл синхронизации уже существует; замена запрещена.") from None
    return read_log(path, password)


def read_log(path: Path, password: str) -> LogState:
    """Verify the complete file and decrypt every frame before returning state."""
    path = Path(path)
    if not path.is_file():
        raise ProtocolError("Файл синхронизации не найден.")
    _password_bytes(password)
    file_hasher = hashlib.sha256()
    frames: list[dict[str, Any]] = []
    previous_hash = ZERO_HASH
    expected_ordinal = 0
    last_good_offset = 0
    with path.open("rb") as stream:
        magic = stream.read(len(MAGIC))
        if magic != MAGIC:
            raise ProtocolError("Неизвестный формат файла синхронизации.")
        file_hasher.update(magic)
        raw_len = stream.read(HEADER_LENGTH.size)
        if len(raw_len) != HEADER_LENGTH.size:
            raise IncompleteTail("Неполный заголовок файла.", last_good_offset=0)
        file_hasher.update(raw_len)
        header_len = HEADER_LENGTH.unpack(raw_len)[0]
        if not 1 <= header_len <= MAX_HEADER_BYTES:
            raise ProtocolError("Недопустимый размер заголовка.")
        header_raw = stream.read(header_len)
        if len(header_raw) != header_len:
            raise IncompleteTail("Заголовок файла загружен не полностью.", last_good_offset=0)
        file_hasher.update(header_raw)
        try:
            header = json.loads(header_raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ProtocolError("Заголовок файла повреждён.") from exc
        if not isinstance(header, dict) or header.get("version") != FORMAT_VERSION:
            raise ProtocolError("Версия файла синхронизации не поддерживается.")
        if header.get("cipher") != CIPHER_NAME:
            raise ProtocolError("Алгоритм шифрования файла не поддерживается.")
        kdf = header.get("kdf")
        if not isinstance(kdf, dict) or (
            kdf.get("name"), kdf.get("n"), kdf.get("r"), kdf.get("p")
        ) != (KDF_NAME, KDF_N, KDF_R, KDF_P):
            raise ProtocolError("Параметры получения ключа не поддерживаются.")
        try:
            salt = base64.b64decode(kdf["salt"], validate=True)
        except (KeyError, ValueError, TypeError) as exc:
            raise ProtocolError("Соль ключа повреждена.") from exc
        if len(salt) != SALT_BYTES:
            raise ProtocolError("Некорректная длина соли ключа.")
        if not isinstance(header.get("file_id"), str) or not header["file_id"]:
            raise ProtocolError("В заголовке отсутствует идентификатор файла.")
        if _canonical_json(header) != header_raw:
            raise ProtocolError("Заголовок файла неканонический.")
        cipher = AESGCM(_derive_key(password, salt))
        last_good_offset = len(MAGIC) + HEADER_LENGTH.size + header_len

        while True:
            frame_start = stream.tell()
            raw_frame_len = stream.read(FRAME_LENGTH.size)
            if not raw_frame_len:
                break
            if len(raw_frame_len) != FRAME_LENGTH.size:
                raise IncompleteTail(
                    "Неполная длина последнего кадра.",
                    last_good_offset=last_good_offset,
                )
            frame_len = FRAME_LENGTH.unpack(raw_frame_len)[0]
            if frame_len < FRAME_PREFIX.size + TAG_BYTES or frame_len > MAX_FRAME_BYTES:
                raise ProtocolError("Недопустимая длина кадра.")
            body = stream.read(frame_len)
            if len(body) != frame_len:
                raise IncompleteTail(
                    "Последний кадр загружен не полностью.",
                    last_good_offset=last_good_offset,
                )
            file_hasher.update(raw_frame_len)
            file_hasher.update(body)
            ordinal, frame_previous_hash, nonce = FRAME_PREFIX.unpack(body[:FRAME_PREFIX.size])
            if ordinal != expected_ordinal:
                raise ProtocolError("Нарушена последовательность кадров.")
            if frame_previous_hash != previous_hash:
                raise ProtocolError("Нарушена цепочка контрольных сумм кадров.")
            aad = MAGIC + header_raw + struct.pack(">Q", ordinal) + frame_previous_hash
            try:
                compressed = cipher.decrypt(nonce, body[FRAME_PREFIX.size:], aad)
            except Exception as exc:
                raise ProtocolError("Неверный пароль или нарушена целостность кадра.") from exc
            payload = _decode_payload(cipher, compressed, max_size=MAX_PAYLOAD_BYTES)
            if expected_ordinal == 0 and payload.get("type") != "CHECKPOINT":
                raise ProtocolError("Первым кадром должен быть CHECKPOINT.")
            if expected_ordinal > 0 and payload.get("type") == "CHECKPOINT":
                raise ProtocolError("Контрольная точка может быть только первым кадром файла.")
            frame_bytes = raw_frame_len + body
            previous_hash = hashlib.sha256(frame_bytes).digest()
            frames.append(payload)
            expected_ordinal += 1
            last_good_offset = stream.tell()

        if not frames:
            raise ProtocolError("Файл не содержит контрольной точки.")
        file_size = stream.tell()

    return LogState(
        file_id=header["file_id"],
        frame_count=len(frames),
        last_hash=previous_hash.hex(),
        file_hash=file_hasher.hexdigest(),
        file_size=file_size,
        frames=tuple(frames),
    )


def append_frame(
    path: Path,
    password: str,
    payload: dict[str, Any],
    *,
    expected_file_hash: str,
) -> LogState:
    """Append one complete authenticated frame and verify it by reading it back.

    The caller must hold a per-computer process lock and must ensure that the
    cloud client has completed the previous transfer. There is no distributed
    lock in this module.
    """
    if not isinstance(payload, dict) or payload.get("type") not in FRAME_TYPES - {"CHECKPOINT"}:
        raise ProtocolError("Для добавления требуется кадр операции, а не CHECKPOINT.")
    state = read_log(path, password)
    if state.file_hash != expected_file_hash:
        raise ConcurrentModification("Файл синхронизации изменился после проверки.")
    # Re-hash immediately before opening in append mode. This catches changes
    # made after the full authenticated read and before the append.
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected_file_hash:
        raise ConcurrentModification("Файл изменился непосредственно перед записью.")
    header_len_offset = len(MAGIC)
    with Path(path).open("rb") as source:
        source.seek(header_len_offset)
        header_len = HEADER_LENGTH.unpack(source.read(HEADER_LENGTH.size))[0]
        header_raw = source.read(header_len)
    header = json.loads(header_raw.decode("utf-8"))
    salt = base64.b64decode(header["kdf"]["salt"], validate=True)
    cipher = AESGCM(_derive_key(password, salt))
    previous_hash = bytes.fromhex(state.last_hash)
    frame, _ = _encode_frame(cipher, header_raw, state.frame_count, previous_hash, payload)
    try:
        with Path(path).open("ab") as target:
            target.write(frame)
            target.flush()
            os.fsync(target.fileno())
    except OSError:
        # A partial tail is intentionally preserved for explicit recovery.
        raise
    updated = read_log(path, password)
    if updated.frame_count != state.frame_count + 1 or updated.frames[-1] != payload:
        raise ProtocolError("Кадр добавлен, но проверка чтения обратно не пройдена.")
    return updated
