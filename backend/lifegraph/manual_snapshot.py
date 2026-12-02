"""Standalone encrypted snapshot transfer, with offline application of imports."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path

from . import cloud_sync as sync, db, repo

MAX_BYTES = 128 * 1024 * 1024
LOCK = threading.Lock()


def pending(cfg):
    return cfg.data_dir / "manual-import-pending"


def status(cfg):
    p = pending(cfg)
    return sync.read_json(p / "manifest.json") if p.is_dir() else {}


def export_snapshot(cfg, password):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise sync.SyncError("Пароль должен содержать от 12 до 1024 символов.")
    with tempfile.TemporaryDirectory(dir=cfg.data_dir) as work:
        folder = Path(work)
        local = folder / "local.db"
        sync.snapshot(cfg.db_path, local)
        logical, schema = sync.fingerprint(local)
        if local.stat().st_size > 90 * 1024 * 1024:
            raise sync.SyncError("База слишком велика для ручного обмена через браузер.")
        salt = os.urandom(16)
        m = sync.publish(folder, local, logical, schema, None, sync._key(password, salt), salt, "manual")
        return (folder / (m["id"] + sync.EXT)).read_bytes()


def stage(cfg, raw, password, detach=False):
    """Authenticate a single snapshot, even if its parent is not available."""
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise sync.SyncError("Введите пароль снимка (не менее 12 символов).")
    if len(raw) > MAX_BYTES:
        raise sync.SyncError("Размер файла превышает 128 МиБ.")
    with LOCK:
        if pending(cfg).exists():
            raise sync.SyncError("Уже есть подготовленный импорт. Сначала отмените его.")
        linked = sync.baseline_path(cfg).exists()
        if linked and not detach:
            raise sync.SyncError("Для ручной замены подтвердите отключение общей истории на этом ПК.")
        cfg.ensure()
        with tempfile.TemporaryDirectory(dir=cfg.data_dir) as work:
            folder = Path(work)
            source = folder / "source.lgrsync"
            source.write_bytes(raw)
            salt, token, offset = sync._header(source)
            cipher = sync._key(password, salt)
            try:
                meta = json.loads(cipher.decrypt(token))
            except Exception as exc:
                raise sync.SyncError("Неверный пароль или повреждённый снимок.") from exc
            if not isinstance(meta, dict) or not all(isinstance(meta.get(k), str) for k in ("id","hash","payload","created","device")) or type(meta.get("schema")) is not int:
                raise sync.SyncError("Некорректная метаинформация снимка.")
            prepared = folder / "prepared"
            prepared.mkdir()
            incoming = prepared / "lifegraph.db"
            sync.load_payload({"path": source, "offset": offset, "meta": meta}, cipher, incoming)
            local_hash, local_schema = sync.fingerprint(cfg.db_path)
            if meta["schema"] < local_schema:
                # Validate and migrate the isolated incoming copy, not the live database.
                from .config import Config
                db.migrate(Config(prepared))
            from .config import Config
            with db.reader(Config(prepared)) as conn:
                counts = repo.counts(conn)
            incoming_hash, _ = sync.fingerprint(incoming)
            manifest = {"created": meta["created"], "schema": meta["schema"],
                        "counts": counts, "localHash": local_hash, "incomingHash": incoming_hash,
                        "detach": linked}
            sync.atomic_json(prepared / "manifest.json", manifest)
            os.replace(prepared, pending(cfg))
            return manifest


def cancel(cfg):
    with LOCK:
        if pending(cfg).exists():
            shutil.rmtree(pending(cfg))


def apply_pending(cfg):
    """Caller holds the normal startup lock; never replace an open live DB."""
    if not pending(cfg).exists():
        return None
    m = status(cfg)
    incoming = pending(cfg) / "lifegraph.db"
    if sync.fingerprint(incoming)[0] != m.get("incomingHash"):
        raise sync.SyncError("Подготовленная база повреждена. Отмените импорт в настройках.")
    local_hash, _ = sync.fingerprint(cfg.db_path)
    if local_hash != m.get("localHash"):
        raise sync.SyncError("Локальная база изменилась после подготовки. Отмените импорт и подготовьте его заново.")
    linked = sync.baseline_path(cfg).exists()
    if linked != bool(m.get("detach")):
        raise sync.SyncError("Состояние облачной связи изменилось. Подготовьте импорт заново.")
    backup = sync.recover(cfg, cfg.db_path)
    # Retain cloud linkage metadata alongside the recovery DB; do not touch shared files.
    archived = {}
    if linked:
        for path in (sync.baseline_path(cfg), sync.folder_config(cfg)):
            if path.exists():
                dest = backup.with_name(backup.stem + "-" + path.name)
                sync.atomic_bytes(dest, path.read_bytes())
                archived[path] = dest
    try:
        sync.snapshot(incoming, cfg.db_path)
        if sync.fingerprint(cfg.db_path)[0] != m["incomingHash"]:
            raise sync.SyncError("Проверка восстановленной базы не пройдена.")
        for path in archived:
            path.unlink()
        # Rename rather than delete before commit; leftover files are only local recovery.
        completed = backup.with_name(backup.stem + "-completed-import")
        os.replace(pending(cfg), completed)
    except (OSError, sqlite3.Error, sync.SyncError) as exc:
        try:
            sync.snapshot(backup, cfg.db_path)
            if sync.fingerprint(cfg.db_path)[0] != local_hash:
                raise sync.SyncError("Не удалось проверить возврат базы.")
            for path, dest in archived.items():
                sync.atomic_bytes(path, dest.read_bytes())
        except (OSError, sqlite3.Error, sync.SyncError) as rollback:
            raise sync.SyncError(f"Ошибка восстановления. Резервная копия: {backup}") from rollback
        raise sync.SyncError(f"Импорт отменён. Прежняя база восстановлена: {backup}") from exc
    shutil.rmtree(completed, ignore_errors=True)
    return f"Ручной импорт выполнен. Резервная копия: {backup}"
