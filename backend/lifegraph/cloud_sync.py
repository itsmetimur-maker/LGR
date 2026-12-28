"""Encrypted SQLite snapshots and local safety utilities for direct API exchange."""
from __future__ import annotations

import base64
import contextlib
import datetime as dt
import hashlib
import json
import os
import sqlite3
import uuid
from pathlib import Path

from . import db
from .config import Config

MAGIC = b"LGRSYNC1"


class SyncError(RuntimeError):
    pass


@contextlib.contextmanager
def local_lock(cfg: Config):
    """Exclusive per-data-directory lock. All supported launchers use it."""
    cfg.ensure()
    with (cfg.data_dir / "lifegraph.lock").open("a+b") as f:
        f.seek(0, os.SEEK_END)
        if not f.tell():
            f.write(b"0")
            f.flush()
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as e:
                raise SyncError("База используется. Закройте сервер LifeGraph на этом ПК.") from e
        else:
            import fcntl
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e:
                raise SyncError("База используется. Закройте сервер LifeGraph на этом ПК.") from e
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (OSError, ValueError) as e:
        raise SyncError(f"Не удалось прочитать локальный файл {path.name}. Не изменяем данные.") from e


def atomic_bytes(path: Path, data: bytes, *, replace: bool = True):
    """Atomically install complete bytes; optionally refuse an existing destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if replace:
            os.replace(tmp, path)
        elif os.name == "nt":
            # Windows rename is atomic and refuses to replace an existing target.
            os.rename(tmp, path)
        else:
            # A hard link atomically creates the target only if it does not exist.
            os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def atomic_json(path: Path, data: dict):
    atomic_bytes(path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def has_retired_linkage(cfg: Config) -> bool:
    """Recognize previous local state without accessing any desktop-sync folder."""
    return (any((cfg.data_dir / name).exists() for name in (
        "snapshot-sync-state.json", "cloud-sync-state.json", "cloud-sync.json",
        "snapshot-sync-base", "sync-base",
    )) or any(cfg.data_dir.glob("sync-remote-*.json")))


def provider_snapshot_baseline_path(cfg: Config, provider_id: str) -> Path:
    """Provider-scoped checkpoint; never reuse another provider's ancestry."""
    import re

    if not isinstance(provider_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", provider_id):
        raise SyncError("Некорректный идентификатор облачного провайдера.")
    return cfg.data_dir / ("snapshot-sync-state-" + provider_id + ".json")


def snapshot(source: Path, dest: Path):
    if not source.is_file():
        raise SyncError("Исходная база не найдена.")
    src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        dst = sqlite3.connect(dest, timeout=10)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def fingerprint(path: Path) -> tuple[str, int]:
    """Logical fingerprint, independent of SQLite page headers and WAL checkpoint."""
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise SyncError("Проверка целостности SQLite не пройдена.")
        h = hashlib.sha256()
        h.update(f"schema={ver}\n".encode())
        for line in conn.iterdump():
            h.update(line.encode("utf-8"))
            h.update(b"\n")
        return h.hexdigest(), ver


def _key(password: str, salt: bytes):
    try:
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
        from cryptography.fernet import Fernet
    except ImportError as e:
        raise SyncError("Установите зависимости: .venv\\Scripts\\python.exe -m pip install -r requirements.txt") from e
    return Fernet(base64.urlsafe_b64encode(Scrypt(salt=salt, length=32, n=2**16, r=8, p=1).derive(password.encode("utf-8"))))


def _encode(cipher, salt: bytes, metadata: dict, payload: bytes) -> bytes:
    # Metadata and payload are authenticated independently; metadata contains payload hash.
    meta = cipher.encrypt(json.dumps(metadata, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return MAGIC + salt + len(meta).to_bytes(4, "big") + meta + cipher.encrypt(payload)


def _header(path: Path):
    with path.open("rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise SyncError(f"Неизвестный формат снимка: {path.name}")
        salt = f.read(16)
        n = int.from_bytes(f.read(4), "big")
        if len(salt) != 16 or not 1 <= n <= 65536:
            raise SyncError(f"Неполный заголовок: {path.name}")
        meta = f.read(n)
        if len(meta) != n:
            raise SyncError(f"Неполный заголовок: {path.name}")
        return salt, meta, f.tell()


def load_payload(version: dict, cipher, dest: Path):
    with version["path"].open("rb") as f:
        f.seek(version["offset"])
        encrypted = f.read()
    try:
        payload = cipher.decrypt(encrypted)
    except Exception as e:
        raise SyncError("Снимок не загружен полностью или повреждён.") from e
    m = version["meta"]
    if hashlib.sha256(payload).hexdigest() != m["payload"]:
        raise SyncError("Контрольная сумма снимка не совпадает.")
    dest.write_bytes(payload)
    logical, schema = fingerprint(dest)
    if logical != m["hash"] or schema != m["schema"]:
        raise SyncError("Содержимое снимка не соответствует заголовку.")
    max_schema = max(n for n, _ in db.available_migrations())
    if schema < 1 or schema > max_schema:
        raise SyncError("Несовместимая версия базы. Сначала обновите LGR.")


def recover(cfg: Config, local: Path) -> Path:
    dest = cfg.data_dir / "sync-recovery" / ("lifegraph_" + uuid.uuid4().hex + ".db")
    dest.parent.mkdir(parents=True, exist_ok=True)
    snapshot(local, dest)
    return dest


def status_path(cfg: Config) -> Path:
    return cfg.data_dir / "cloud-sync-status.json"


def record_status(cfg: Config, outcome: str, message: str):
    """Last local operation only; does not certify remote delivery."""
    try:
        atomic_json(status_path(cfg), {"outcome": outcome, "message": message,
                    "time": dt.datetime.now(dt.timezone.utc).isoformat()})
    except OSError:
        # Receipt failure must not turn a successfully committed exchange into a failed one.
        pass


def synchronize_with_provider(
    cfg, provider, password: str, device: str, *,
    initialize=False, adopt=False, publish_only=False,
    object_key="lifegraph-sync-v1/lifegraph.lgrsync",
) -> str:
    """Exchange an encrypted snapshot through a revision-aware storage provider.

    The caller must hold local_lock(cfg), just as run.py does for a normal
    cloud-enabled session. Provider credentials and lifecycle remain owned by
    the caller; this function never persists access tokens.
    """
    from .storage.base import StorageError
    from .single_sync import exchange_with_provider

    try:
        result = exchange_with_provider(
            cfg, provider, password, device,
            initialize=initialize, adopt=adopt, publish_only=publish_only,
            object_key=object_key,
        )
    except (SyncError, StorageError, OSError, ValueError, sqlite3.Error) as exc:
        message = (
            str(exc)
            if isinstance(exc, (SyncError, StorageError))
            else "Ошибка чтения, записи или проверки базы. Подробности в консоли."
        )
        record_status(cfg, "error", message)
        if isinstance(exc, StorageError):
            raise SyncError(str(exc)) from exc
        raise
    record_status(cfg, "ok", result)
    return result
