"""Encrypted SQLite snapshot exchange through a local cloud-client folder.

The active protocol atomically replaces one canonical snapshot file. It never
places a live SQLite database into the cloud folder and requires no provider API.
Only run while LifeGraph is stopped (run.py and this CLI share a local lock).
"""
from __future__ import annotations

import base64
import contextlib
import datetime as dt
import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
from pathlib import Path

from . import db
from .config import Config

MAGIC = b"LGRSYNC1"
EXT = ".lgrsync"
SNAPSHOT_DIR_NAME = "lifegraph-sync-v1"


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


def folder_config(cfg: Config) -> Path:
    return cfg.data_dir / "cloud-sync.json"


def baseline_path(cfg: Config) -> Path:
    """State used only by the retired incremental protocol."""
    return cfg.data_dir / "cloud-sync-state.json"


def snapshot_baseline_path(cfg: Config) -> Path:
    """State for the legacy local-folder snapshot protocol."""
    return cfg.data_dir / "snapshot-sync-state.json"


def provider_snapshot_baseline_path(cfg: Config, provider_id: str) -> Path:
    """Provider-scoped checkpoint; never reuse another provider's ancestry."""
    import re

    if not isinstance(provider_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", provider_id):
        raise SyncError("Некорректный идентификатор облачного провайдера.")
    return cfg.data_dir / ("snapshot-sync-state-" + provider_id + ".json")


def snapshot_folder(folder: Path) -> Path:
    """Dedicated Dropbox subfolder; legacy journals and segments stay untouched."""
    return folder / SNAPSHOT_DIR_NAME


def configure(cfg: Config, folder: Path):
    folder = folder.expanduser().resolve()
    local = cfg.data_dir.resolve()
    # Do not place shared snapshots inside live data directory, or vice versa.
    if folder == local or folder in local.parents or local in folder.parents:
        raise SyncError("Выберите отдельную облачную папку, не папку данных LGR.")
    if not folder.is_dir():
        raise SyncError("Папка не существует. Создайте её в клиенте облачного диска.")
    previous = read_json(folder_config(cfg)).get("folder")
    if previous and Path(previous).resolve() != folder and (
        baseline_path(cfg).exists() or snapshot_baseline_path(cfg).exists()
    ):
        raise SyncError("Папка уже связана с историей синхронизации. Перенос хранилища пока не поддержан.")
    atomic_json(folder_config(cfg), {"folder": str(folder)})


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


def scan(folder: Path, password: str, *, legacy_only=False, exclude_names=()):
    """Read authenticated history. A missing ancestor or fork blocks replacement."""
    if not folder.is_dir():
        raise SyncError("Облачная папка недоступна.")
    excluded = set(exclude_names)
    paths = sorted(p for p in folder.glob("*" + EXT)
                   if p.name not in excluded and (not legacy_only or p.name != "lifegraph.lgrsync"))
    versions = {}
    cipher = None
    salt = None
    for p in paths:
        s, token, offset = _header(p)
        if cipher is None:
            salt, cipher = s, _key(password, s)
        if s != salt:
            raise SyncError("В папке несколько независимых историй. Снимки не заменяются.")
        try:
            m = json.loads(cipher.decrypt(token))
        except Exception as e:
            raise SyncError("Неверный пароль или повреждённый заголовок снимка.") from e
        if not isinstance(m, dict) or not all(isinstance(m.get(k), str) for k in ("id", "hash", "payload", "created", "device")):
            raise SyncError("Некорректная метаинформация снимка.")
        if not isinstance(m.get("schema"), int) or (m.get("parent") is not None and not isinstance(m["parent"], str)):
            raise SyncError("Некорректная история версий.")
        # Cloud may generate a duplicate/conflict copy; keep one if authenticated metadata agrees.
        existing = versions.get(m["id"])
        if existing:
            if existing["meta"] != m:
                raise SyncError("Конфликт идентификаторов версий.")
            # Dropbox may retain a provider-generated duplicate. It is harmless
            # only when the encrypted bytes are exactly the same.
            previous_hash = hashlib.sha256(existing["path"].read_bytes()).digest()
            current_hash = hashlib.sha256(p.read_bytes()).digest()
            if previous_hash != current_hash:
                raise SyncError("Разные файлы используют один идентификатор снимка. Обе версии сохранены.")
            if existing["path"].name == m["id"] + EXT:
                continue
        versions[m["id"]] = {"meta": m, "path": p, "offset": offset}
    if not versions:
        salt = os.urandom(16)
        cipher = _key(password, salt)
        return versions, [], salt, cipher
    parents = {v["meta"]["parent"] for v in versions.values() if v["meta"]["parent"] is not None}
    if not parents <= versions.keys():
        raise SyncError("Облачная история загружена не полностью. Дождитесь окончания синхронизации диска.")
    roots = [i for i, v in versions.items() if v["meta"]["parent"] is None]
    if len(roots) != 1:
        raise SyncError("Обнаружены независимые исходные версии. Автоматическое объединение запрещено.")
    for i in versions:
        seen = set()
        j = i
        while j is not None:
            if j in seen:
                raise SyncError("Цикл в истории версий.")
            seen.add(j)
            j = versions[j]["meta"]["parent"]
    heads = sorted(set(versions) - parents)
    return versions, heads, salt, cipher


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


def publish(folder: Path, local: Path, logical: str, schema: int, parent: str | None, cipher, salt: bytes, device: str) -> dict:
    payload = local.read_bytes()
    m = {"id": uuid.uuid4().hex, "parent": parent, "hash": logical, "schema": schema,
         "payload": hashlib.sha256(payload).hexdigest(), "created": dt.datetime.now(dt.timezone.utc).isoformat(),
         "device": device}
    atomic_bytes(folder / (m["id"] + EXT), _encode(cipher, salt, m, payload))
    return m


def mark(cfg: Config, m: dict, local_hash: str | None = None):
    atomic_json(baseline_path(cfg), {"id": m["id"], "hash": local_hash or m["hash"], **({"single": True} if m.get("single") else {})})


def recover(cfg: Config, local: Path) -> Path:
    dest = cfg.data_dir / "sync-recovery" / ("lifegraph_" + uuid.uuid4().hex + ".db")
    dest.parent.mkdir(parents=True, exist_ok=True)
    snapshot(local, dest)
    return dest


def _exchange(cfg: Config, folder: Path, password: str, device: str, *, initialize=False, adopt=False, publish_only=False) -> str:
    """One safe handoff. Caller holds local_lock; no last-writer-wins."""
    if len(password) < 12:
        raise SyncError("Пароль должен содержать не менее 12 символов.")
    versions, heads, salt, cipher = scan(folder, password)
    if len(heads) > 1:
        raise SyncError("Конфликт: несколько ветвей облачной истории. Все снимки сохранены. Автоматической замены нет.")
    baseline = read_json(baseline_path(cfg))
    if publish_only and (initialize or adopt or not baseline or not cfg.db_path.is_file()):
        raise SyncError("Отправка доступна только для подключённой локальной базы.")
    if initialize and (heads or baseline):
        raise SyncError("Общая история уже существует. Используйте обычную синхронизацию.")
    if adopt and baseline:
        raise SyncError("Этот компьютер уже связан с общей историей. Принудительная замена запрещена.")
    if adopt and not heads:
        raise SyncError("Нет облачной базы, которую можно принять.")
    if baseline and (baseline.get("id") not in versions or baseline.get("hash") != versions[baseline["id"]]["meta"]["hash"]):
        raise SyncError("Локальная исходная версия отсутствует в облачной истории. Ничего не заменено.")
    with tempfile.TemporaryDirectory(prefix="lgr-sync-", dir=cfg.data_dir) as work:
        local = Path(work) / "local.db"
        incoming = Path(work) / "incoming.db"
        exists = cfg.db_path.is_file()
        logical, schema = (None, None)
        if exists:
            snapshot(cfg.db_path, local)
            logical, schema = fingerprint(local)
            if not 1 <= schema <= max(n for n, _ in db.available_migrations()):
                raise SyncError("Несовместимая локальная база. Сначала обновите LGR.")
        if not heads:
            if baseline:
                raise SyncError("История в облаке отсутствует.")
            if not initialize:
                raise SyncError("Нет общей истории. На компьютере с основной базой выполните «Создать общую историю».")
            if not exists:
                raise SyncError("Локальная база не найдена.")
            m = publish(folder, local, logical, schema, None, cipher, salt, device)
            mark(cfg, m)
            return "Создана зашифрованная общая история. Дождитесь загрузки файла облачным клиентом."
        head = heads[0]
        m = versions[head]["meta"]
        # Authenticate the entire selected cloud snapshot before taking any action.
        load_payload(versions[head], cipher, incoming)
        if logical == m["hash"]:
            mark(cfg, m)
            return "Данные совпадают. Синхронизация не требуется."
        if baseline and baseline["id"] == head and exists and not adopt:
            if logical == baseline["hash"]:
                return "Данные совпадают."
            new = publish(folder, local, logical, schema, head, cipher, salt, device)
            mark(cfg, new)
            return "Изменения сохранены в новый зашифрованный снимок. Дождитесь загрузки облачным клиентом."
        clean = baseline and logical == baseline["hash"]
        if not exists and baseline:
            raise SyncError("Локальная база исчезла. Сначала проверьте папку данных; автоматическое восстановление запрещено.")
        if not exists or clean or (adopt and not baseline):
            if publish_only:
                raise SyncError("В облаке более новая версия. Завершите работу и запустите LGR с синхронизацией для её получения. Локальная база не заменена.")
            if exists and schema > m["schema"]:
                raise SyncError("Облачная база старее по схеме. Автоматическое понижение версии запрещено.")
            backup = recover(cfg, local) if exists else None
            # SQLite backup copies into the destination transactionally, including all tables.
            try:
                snapshot(incoming, cfg.db_path)
                if fingerprint(cfg.db_path)[0] != m["hash"]:
                    raise SyncError("Проверка восстановленной базы не пройдена.")
            except (SyncError, OSError, sqlite3.Error) as exc:
                if backup is not None:
                    try:
                        snapshot(backup, cfg.db_path)
                        if fingerprint(cfg.db_path)[0] != logical:
                            raise SyncError("Проверка возврата прежней базы не пройдена.")
                    except (SyncError, OSError, sqlite3.Error) as rollback_exc:
                        raise SyncError(f"Ошибка восстановления. Прежняя база сохранена: {backup}") from rollback_exc
                    raise SyncError(f"Обмен отменён, прежняя база восстановлена. Копия: {backup}") from exc
                raise SyncError("Не удалось принять снимок. Облачная версия сохранена, требуется проверка локальной базы.") from exc
            mark(cfg, m)
            return "Облачная версия получена." + (f" Прежняя база сохранена: {backup.name}" if backup else "")
        if baseline:
            # Preserve the local branch as an immutable version, without replacing anything.
            publish(folder, local, logical, schema, baseline["id"], cipher, salt, device)
            raise SyncError("Оба компьютера изменили данные. Локальная база и обе зашифрованные ветви сохранены; требуется ручное согласование.")
        raise SyncError("На этом ПК уже есть самостоятельная база. Сначала сравните данные; для осознанной замены используйте «Принять облачную базу» (с резервной копией).")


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


def status(cfg: Config) -> dict:
    settings = read_json(folder_config(cfg))
    baseline = read_json(snapshot_baseline_path(cfg))
    receipt = read_json(status_path(cfg))
    folder = settings.get("folder")
    return {"configured": bool(folder), "folder": folder or "",
            "linked": bool(baseline.get("id")), "version": baseline.get("id", ""),
            "folderAvailable": bool(folder and Path(folder).is_dir()),
            "last": receipt, "deliveryConfirmed": False}


def synchronize(cfg: Config, folder: Path, password: str, device: str, *, initialize=False, adopt=False, publish_only=False) -> str:
    """Exchange one encrypted snapshot by atomic replacement.

    A dedicated subfolder isolates the active protocol from the retired
    incremental journal. Every publication replaces the same canonical file;
    only a short-lived temporary sibling is used while writing.
    """
    try:
        if not folder.is_dir():
            raise SyncError("Облачная папка недоступна. Проверьте подключение Dropbox.")
        target = snapshot_folder(folder)
        target.mkdir(parents=True, exist_ok=True)
        from .single_sync import exchange
        result = exchange(
            cfg, target, password, device,
            initialize=initialize, adopt=adopt, publish_only=publish_only,
        )
    except (SyncError, OSError, ValueError, sqlite3.Error) as exc:
        # Do not log password, key or payload. Only domain errors have safe public messages.
        message = str(exc) if isinstance(exc, SyncError) else "Ошибка чтения, записи или проверки базы. Подробности в консоли."
        record_status(cfg, "error", message)
        raise
    record_status(cfg, "ok", result)
    return result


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
