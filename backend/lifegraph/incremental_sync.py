"""Incremental, single-file LifeGraph cloud synchronization coordinator."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import tempfile
import shutil
from pathlib import Path

from . import cloud_sync as sync
from . import db, incremental_log as log_file, single_sync, sync_journal, sync_payload


def _identity(cfg) -> tuple[str, int, int]:
    with db.reader(cfg) as conn:
        actor = sync_journal.actor_id(conn)
        cursor = sync_journal.event_cursor(conn)
        last = conn.execute(
            "SELECT value FROM sync_local_meta WHERE key=?",
            (sync_journal.LAST_EXPORTED_KEY,),
        ).fetchone()
        return actor, cursor, int(last[0]) if last else 0


def _set_export_cursor(cfg, cursor: int) -> None:
    with db.session(cfg) as conn:
        sync_journal.set_exported_cursor(conn, cursor)


def _materialize(log: dict, destination: Path) -> tuple[str, int]:
    """Build the latest shared state by replaying the checkpoint and all event frames."""
    logical, schema = log_file.checkpoint_to_db(log, destination)
    try:
        with contextlib.closing(sqlite3.connect(destination)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA recursive_triggers=ON")
            conn.execute("BEGIN")
            state = log_file.log_state(log)
            for batch in state["batches"]:
                sync_journal.apply_batch(conn, batch["actor"], batch["events"])
            if conn.execute("PRAGMA foreign_key_check").fetchone():
                raise sync.SyncError("Журнал изменений нарушает связи SQLite.")
            conn.commit()
        return sync_payload.shared_fingerprint(destination)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        destination.unlink(missing_ok=True)
        if isinstance(exc, sync.SyncError):
            raise
        raise sync.SyncError(f"Не удалось собрать состояние из инкрементального журнала: {exc}") from exc


def _replay_local(cfg, batches: list[dict]) -> int:
    applied = 0
    try:
        with db.session(cfg) as conn:
            for batch in batches:
                applied += sync_journal.apply_batch(conn, batch["actor"], batch["events"])
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        raise sync.SyncError(
            f"Полученные изменения не применены. Возможен конфликт одной записи: {exc}"
        ) from exc
    return applied


def _seed_applied_and_cursor(cfg, batches: list[dict], cursor: int) -> None:
    try:
        with db.session(cfg) as conn:
            sync_journal.mark_batches_applied(conn, batches)
            sync_journal.set_exported_cursor(conn, cursor)
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        raise sync.SyncError(f"Не удалось зафиксировать полученную историю синхронизации: {exc}") from exc


def _legacy_base(cfg, folder: Path, password: str, baseline: dict | None,
                 versions: dict, cipher, work: Path) -> Path | None:
    if not baseline or not baseline.get("id"):
        return None
    ident = baseline["id"]
    cached = single_sync.base_file(cfg, ident)
    if cached.is_file():
        try:
            fingerprint, _ = sync.fingerprint(cached)
            if fingerprint == baseline.get("hash"):
                base = work / "legacy-base.db"
                sync_payload.shared_snapshot(cached, base)
                return base
            shared, _ = sync_payload.shared_fingerprint(cached)
            if shared == baseline.get("hash"):
                base = work / "legacy-base.db"
                sync_payload.shared_snapshot(cached, base)
                return base
        except (OSError, sqlite3.Error, sync.SyncError):
            pass
    version = versions.get(ident)
    if version is not None:
        raw = work / "legacy-base-raw.db"
        sync.load_payload(version, cipher, raw)
        full_hash = sync.fingerprint(raw)[0]
        shared_hash, _ = sync_payload.shared_fingerprint(raw)
        if baseline.get("hash") not in (full_hash, shared_hash):
            raise sync.SyncError("Локальная исходная версия не совпадает с историей Dropbox.")
        base = work / "legacy-base.db"
        sync_payload.shared_snapshot(raw, base)
        return base
    # The current pre-incremental fixed file is retained as .lgrlegacy for
    # recovery and may itself be the device's last common baseline.
    for retained in folder.glob(f"lifegraph-legacy-{ident}.lgrlegacy"):
        legacy, _, legacy_cipher, _ = single_sync.read_current(retained, password)
        if legacy["meta"].get("id") != ident:
            continue
        raw = work / "legacy-current-raw.db"
        sync.load_payload(legacy, legacy_cipher, raw)
        full_hash = sync.fingerprint(raw)[0]
        shared_hash, _ = sync_payload.shared_fingerprint(raw)
        if baseline.get("hash") not in (full_hash, shared_hash):
            raise sync.SyncError("Сохранённая исходная копия не совпадает с локальной точкой.")
        base = work / "legacy-base.db"
        sync_payload.shared_snapshot(raw, base)
        return base
    return None


def _register_legacy_client(cfg, folder: Path, password: str, actor: str,
                             batches: list[dict], remote_state: Path,
                             remote_hash: str, checkpoint_hash: str,
                             work: Path, local_hash: str, local_cursor: int) -> tuple[int, int]:
    """Safely reconcile a first-time device against the retained old snapshot chain."""
    if local_hash == remote_hash:
        _seed_applied_and_cursor(cfg, batches, local_cursor)
        return 0, local_cursor
    if local_hash == checkpoint_hash:
        # The device is at the original checkpoint and only needs the post-checkpoint
        # event frames. Pre-existing local no-op events are already reflected in it.
        _set_export_cursor(cfg, local_cursor)
        received = _replay_local(cfg, batches)
        if sync_payload.shared_fingerprint(cfg.db_path)[0] != remote_hash:
            raise sync.SyncError("Компьютер не пришёл к актуальному состоянию после применения журнала.")
        return received, local_cursor

    baseline = sync.read_json(sync.baseline_path(cfg))
    if not baseline.get("id"):
        raise sync.SyncError(
            "Этот компьютер не совпадает с базовой версией облака и не имеет сохранённой точки слияния. "
            "Сначала синхронизируйте его со старой общей историей."
        )

    legacy_versions, legacy_heads, legacy_salt, legacy_cipher = sync.scan(
        folder, password, legacy_only=True
    )
    legacy_head = None
    # The checkpoint's authenticated migration pointer must match the retained
    # immutable chain when that chain is available.
    try:
        existing_log = log_file.read_log(folder / single_sync.NAME, password)
    except Exception:
        existing_log = None
    if existing_log:
        legacy_head = existing_log["frames"][0]["meta"].get("legacyHead")
    if legacy_versions:
        if legacy_salt is None:
            raise sync.SyncError("Не удалось проверить сохранённую старую историю.")
        if legacy_head and legacy_heads != [legacy_head]:
            raise sync.SyncError("Старая история не завершена. Нельзя выполнить безопасное слияние.")
        if not legacy_head and len(legacy_heads) != 1:
            raise sync.SyncError("В старой истории обнаружено несколько ветвей.")
    elif legacy_head:
        raise sync.SyncError("Не найдена старая история, необходимая для подключения этого компьютера.")

    base = _legacy_base(cfg, folder, password, baseline, legacy_versions,
                        legacy_cipher, work)
    if base is None:
        raise sync.SyncError(
            "Не найдена сохранённая общая исходная версия. Обе базы оставлены без изменений."
        )

    local_shared = work / "local-shared.db"
    sync_payload.shared_snapshot(cfg.db_path, local_shared)
    merged = work / "merged.db"
    merged_hash, _ = single_sync.merge(base, local_shared, remote_state, merged)

    # Replace only shared data; the receiver's own AI library and device journal
    # remain local. The subsequent diff becomes the first event batch for this device.
    single_sync.receive(cfg, merged, merged_hash, local_shared, local_hash)
    with db.session(cfg) as conn:
        sync_journal.mark_batches_applied(conn, batches)
        sync_journal.set_exported_cursor(conn, local_cursor)
        sync_journal.record_diff(conn, remote_state, cfg.db_path)
    return 0, local_cursor


def _append_pending(cfg, path: Path, password: str, actor: str,
                    log: dict, state: dict) -> tuple[dict, int]:
    with db.reader(cfg) as conn:
        batch = sync_journal.pending_batch(conn)
    events = batch["events"]
    if not events:
        return log, 0
    expected = state["vector"].get(actor, 0) + 1
    if int(events[0]["seq"]) != expected:
        raise sync.SyncError(
            "Локальный журнал изменений не продолжает облачную последовательность. "
            "Отправка остановлена для сохранения обеих версий."
        )
    result = log_file.append_events(path, log, batch)
    _reject_conflict_copies(path.parent)
    try:
        with db.session(cfg) as conn:
            sync_journal.mark_published(conn, batch)
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        # The frame is already safely present. Re-reading on the next run will
        # allow the local applied marker to be repaired without re-sending it.
        raise sync.SyncError(f"Пакет записан, но локальная квитанция не обновлена: {exc}") from exc
    return log_file.read_log(path, password), len(events)


def _reject_conflict_copies(folder: Path) -> None:
    conflicts = sorted(
        p.name for p in folder.glob("*.lgrsync")
        if "конфликт" in p.name.casefold() or "conflict" in p.name.casefold()
    )
    if conflicts:
        raise sync.SyncError(
            "Обнаружена конфликтующая копия Dropbox: " + ", ".join(conflicts[:4]) +
            ". Автоматический обмен остановлен; обе версии сохранены."
        )


def exchange(cfg, folder: Path, password: str, device: str, *, initialize=False,
             adopt=False, publish_only=False) -> str:
    """Exchange row deltas through one authenticated append-only file."""
    if len(password) < 12:
        raise sync.SyncError("Пароль должен содержать не менее 12 символов.")
    if not folder.is_dir():
        raise sync.SyncError("Общая папка Dropbox недоступна.")
    _reject_conflict_copies(folder)
    if not cfg.db_path.is_file():
        raise sync.SyncError("Локальная база не найдена.")
    db.migrate(cfg)
    path = folder / single_sync.NAME
    with path.open("rb") if path.is_file() else contextlib.nullcontext(None) as current_file:
        magic = current_file.read(len(log_file.MAGIC)) if current_file else b""
    if not path.is_file() or magic != log_file.MAGIC:
        raise sync.SyncError("Инкрементальный журнал ещё не создан. На основном ПК выполните команду migrate.")
    log = log_file.read_log(path, password)
    state = log_file.log_state(log)
    actor, local_cursor, last_exported = _identity(cfg)

    with tempfile.TemporaryDirectory(prefix="lgr-incremental-", dir=cfg.data_dir) as tmp:
        work = Path(tmp)
        remote_state = work / "remote-state.db"
        checkpoint_hash, _ = log_file.checkpoint_to_db(log, work / "checkpoint.db")
        remote_hash, _ = _materialize(log, remote_state)
        local_hash, _ = sync_payload.shared_fingerprint(cfg.db_path)
        registered = actor in state["devices"]
        received = 0

        if not registered:
            received, covered_cursor = _register_legacy_client(
                cfg, folder, password, actor, state["batches"], remote_state,
                remote_hash, checkpoint_hash, work, local_hash, local_cursor,
            )
            register_cursor = covered_cursor
        else:
            if last_exported > state["vector"].get(actor, 0):
                raise sync.SyncError(
                    "Локальная отметка отправки опережает облачную историю. "
                    "Проверьте резервную копию устройства; автоматическая отправка остановлена."
                )
            if local_hash == remote_hash:
                _seed_applied_and_cursor(cfg, state["batches"], local_cursor)
            else:
                received = _replay_local(cfg, state["batches"])
                # Repair a local receipt if a previous run appended its own frame
                # but stopped before advancing last_exported_seq.
                covered = state["vector"].get(actor, 0)
                if covered > last_exported:
                    _set_export_cursor(cfg, covered)
            register_cursor = None

        # A first-time device registers only after its shared data has been
        # reconciled with the complete authenticated cloud state.
        if not registered:
            vector = dict(state["vector"])
            vector[actor] = max(vector.get(actor, 0), int(register_cursor or 0))
            log_file.append_ack(path, log, actor, vector, register=True)
            _reject_conflict_copies(folder)
            log = log_file.read_log(path, password)
            state = log_file.log_state(log)

        log, sent = _append_pending(cfg, path, password, actor, log, state)
        state = log_file.log_state(log)

        prior_ack = state["acks"].get(actor, {})
        if any(prior_ack.get(key, 0) < value for key, value in state["vector"].items()):
            log_file.append_ack(path, log, actor, dict(state["vector"]), register=False)
            _reject_conflict_copies(folder)
            log = log_file.read_log(path, password)
            state = log_file.log_state(log)

        # Once the cloud file is a single verified checkpoint and all
        # registered devices acknowledge its vector, this PC may also discard
        # old local receipts even when another device performed the compaction.
        if (len(log["frames"]) == 1
                and log_file.all_devices_acknowledged(state)
                and sync_payload.shared_fingerprint(cfg.db_path)[0] == remote_hash):
            with db.session(cfg) as conn:
                sync_journal.prune_compacted(conn, state["vector"])

        compacted = False
        if log_file.needs_compaction(log, state) and log_file.all_devices_acknowledged(state):
            compact_source = work / "compact-source.db"
            _materialize(log, compact_source)
            compact_shared = work / "compact-shared.db"
            sync_payload.shared_snapshot(compact_source, compact_shared)
            log_file.compact_log(path, log, state, compact_shared, password, device, actor)
            _reject_conflict_copies(path.parent)
            verified_compact = log_file.read_log(path, password)
            checked_hash, checked_schema = log_file.checkpoint_to_db(
                verified_compact, work / "verified-compact.db"
            )
            expected_hash, expected_schema = sync.fingerprint(compact_shared)
            if (log_file.digest(path) != verified_compact["stamp"]
                    or len(verified_compact["frames"]) != 1
                    or checked_hash != expected_hash
                    or checked_schema != expected_schema
                    or not log_file.all_devices_acknowledged(log_file.log_state(verified_compact))):
                raise sync.SyncError(
                    "Новый checkpoint не прошёл контроль. Локальный журнал сохранён."
                )
            # The replacement checkpoint now authenticates every sequence in
            # the vector and every device has acknowledged it. Local journals
            # can be pruned without removing any unacknowledged operation.
            with db.session(cfg) as conn:
                sync_journal.prune_compacted(conn, state["vector"])
            compacted = True

    if sent == 0 and received == 0:
        result = "Данные совпадают. Инкрементальный файл lifegraph.lgrsync проверен."
    else:
        result = f"Инкрементальная синхронизация завершена. Отправлено событий: {sent}; получено: {received}."
    if compacted:
        result += " История безопасно уплотнена после подтверждения всеми компьютерами."
    result += " Локальная библиотека ИИ не передавалась."
    return result


def migrate(cfg, folder: Path, password: str, device: str) -> str:
    """Convert the verified current single snapshot into a delta log checkpoint."""
    if len(password) < 12:
        raise sync.SyncError("Пароль должен содержать не менее 12 символов.")
    if not folder.is_dir():
        raise sync.SyncError("Общая папка Dropbox недоступна.")
    _reject_conflict_copies(folder)
    if not cfg.db_path.is_file():
        raise sync.SyncError("Локальная база не найдена.")
    db.migrate(cfg)
    path = folder / single_sync.NAME
    with path.open("rb") if path.is_file() else contextlib.nullcontext(None) as current_file:
        magic = current_file.read(len(log_file.MAGIC)) if current_file else b""
    if path.exists() and magic == log_file.MAGIC:
        raise sync.SyncError("Инкрементальный журнал уже создан. Используйте обычную синхронизацию.")

    # The original immutable root may still have the fixed name. Rename it to its
    # authenticated ID so the legacy chain scanner can validate its full ancestry.
    if path.exists():
        try:
            single_sync.read_current(path, password)
        except sync.SyncError:
            salt, token, _ = sync._header(path)
            cipher = sync._key(password, salt)
            try:
                meta = json.loads(cipher.decrypt(token))
            except Exception as exc:
                raise sync.SyncError("Не удалось проверить прежний корневой снимок.") from exc
            ident = meta.get("id")
            if not isinstance(ident, str) or len(ident) != 32:
                raise sync.SyncError("У старого корневого снимка нет корректного ID.")
            renamed = folder / (ident + sync.EXT)
            if renamed.exists():
                raise sync.SyncError("Корневой снимок с таким ID уже существует. Файлы не изменены.")
            os.replace(path, renamed)

    # Bring this device to the current filtered single-snapshot state first.
    single_sync.exchange(cfg, folder, password, device)
    current, salt, cipher, stamp = single_sync.read_current(path, password)
    raw = cfg.data_dir / "incremental-migration-remote.db"
    shared = cfg.data_dir / "incremental-migration-shared.db"
    try:
        sync.load_payload(current, cipher, raw)
        remote_hash, _ = sync_payload.shared_snapshot(raw, shared)
        local_hash, _ = sync_payload.shared_fingerprint(cfg.db_path)
        if local_hash != remote_hash:
            raise sync.SyncError(
                "Локальная и облачная рабочие данные пока различаются. "
                "Сначала выполните обычную синхронизацию на обоих компьютерах."
            )

        actor, cursor, _ = _identity(cfg)
        # Snapshot already includes everything up to the current local cursor.
        with db.session(cfg) as conn:
            sync_journal.set_exported_cursor(conn, cursor)

        backup_name = folder / (f"lifegraph-legacy-{current['meta']['id']}.lgrlegacy")
        if backup_name.exists():
            raise sync.SyncError("Резервная копия исходного постоянного файла уже существует.")
        shutil.copy2(path, backup_name)
        if log_file.digest(backup_name) != stamp:
            raise sync.SyncError("Резервная копия прежнего постоянного файла не прошла проверку.")
        log_file.create_log(
            path, shared, password, device,
            current["meta"].get("legacyHead"),
            actor=actor,
            vector={actor: cursor},
            devices=[actor],
            ack_vectors={actor: {actor: cursor}},
            required_device_count=2,
            replace=True,
            expected=stamp,
        )
        verified = log_file.read_log(path, password)
        _reject_conflict_copies(folder)
        with tempfile.TemporaryDirectory(prefix="lgr-migration-check-", dir=cfg.data_dir) as check_dir:
            checked_hash, checked_schema = log_file.checkpoint_to_db(
                verified, Path(check_dir) / "checkpoint.db"
            )
        if checked_hash != remote_hash or checked_schema != sync.fingerprint(shared)[1]:
            raise sync.SyncError(
                "Новый инкрементальный файл не прошёл проверку checkpoint. "
                "Исходная копия сохранена: " + backup_name.name
            )
        if log_file.digest(path) != verified["stamp"]:
            raise sync.SyncError(
                "Общий файл изменился во время проверки миграции. "
                "Исходная копия сохранена: " + backup_name.name
            )
        return (
            "Создан постоянный инкрементальный файл lifegraph.lgrsync. "
            "Старые снимки сохранены. Подключите второй компьютер обычной командой sync; "
            "удалять старые снимки пока нельзя."
        )
    finally:
        raw.unlink(missing_ok=True)
        shared.unlink(missing_ok=True)


def cleanup_legacy(cfg, folder: Path, password: str, device: str) -> str:
    """Explicitly remove old snapshot files only after all expected PCs acknowledge."""
    if len(password) < 12:
        raise sync.SyncError("Пароль должен содержать не менее 12 символов.")
    if not folder.is_dir():
        raise sync.SyncError("Общая папка Dropbox недоступна.")
    _reject_conflict_copies(folder)
    db.migrate(cfg)
    path = folder / single_sync.NAME
    with path.open("rb") if path.is_file() else contextlib.nullcontext(None) as current_file:
        magic = current_file.read(len(log_file.MAGIC)) if current_file else b""
    if magic != log_file.MAGIC:
        raise sync.SyncError("Ожидается инкрементальный файл lifegraph.lgrsync.")
    log = log_file.read_log(path, password)
    state = log_file.log_state(log)
    actor, _, _ = _identity(cfg)
    if len(state["devices"]) < state["requiredDeviceCount"]:
        raise sync.SyncError(
            "Очистка запрещена: не все обязательные компьютеры подключили инкрементальную синхронизацию."
        )
    if actor not in state["devices"]:
        raise sync.SyncError("Очистку может выполнить только зарегистрированный компьютер.")
    if not log_file.all_devices_acknowledged(state):
        raise sync.SyncError(
            "Очистка запрещена: один из компьютеров ещё не подтвердил получение последних изменений."
        )
    with tempfile.TemporaryDirectory(prefix="lgr-legacy-cleanup-", dir=cfg.data_dir) as tmp:
        work = Path(tmp)
        remote = work / "remote.db"
        remote_hash, _ = _materialize(log, remote)
        local_hash, _ = sync_payload.shared_fingerprint(cfg.db_path)
        if local_hash != remote_hash:
            raise sync.SyncError(
                "Этот компьютер не совпадает с актуальным общим состоянием. "
                "Сначала выполните обычную синхронизацию."
            )

        legacy_head = log["frames"][0]["meta"].get("legacyHead")
        legacy, heads, legacy_salt, legacy_cipher = sync.scan(
            folder, password, legacy_only=True
        )
        if legacy:
            if not legacy_head or heads != [legacy_head]:
                raise sync.SyncError(
                    "Старая история не связана с checkpoint или имеет другую ветвь. Файлы сохранены."
                )
            legacy_check = work / "legacy-check.db"
            for version in legacy.values():
                sync.load_payload(version, legacy_cipher, legacy_check)
                legacy_check.unlink(missing_ok=True)
        elif legacy_head:
            raise sync.SyncError("Не найдена старая история, указанная в checkpoint. Файлы не удалены.")

        legacy_single = sorted(folder.glob("lifegraph-legacy-*.lgrlegacy"))
        expected_legacy_salt = legacy_salt if legacy else None
        legacy_single_check = work / "legacy-single-check.db"
        for old_path in legacy_single:
            old, old_salt, old_cipher, _ = single_sync.read_current(old_path, password)
            if old_path.name != f"lifegraph-legacy-{old['meta']['id']}.lgrlegacy":
                raise sync.SyncError(f"Имя резервной копии «{old_path.name}» не соответствует её ID.")
            if old["meta"].get("hash") != log["frames"][0]["meta"].get("logicalHash"):
                raise sync.SyncError(
                    f"Резервная копия «{old_path.name}» не совпадает с текущим checkpoint."
                )
            if old["meta"].get("legacyHead") != legacy_head:
                raise sync.SyncError(
                    f"Резервная копия «{old_path.name}» указывает на другую старую историю."
                )
            if expected_legacy_salt is None:
                expected_legacy_salt = old_salt
            elif old_salt != expected_legacy_salt:
                raise sync.SyncError(f"Резервная копия «{old_path.name}» использует другую историю шифрования.")
            sync.load_payload(old, old_cipher, legacy_single_check)
            legacy_single_check.unlink(missing_ok=True)

        compacted = work / "checkpoint.db"
        sync_payload.shared_snapshot(remote, compacted)
        new_meta = log_file.create_log(
            path, compacted, password, device,
            legacy_head=None,
            actor=actor,
            vector=state["vector"],
            devices=state["devices"],
            ack_vectors={item: dict(state["vector"]) for item in state["devices"]},
            required_device_count=state["requiredDeviceCount"],
            replace=True,
            expected=log["stamp"],
        )
        verified = log_file.read_log(path, password)
        _reject_conflict_copies(folder)
        verified_state = log_file.log_state(verified)
        if log_file.digest(path) != verified["stamp"]:
            raise sync.SyncError("Общий файл изменился во время проверки нового checkpoint. Старые снимки не удалены.")
        with tempfile.TemporaryDirectory(prefix="lgr-cleanup-check-", dir=cfg.data_dir) as check_dir:
            checked_hash, _ = log_file.checkpoint_to_db(
                verified, Path(check_dir) / "checkpoint.db"
            )
        if (len(verified["frames"]) != 1
                or verified["frames"][0]["meta"].get("legacyHead") is not None
                or checked_hash != remote_hash
                or not log_file.all_devices_acknowledged(verified_state)):
            raise sync.SyncError(
                "Новый checkpoint не прошёл контроль. Старые снимки не удалены."
            )
        with db.session(cfg) as conn:
            sync_journal.prune_compacted(conn, state["vector"])

    # Recheck the permanent file immediately before removing any predecessor.
    _reject_conflict_copies(folder)
    if log_file.digest(path) != verified["stamp"]:
        raise sync.SyncError(
            "Постоянный файл изменился после проверки checkpoint. Старые снимки сохранены."
        )

    # Only the explicit CLI cleanup command reaches this point. The current
    # permanent incremental file is retained; all validated predecessor files
    # can now be removed because every required device acknowledged the checkpoint.
    obsolete = [
        p for p in folder.glob("*.lgrsync") if p != path
    ] + list(folder.glob("lifegraph-legacy-*.lgrlegacy"))
    removed_bytes = 0
    removed_count = 0
    failures = []
    for old_path in obsolete:
        try:
            removed_bytes += old_path.stat().st_size
            old_path.unlink()
            removed_count += 1
        except OSError:
            failures.append(old_path.name)
    detail = (
        f"Удалено старых файлов: {removed_count}; освобождаемый объём: {removed_bytes / (1024 * 1024):.2f} МБ."
    )
    if failures:
        detail += " Не удалось удалить: " + ", ".join(failures[:8]) + ". Повторите очистку после устранения блокировки."
    else:
        detail += " Оставлен только постоянный файл lifegraph.lgrsync."
    return detail
