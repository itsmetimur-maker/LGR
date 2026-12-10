"""Incremental, single-file LifeGraph cloud synchronization coordinator."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import tempfile
import shutil
from pathlib import Path

from . import cloud_sync as sync
from . import db, incremental_log as log_file, single_sync, sync_journal, sync_payload


def _assert_trackable(cfg) -> None:
    try:
        with db.reader(cfg) as conn:
            sync_journal.assert_trackable(conn)
    except RuntimeError as exc:
        raise sync.SyncError(str(exc)) from exc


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


def _save_incremental_receipt(cfg, log: dict, state: dict, logical_hash: str) -> None:
    """Keep local UI/status metadata linked to the active incremental history."""
    latest = log["frames"][-1]["meta"]
    sync.atomic_json(
        sync.baseline_path(cfg),
        {
            "id": latest["id"],
            "hash": logical_hash,
            "single": True,
            "incremental": True,
            "vector": state["vector"],
        },
    )


def _materialize(log: dict, destination: Path) -> tuple[str, int]:
    """Build the latest shared state by replaying the checkpoint and all event frames."""
    logical, schema = log_file.checkpoint_to_db(log, destination)
    try:
        with contextlib.closing(sqlite3.connect(destination)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA recursive_triggers=ON")
            sync_payload.upgrade_schema(conn)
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



def _expected_state_with_pending_batch(remote_state: Path, actor: str,
                                       remote_sequence: int, batch: dict,
                                       work: Path) -> tuple[str, int, Path]:
    """Build the expected shared state from cloud data plus local pending rows."""
    pending = [
        event for event in batch["events"]
        if int(event["seq"]) > int(remote_sequence)
    ]
    expected_sequence = int(remote_sequence) + 1
    for event in pending:
        if int(event["seq"]) != expected_sequence:
            raise sync.SyncError(
                "В локальном журнале обнаружен пропуск номера события. "
                "Автоматическое слияние остановлено; исходные данные сохранены."
            )
        expected_sequence += 1

    candidate = work / "remote-plus-local-pending.db"
    sync.snapshot(remote_state, candidate)
    try:
        with contextlib.closing(sqlite3.connect(candidate)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA recursive_triggers=ON")
            conn.execute("BEGIN")
            if pending:
                sync_journal.apply_batch(conn, actor, pending)
            if conn.execute("PRAGMA foreign_key_check").fetchone():
                raise sync.SyncError(
                    "Локальные неопубликованные изменения нарушают связи SQLite."
                )
            conn.commit()
        projected = work / "remote-plus-local-pending-shared.db"
        fingerprint, _ = sync_payload.shared_snapshot(candidate, projected)
        return fingerprint, len(pending), projected
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        candidate.unlink(missing_ok=True)
        if isinstance(exc, sync.SyncError):
            raise
        raise sync.SyncError(
            f"Не удалось проверить локальные изменения относительно облачного checkpoint: {exc}"
        ) from exc


def _expected_state_with_local_pending(cfg, remote_state: Path, actor: str,
                                       remote_sequence: int, work: Path) -> tuple[str, int, Path]:
    """Read the current pending batch and project the expected shared state."""
    with db.reader(cfg) as conn:
        batch = sync_journal.pending_batch(conn)
    return _expected_state_with_pending_batch(
        remote_state, actor, remote_sequence, batch, work
    )


def _apply_batches_and_verify(conn: sqlite3.Connection, batches: list[dict],
                              expected_shared_state: Path, cursor: int) -> int:
    """Apply remote batches, verify convergence, and advance receipts atomically."""
    applied = 0
    for batch in batches:
        applied += sync_journal.apply_batch(conn, batch["actor"], batch["events"])
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise sync.SyncError("Полученные изменения нарушают связи SQLite; транзакция отменена.")
    if not sync_payload.database_equal_connection(conn, expected_shared_state):
        raise sync.SyncError(
            "Локальная база не совпадает с ожидаемым общим состоянием. "
            "Возможен откат из устаревшей резервной копии или изменение общих данных вне журнала. "
            "Полученные изменения и отметки синхронизации отменены."
        )
    # apply_batch records newly applied rows. mark_batches_applied also repairs
    # receipts for events already represented by the local image.
    sync_journal.mark_batches_applied(conn, batches)
    sync_journal.set_exported_cursor(conn, cursor)
    return applied


def _replay_local_verified(cfg, batches: list[dict], expected_shared_state: Path,
                           cursor: int) -> int:
    """Apply and verify against a known shared state in one DB transaction."""
    try:
        with db.session(cfg) as conn:
            return _apply_batches_and_verify(conn, batches, expected_shared_state, cursor)
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        if isinstance(exc, sync.SyncError):
            raise
        raise sync.SyncError(
            f"Полученные изменения не применены. Возможен конфликт одной записи: {exc}"
        ) from exc


def _replay_local_with_pending_expected(cfg, batches: list[dict], remote_state: Path,
                                        actor: str, remote_sequence: int, cursor: int,
                                        work: Path) -> int:
    """Build the expected image and verify incoming batches under one write lock."""
    try:
        with db.session(cfg) as conn:
            local_pending = sync_journal.pending_batch(conn)
            _, _, expected_shared_state = _expected_state_with_pending_batch(
                remote_state, actor, remote_sequence, local_pending, work
            )
            return _apply_batches_and_verify(conn, batches, expected_shared_state, cursor)
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        if isinstance(exc, sync.SyncError):
            raise
        raise sync.SyncError(
            f"Полученные изменения не применены. Возможен конфликт одной записи: {exc}"
        ) from exc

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


def _retained_legacy_anchor_matches(folder: Path, password: str, baseline: dict,
                                    legacy_head: str, checkpoint_state: Path,
                                    checkpoint_hash: str, work: Path) -> bool:
    """Accept a retained migration archive when the old .lgrsync chain was cleaned up.

    The archive must authenticate the same legacy head and exact local baseline,
    and its shared payload must equal the incremental checkpoint. The local
    baseline database is still independently verified by _legacy_base().
    """
    baseline_entry = [baseline.get("id"), baseline.get("hash")]
    checkpoint_schema = sync.fingerprint(checkpoint_state)[1]

    for index, retained in enumerate(sorted(folder.glob("lifegraph-legacy-*.lgrlegacy"))):
        archived, _, cipher, _ = single_sync.read_current(retained, password)
        meta = archived["meta"]
        ancestors = meta.get("ancestors") or []
        if meta.get("legacyHead") != legacy_head:
            continue
        if baseline_entry not in ancestors:
            continue
        if not any(
            isinstance(item, list) and len(item) == 2 and item[0] == legacy_head
            for item in ancestors
        ):
            continue

        raw = work / f"retained-legacy-anchor-{index}.db"
        shared = work / f"retained-legacy-anchor-shared-{index}.db"
        sync.load_payload(archived, cipher, raw)
        shared_hash, shared_schema = sync_payload.shared_snapshot(raw, shared)
        if shared_hash != checkpoint_hash or shared_schema != checkpoint_schema:
            raise sync.SyncError(
                "Сохранённый архив старой истории не совпадает с контрольной копией "
                "инкрементального журнала. Обе базы оставлены без изменений."
            )
        return True
    return False


def _register_legacy_client(cfg, folder: Path, password: str, actor: str,
                             batches: list[dict], remote_state: Path, remote_shared_state: Path,
                             local_state: Path, checkpoint_state: Path,
                             remote_hash: str, checkpoint_hash: str,
                             work: Path, local_hash: str, local_cursor: int) -> tuple[int, int]:
    """Safely reconcile a first-time device against the retained old snapshot chain."""
    if local_hash == remote_hash or sync_payload.database_equal(local_state, remote_shared_state):
        _seed_applied_and_cursor(cfg, batches, local_cursor)
        return 0, local_cursor
    if local_hash == checkpoint_hash or sync_payload.database_equal(local_state, checkpoint_state):
        # The device is at the original checkpoint and only needs the post-checkpoint
        # event frames. Pre-existing local no-op events are already reflected in it.
        received = _replay_local_verified(
            cfg, batches, remote_shared_state, local_cursor
        )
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
    elif legacy_head and not _retained_legacy_anchor_matches(
        folder, password, baseline, legacy_head, checkpoint_state, checkpoint_hash, work
    ):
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


def _verify_appended_frame(log: dict, receipt: dict, kind: str) -> None:
    """Do not advance local receipts unless our exact frame is in the reread log."""
    frame_id = receipt.get("id")
    expected_hash = receipt.get("hash")
    matched = next(
        (frame for frame in log["frames"] if frame["meta"].get("id") == frame_id),
        None,
    )
    if matched is None or matched["meta"].get("kind") != kind or matched["hash"] != expected_hash:
        raise sync.SyncError(
            "Общий файл изменился сразу после записи. Отправка не подтверждена; "
            "локальные события сохранены и будут проверены при следующем обмене."
        )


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
    receipt = log_file.append_events(path, log, batch)
    _reject_conflict_copies(path.parent)
    updated_log = log_file.read_log(path, password)
    _verify_appended_frame(updated_log, receipt, "events")
    try:
        with db.session(cfg) as conn:
            sync_journal.mark_published(conn, batch)
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        # The frame is already safely present. Re-reading on the next run will
        # allow the local applied marker to be repaired without re-sending it.
        raise sync.SyncError(f"Пакет записан, но локальная квитанция не обновлена: {exc}") from exc
    return updated_log, len(events)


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



def _remote_cache_paths(cfg, folder: Path) -> tuple[Path, Path]:
    """Return disposable local cache paths scoped to this shared Dropbox folder."""
    identity = os.path.normcase(str(folder.resolve())).encode("utf-8")
    key = hashlib.sha256(identity).hexdigest()[:16]
    return (
        cfg.data_dir / f"sync-remote-{key}.db",
        cfg.data_dir / f"sync-remote-{key}.json",
    )


def _update_remote_state_cache(cfg, folder: Path, log: dict, state: dict,
                               work: Path, *, _retry_rebuild: bool = True) -> Path:
    """Maintain a local materialized view by replaying only events after its vector.

    The cache is disposable: a missing, corrupt, or older-epoch cache is rebuilt
    from the authenticated checkpoint. Normal exchanges apply only newly arrived
    event rows to this cache instead of replaying the complete cloud history.
    """
    cache_path, meta_path = _remote_cache_paths(cfg, folder)
    checkpoint_meta = log["frames"][0]["meta"]
    checkpoint_id = checkpoint_meta["id"]
    checkpoint_vector = {
        str(actor): int(sequence)
        for actor, sequence in (checkpoint_meta.get("vector") or {}).items()
    }
    target_vector = {
        str(actor): int(sequence)
        for actor, sequence in state["vector"].items()
    }

    # A registration ACK seeds the joining device's already-reconciled event
    # history. Those earlier events are intentionally absent from this log,
    # so the cache must start that actor at the ACK's own sequence before
    # replaying its first post-registration event.
    registration_starts: dict[str, int] = {}
    for frame in log["frames"][1:]:
        if frame["meta"].get("kind") != "ack":
            continue
        acknowledgement = json.loads(frame["payload"])
        if not acknowledgement.get("register"):
            continue
        registered_actor = str(acknowledgement["device"])
        acknowledged_vector = acknowledgement.get("vector") or {}
        registration_starts[registered_actor] = int(
            acknowledged_vector.get(registered_actor, 0)
        )

    try:
        cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        cached_vector = {
            str(actor): int(sequence)
            for actor, sequence in (cached_meta.get("vector") or {}).items()
        }
    except (OSError, ValueError, TypeError, AttributeError):
        cached_meta, cached_vector = {}, {}

    reusable = (
        cache_path.is_file()
        and cached_meta.get("checkpointId") == checkpoint_id
        and all(cached_vector.get(actor, 0) >= sequence
                for actor, sequence in checkpoint_vector.items())
        and all(sequence <= target_vector.get(actor, 0)
                for actor, sequence in cached_vector.items())
    )
    if reusable:
        try:
            with contextlib.closing(sqlite3.connect(cache_path)) as check:
                reusable = (
                    check.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                    and {
                        row[0] for row in check.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    }.issuperset({"sync_local_meta", "sync_events", "sync_applied"})
                )
        except sqlite3.Error:
            reusable = False

    try:
        # Build from the authenticated checkpoint when the local cache is
        # missing or belongs to another epoch. Its schema may predate newer
        # row events, so upgrade it before applying any event frames. Existing
        # reusable caches are upgraded too, before they receive further events.
        if not reusable:
            log_file.checkpoint_to_db(log, cache_path)
        with contextlib.closing(sqlite3.connect(cache_path)) as cache:
            cache.execute("PRAGMA foreign_keys=ON")
            # A reused cache may already have row triggers. Suppress them while
            # migrations transform shared rows, then keep the cache suppressed:
            # this materialized view must never create device-authored events.
            if cache.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_local_meta'"
            ).fetchone():
                cache.execute(
                    "INSERT INTO sync_local_meta(key,value) VALUES (?, '1') "
                    "ON CONFLICT(key) DO UPDATE SET value='1'",
                    (sync_journal.SUPPRESS_KEY,),
                )
            sync_payload.upgrade_schema(cache)
            with cache:
                sync_journal.ensure_tracking(cache)
                cache.execute(
                    "UPDATE sync_local_meta SET value='1' WHERE key=?",
                    (sync_journal.SUPPRESS_KEY,),
                )
                if not reusable:
                    cache.execute("DELETE FROM sync_events")
                    cache.execute("DELETE FROM sync_applied")
                    cache.execute(
                        "UPDATE sync_local_meta SET value='0' WHERE key=?",
                        (sync_journal.LAST_EXPORTED_KEY,),
                    )
        if not reusable:
            cached_vector = dict(checkpoint_vector)
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        cache_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        if isinstance(exc, sync.SyncError):
            raise
        raise sync.SyncError(
            f"Не удалось подготовить локальный кэш облачного состояния: {exc}"
        ) from exc

    # Seed only each registering device's own cursor. Copying its entire ACK
    # vector here could skip remote events authored by other devices.
    for registered_actor, sequence in registration_starts.items():
        cached_vector[registered_actor] = max(
            cached_vector.get(registered_actor, 0), sequence
        )

    try:
        # A registration acknowledgement proves that the new device has
        # already reconciled its own earlier local sequence with the complete
        # shared state. Those pre-registration events are intentionally absent
        # from the cloud event stream, so use that sequence as the replay base.
        # Events published after registration are still checked consecutively.
        for actor, sequence in (state.get("registrationVectors") or {}).items():
            sequence = int(sequence)
            if sequence > target_vector.get(actor, 0):
                raise sync.SyncError(
                    "Регистрационная последовательность устройства превышает "
                    "текущую облачную последовательность."
                )
            if cached_vector.get(actor, 0) < sequence:
                cached_vector[actor] = sequence

        with contextlib.closing(sqlite3.connect(cache_path)) as cache:
            cache.execute("PRAGMA foreign_keys=ON")
            cache.execute("PRAGMA recursive_triggers=ON")
            with cache:
                for batch in state["batches"]:
                    batch_actor = str(batch["actor"])
                    current = int(cached_vector.get(batch_actor, 0))
                    pending = [
                        event for event in batch["events"]
                        if int(event["seq"]) > current
                    ]
                    if not pending:
                        continue
                    if int(pending[0]["seq"]) != current + 1:
                        raise sync.SyncError(
                            "Локальный кэш облачной истории пропустил последовательность "
                            f"устройства {batch_actor}: ожидалось событие {current + 1}, "
                            f"первое доступное событие — {pending[0]['seq']}."
                        )
                    sync_journal.apply_batch(cache, batch_actor, pending)
                    cached_vector[batch_actor] = int(pending[-1]["seq"])
                if cache.execute("PRAGMA foreign_key_check").fetchone():
                    raise sync.SyncError(
                        "Инкрементальное обновление локального кэша нарушило связи SQLite."
                    )
        # Registration acknowledgements can advance a device's vector without
        # adding row events: that device was already reconciled to this state.
        for actor, sequence in target_vector.items():
            if cached_vector.get(actor, 0) > sequence:
                raise sync.SyncError(
                    "Локальный кэш опережает текущую облачную последовательность."
                )
            cached_vector[actor] = sequence
        sync.atomic_json(
            meta_path,
            {
                "checkpointId": checkpoint_id,
                "vector": cached_vector,
                "schema": int(checkpoint_meta.get("schema", 0)),
            },
        )
    except (sqlite3.Error, ValueError, RuntimeError) as exc:
        # The cache is disposable. Never retain a partially replayed materialized
        # view: invalidate both files before deciding whether this exchange can
        # recover automatically.
        cache_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        if (isinstance(exc, sync.SyncError)
                and "Локальный кэш облачной истории пропустил последовательность" in str(exc)
                and _retry_rebuild):
            # Retry this exchange once from the authenticated checkpoint. This
            # repairs stale/inconsistent cache metadata without asking the user
            # to start a second sync manually. A second gap is a real journal
            # inconsistency and is reported instead of being silently skipped.
            return _update_remote_state_cache(
                cfg, folder, log, state, work, _retry_rebuild=False
            )
        if isinstance(exc, sync.SyncError):
            if (not _retry_rebuild
                    and "Локальный кэш облачной истории пропустил последовательность" in str(exc)):
                raise sync.SyncError(
                    f"{exc} После полной пересборки кэша пропуск сохранился; "
                    "облачный журнал требует отдельной проверки. Данные не изменены."
                ) from exc
            raise
        raise sync.SyncError(
            f"Не удалось применить новые события к локальному кэшу облака: {exc}"
        ) from exc
    return cache_path



def device_status(folder: Path, password: str) -> list[dict]:
    """Return registered devices, activity timestamps, and acknowledgement lag."""
    log = log_file.read_log(folder / single_sync.NAME, password)
    state = log_file.log_state(log)
    result = []
    retired = set(state.get("retiredDevices", []))
    for actor in state["devices"]:
        ack = state["acks"].get(actor, {})
        lag = {
            key: max(0, int(sequence) - int(ack.get(key, 0)))
            for key, sequence in state["vector"].items()
            if int(ack.get(key, 0)) < int(sequence)
        }
        result.append({
            "id": actor,
            "status": "retired" if actor in retired else "active",
            "lastSeen": state.get("lastSeen", {}).get(actor),
            "pending": lag,
            "upToDate": not lag,
            "requiredDeviceCount": state["requiredDeviceCount"],
        })
    return result


def retire_device(cfg, folder: Path, password: str, device_name: str,
                  target_actor: str) -> str:
    """Retire a stale device only after this device has synchronized current state."""
    if not isinstance(target_actor, str) or not target_actor.strip():
        raise sync.SyncError("Не указан идентификатор отключаемого устройства.")
    target_actor = target_actor.strip()
    if not folder.is_dir():
        raise sync.SyncError("Общая папка Dropbox недоступна.")

    # Synchronize first: the administrator must actually possess the complete
    # current shared state before issuing a retirement acknowledgement.
    exchange(cfg, folder, password, device_name)
    path = folder / single_sync.NAME
    log = log_file.read_log(path, password)
    state = log_file.log_state(log)
    actor, _, _ = _identity(cfg)
    active = set(state.get("activeDevices", state["devices"]))
    if actor not in active:
        raise sync.SyncError("Отключённое устройство не может управлять реестром.")
    if target_actor == actor:
        raise sync.SyncError("Нельзя отключить устройство, с которого выполняется операция.")
    if target_actor not in active:
        raise sync.SyncError("Устройство не найдено среди активных или уже отключено.")
    own_ack = state["acks"].get(actor, {})
    if any(own_ack.get(key, 0) < value for key, value in state["vector"].items()):
        raise sync.SyncError(
            "Текущий компьютер ещё не подтвердил всю облачную историю. Отключение запрещено."
        )

    receipt = log_file.append_ack(
        path, log, actor, dict(state["vector"]), register=False, retire=target_actor
    )
    _reject_conflict_copies(folder)
    updated = log_file.read_log(path, password)
    _verify_appended_frame(updated, receipt, "ack")
    updated_state = log_file.log_state(updated)
    if target_actor not in updated_state.get("retiredDevices", []):
        raise sync.SyncError("Отключение устройства не подтверждено журналом.")
    return (
        f"Устройство {target_actor} отключено. Оно больше не блокирует подтверждение "
        "изменений и компактизацию. Его история сохранена в журнале."
    )


def exchange(cfg, folder: Path, password: str, device: str, *, initialize=False,
             adopt=False, publish_only=False) -> str:
    """Exchange row deltas using a cached remote view and immutable cloud segments."""
    if len(password) < 12:
        raise sync.SyncError("Пароль должен содержать не менее 12 символов.")
    if initialize or adopt:
        raise sync.SyncError(
            "Для уже созданного инкрементального файла команды init/adopt запрещены. "
            "Используйте обычную команду sync."
        )
    if not folder.is_dir():
        raise sync.SyncError("Общая папка Dropbox недоступна.")
    _reject_conflict_copies(folder)
    if not cfg.db_path.is_file():
        raise sync.SyncError("Локальная база не найдена.")
    db.migrate(cfg)
    _assert_trackable(cfg)
    path = folder / single_sync.NAME
    with path.open("rb") if path.is_file() else contextlib.nullcontext(None) as current_file:
        magic = current_file.read(len(log_file.MAGIC)) if current_file else b""
    if not path.is_file() or magic != log_file.MAGIC:
        raise sync.SyncError("Инкрементальный журнал ещё не создан. На основном ПК выполните команду migrate.")
    log = log_file.read_log(path, password)
    state = log_file.log_state(log)
    actor, local_cursor, last_exported = _identity(cfg)
    if actor in state.get("retiredDevices", []):
        raise sync.SyncError(
            "Это устройство отключено в общем реестре. Его публикация изменений запрещена; "
            "для повторного подключения требуется новая регистрация устройства."
        )

    with tempfile.TemporaryDirectory(prefix="lgr-incremental-", dir=cfg.data_dir) as tmp:
        work = Path(tmp)
        registered = actor in state["devices"]
        checkpoint_state = work / "checkpoint.db"
        checkpoint_hash = None
        if not registered:
            checkpoint_hash, _ = log_file.checkpoint_to_db(log, checkpoint_state)

        # The first exchange (or a new checkpoint epoch) builds the cache once.
        # Subsequent exchanges replay only batches newer than the cached vector.
        remote_cache = _update_remote_state_cache(cfg, folder, log, state, work)
        remote_state = work / "remote-state.db"
        remote_hash, _ = sync_payload.shared_snapshot(remote_cache, remote_state)
        # Keep the working remote image as a pure shared projection. The cache
        # itself also carries this device's private journal and AI-library rows.
        remote_shared_state = remote_state
        local_state = work / "local-shared-state.db"
        local_hash, _ = sync_payload.shared_snapshot(cfg.db_path, local_state)
        received = 0

        if not registered:
            if publish_only:
                raise sync.SyncError(
                    "Компьютер ещё не подключён к инкрементальной истории. "
                    "Первое подключение выполняется при закрытом LGR."
                )
            received, covered_cursor = _register_legacy_client(
                cfg, folder, password, actor, state["batches"], remote_state, remote_shared_state,
                local_state, checkpoint_state, remote_hash, checkpoint_hash, work, local_hash, local_cursor,
            )
            register_cursor = covered_cursor
        else:
            checkpoint_vector = log["frames"][0]["meta"].get("vector") or {}
            checkpoint_cursor = int(checkpoint_vector.get(actor, 0))
            if local_cursor < checkpoint_cursor:
                raise sync.SyncError(
                    "Обнаружен откат локальной базы: её последовательность устройства "
                    "отстаёт от облачного checkpoint, содержащего уже уплотнённые события. "
                    "Устаревшая резервная копия не может быть автоматически синхронизирована."
                )
            if last_exported > state["vector"].get(actor, 0):
                raise sync.SyncError(
                    "Локальная отметка отправки опережает облачную историю. "
                    "Проверьте резервную копию устройства; автоматическая отправка остановлена."
                )
            covered = state["vector"].get(actor, 0)
            if local_hash == remote_hash or sync_payload.database_equal(local_state, remote_shared_state):
                # The shared rows may match even when this device has new local
                # journal entries whose net effect is zero. Advance only through
                # events already represented by the cloud state.
                _seed_applied_and_cursor(cfg, state["batches"], covered)
            elif publish_only:
                # A live server may publish its own pending events, but must
                # never apply remote rows to the open database. Prove that its
                # complete local state is explained by the remote state plus its
                # own pending event journal before appending anything.
                acknowledged = state["acks"].get(actor, {})
                unseen_remote = [
                    remote_actor for remote_actor, sequence in state["vector"].items()
                    if remote_actor != actor and acknowledged.get(remote_actor, 0) < sequence
                ]
                if unseen_remote:
                    raise sync.SyncError(
                        "В облаке есть изменения с другого компьютера. "
                        "Получение отложено до следующего запуска LGR; текущая база не изменена."
                    )
                expected_hash, pending_count, expected_state = _expected_state_with_local_pending(
                    cfg, remote_state, actor, covered, work
                )
                if (
                    (expected_hash != local_hash
                     and not sync_payload.database_equal(local_state, expected_state))
                    or pending_count == 0
                ):
                    raise sync.SyncError(
                        "Состояние открытой базы не соответствует облаку и локальному журналу. "
                        "Фоновая отправка остановлена; выполните обычную синхронизацию при закрытом LGR."
                    )
                if covered > last_exported:
                    _seed_applied_and_cursor(cfg, state["batches"], covered)
            else:
                received = _replay_local_with_pending_expected(
                    cfg, state["batches"], remote_state, actor, covered, covered, work
                )
            register_cursor = None

        # A first-time device registers only after its shared data has been
        # reconciled with the complete authenticated cloud state.
        if not registered:
            vector = dict(state["vector"])
            vector[actor] = max(vector.get(actor, 0), int(register_cursor or 0))
            ack_receipt = log_file.append_ack(path, log, actor, vector, register=True)
            _reject_conflict_copies(folder)
            log = log_file.read_log(path, password)
            _verify_appended_frame(log, ack_receipt, "ack")
            state = log_file.log_state(log)

        log, sent = _append_pending(cfg, path, password, actor, log, state)
        state = log_file.log_state(log)

        prior_ack = state["acks"].get(actor, {})
        if any(prior_ack.get(key, 0) < value for key, value in state["vector"].items()):
            ack_receipt = log_file.append_ack(path, log, actor, dict(state["vector"]), register=False)
            _reject_conflict_copies(folder)
            log = log_file.read_log(path, password)
            _verify_appended_frame(log, ack_receipt, "ack")
            state = log_file.log_state(log)

        # Incorporate any just-published local events and refresh acknowledgements
        # in the cached remote view before verification or compaction.
        remote_cache = _update_remote_state_cache(cfg, folder, log, state, work)
        remote_hash, _ = sync_payload.shared_snapshot(remote_cache, remote_state)

        # Once the cloud file is a single verified checkpoint and all
        # registered devices acknowledge its vector, this PC may also discard
        # old local receipts even when another device performed the compaction.
        if (len(log["frames"]) == 1
                and log_file.all_devices_acknowledged(state)
                and sync_payload.shared_fingerprint(cfg.db_path)[0] == remote_hash):
            with db.session(cfg) as conn:
                sync_journal.prune_compacted(conn, state["vector"])

        compacted = False
        # One-time protocol upgrade: once every registered device has acknowledged
        # the current vector, replace the legacy shared append-only chain with an
        # immutable checkpoint epoch. Subsequent event/ack writes become independent
        # per-device segment files and no longer rewrite lifegraph.lgrsync.
        legacy_shared_chain = (
            log["frames"][0]["meta"].get("storage") != "device-segments-v1"
        )
        if (legacy_shared_chain or log_file.needs_compaction(log, state)) and log_file.all_devices_acknowledged(state):
            compact_shared = work / "compact-shared.db"
            sync_payload.shared_snapshot(remote_state, compact_shared)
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
            state = log_file.log_state(verified_compact)
            log = verified_compact
            with db.session(cfg) as conn:
                sync_journal.prune_compacted(conn, state["vector"])
            # Compaction starts a new checkpoint epoch. Rebase the disposable
            # cache once on that checkpoint; later exchanges are incremental again.
            remote_cache = _update_remote_state_cache(cfg, folder, log, state, work)
            remote_hash, _ = sync_payload.shared_snapshot(remote_cache, remote_state)
            compacted = True

        # Do not advertise a new linked version unless the reread log and this
        # device's shared database represent exactly the same state.
        final_remote_state = remote_state
        final_hash, final_schema = sync.fingerprint(final_remote_state)
        local_projection = work / "final-local-shared.db"
        local_final_hash, local_schema = sync_payload.shared_snapshot(
            cfg.db_path, local_projection
        )
        if local_final_hash != final_hash or local_schema != final_schema:
            # Compare like with like: the full local DB intentionally contains
            # private AI tables and the device journal. Comparing it directly
            # with the cloud checkpoint reports expected local-only rows and
            # hides the actual shared-state discrepancy.
            remote_projection = work / "final-remote-shared.db"
            sync_payload.shared_snapshot(final_remote_state, remote_projection)
            differences = single_sync.database_difference_summary(
                remote_projection, local_projection
            )
            with contextlib.closing(sqlite3.connect(remote_projection)) as remote_db, \
                 contextlib.closing(sqlite3.connect(local_projection)) as local_db:
                remote_sequence = remote_db.execute(
                    "SELECT name, seq FROM sqlite_sequence ORDER BY name"
                ).fetchall()
                local_sequence = local_db.execute(
                    "SELECT name, seq FROM sqlite_sequence ORDER BY name"
                ).fetchall()
                remote_schema_objects = remote_db.execute(
                    "SELECT type, name, tbl_name, sql FROM sqlite_master "
                    "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
                ).fetchall()
                local_schema_objects = local_db.execute(
                    "SELECT type, name, tbl_name, sql FROM sqlite_master "
                    "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
                ).fetchall()
            if remote_sequence != local_sequence:
                remote_counters = dict(remote_sequence)
                local_counters = dict(local_sequence)
                counter_details = [
                    f"{name}: облако={remote_counters.get(name, 0)}, "
                    f"локально={local_counters.get(name, 0)}"
                    for name in sorted(set(remote_counters) | set(local_counters))
                    if remote_counters.get(name) != local_counters.get(name)
                ]
                differences.append("sqlite_sequence (" + "; ".join(counter_details) + ")")
            if remote_schema_objects != local_schema_objects:
                differences.append("различаются определения таблиц, индексов или триггеров")
            if local_schema != final_schema:
                differences.append(
                    f"версия схемы: облако={final_schema}, локально={local_schema}"
                )
            if not sync_payload.database_equal(remote_projection, local_projection):
                detail = "; ".join(differences) if differences else (
                    f"отпечатки общей проекции: облако={final_hash}, локально={local_final_hash}"
                )
                raise sync.SyncError(
                    "После обмена локальная база не совпала с итоговым облачным состоянием. "
                    "Локальная версия сохранена; статус связи не обновлён. "
                    "Диагностика общей проекции: " + detail
                )
        if log_file.digest(path) != log["stamp"]:
            raise sync.SyncError(
                "Общий файл изменился после обмена. Статус связи не обновлён; повторите синхронизацию."
            )
        _save_incremental_receipt(cfg, log, state, final_hash)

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
    _assert_trackable(cfg)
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
            # Validate the complete legacy chain and decrypt the fixed-name
            # root payload before changing its filename in the cloud folder.
            versions, heads, scan_salt, scan_cipher = sync.scan(folder, password)
            root_version = versions.get(ident)
            if root_version is None or len(heads) != 1:
                raise sync.SyncError(
                    "Старая облачная история не прошла проверку целостности или имеет несколько ветвей."
                )
            with tempfile.TemporaryDirectory(prefix="lgr-migration-root-check-", dir=cfg.data_dir) as tmp:
                verified_root = Path(tmp) / "legacy-root.db"
                sync.load_payload(root_version, scan_cipher, verified_root)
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
        local_shared = cfg.data_dir / "incremental-migration-local-shared.db"
        local_hash, _ = sync_payload.shared_snapshot(cfg.db_path, local_shared)
        if local_hash != remote_hash and not sync_payload.database_equal(local_shared, shared):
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
        migrated_state = log_file.log_state(verified)
        _save_incremental_receipt(cfg, verified, migrated_state, checked_hash)
        return (
            "Создан постоянный инкрементальный файл lifegraph.lgrsync. "
            "Старые снимки сохранены. Подключите второй компьютер обычной командой sync; "
            "удалять старые снимки пока нельзя."
        )
    finally:
        raw.unlink(missing_ok=True)
        shared.unlink(missing_ok=True)
        (cfg.data_dir / "incremental-migration-local-shared.db").unlink(missing_ok=True)


def _legacy_cleanup_manifest(validated_paths: list[Path], current_path: Path) -> list[dict]:
    """Build the deletion allow-list only from files already authenticated."""
    candidates = sorted(
        {Path(item) for item in validated_paths if Path(item) != current_path},
        key=lambda item: item.name.casefold(),
    )
    return [
        {
            "name": item.name,
            "size": item.stat().st_size,
            "sha256": log_file.digest(item),
        }
        for item in candidates
    ]


def _validate_cleanup_manifest(manifest: object, current_path: Path) -> list[dict]:
    if not isinstance(manifest, list):
        raise sync.SyncError("Повреждён манифест очистки старых снимков.")
    seen = set()
    validated = []
    for item in manifest:
        if not isinstance(item, dict):
            raise sync.SyncError("Повреждена запись манифеста очистки.")
        name, size, checksum = item.get("name"), item.get("size"), item.get("sha256")
        if (not isinstance(name, str) or not name or Path(name).name != name
                or "/" in name or "\\" in name or name == current_path.name
                or type(size) is not int or size < 0
                or not isinstance(checksum, str) or len(checksum) != 64
                or any(ch not in "0123456789abcdef" for ch in checksum)):
            raise sync.SyncError("Некорректная запись манифеста старых файлов.")
        is_legacy_snapshot = name.endswith(sync.EXT)
        is_legacy_fixed_backup = name.startswith("lifegraph-legacy-") and name.endswith(".lgrlegacy")
        if not (is_legacy_snapshot or is_legacy_fixed_backup):
            raise sync.SyncError("Манифест содержит недопустимое имя файла.")
        if name in seen:
            raise sync.SyncError("Манифест содержит повторяющееся имя файла.")
        seen.add(name)
        validated.append({"name": name, "size": size, "sha256": checksum})
    return validated


def _apply_cleanup_manifest(folder: Path, current_path: Path, manifest: list[dict]) -> tuple[int, int, int, list[str]]:
    allowed = {item["name"] for item in manifest}
    removed_count = 0
    removed_bytes = 0
    failures = []
    for item in manifest:
        old_path = folder / item["name"]
        if not old_path.exists():
            continue
        try:
            if old_path.is_dir():
                raise sync.SyncError(f"Вместо старого файла найден каталог «{old_path.name}».")
            if old_path.stat().st_size != item["size"] or log_file.digest(old_path) != item["sha256"]:
                raise sync.SyncError(
                    f"Файл «{old_path.name}» изменился после проверки. Он не удалён."
                )
            size = old_path.stat().st_size
            old_path.unlink()
            removed_count += 1
            removed_bytes += size
        except OSError:
            failures.append(old_path.name)

    remaining_unknown = [
        item.name for item in (
            [p for p in folder.glob("*.lgrsync") if p != current_path]
            + list(folder.glob("lifegraph-legacy-*.lgrlegacy"))
        )
        if item.name not in allowed
    ]
    if remaining_unknown:
        raise sync.SyncError(
            "В общей папке обнаружены старые файлы, которых нет в проверенном манифесте: "
            + ", ".join(sorted(remaining_unknown)[:8])
            + ". Они сохранены."
        )
    return removed_count, removed_bytes, len(failures), failures


def _replace_with_cleanup_checkpoint(path: Path, checkpoint: Path, log: dict,
                                     state: dict, password: str, device: str,
                                     actor: str, manifest: list[dict]) -> dict:
    logical, schema = sync.fingerprint(checkpoint)
    log_file.create_log(
        path, checkpoint, password, device,
        legacy_head=None,
        actor=actor,
        vector=state["vector"],
        devices=state["devices"],
        ack_vectors={item: dict(state["vector"]) for item in state["devices"]},
        required_device_count=state["requiredDeviceCount"],
        cleanup_files=manifest,
        retired_devices=state.get("retiredDevices", []),
        device_last_seen=state.get("lastSeen", {}),
        replace=True,
        expected=log.get("historyStamp", log["stamp"]),
    )
    verified = log_file.read_log(path, password)
    _reject_conflict_copies(path.parent)
    verified_state = log_file.log_state(verified)
    check_db = checkpoint.parent / "verified-cleanup-checkpoint.db"
    try:
        checked_hash, checked_schema = log_file.checkpoint_to_db(verified, check_db)
        if (log_file.digest(path) != verified["stamp"]
                or len(verified["frames"]) != 1
                or checked_hash != logical
                or checked_schema != schema
                or not log_file.all_devices_acknowledged(verified_state)
                or verified["frames"][0]["meta"].get("cleanupFiles") != manifest
                or verified["frames"][0]["meta"].get("legacyHead") is not None):
            raise sync.SyncError(
                "Новый checkpoint не прошёл контроль. Старые снимки не удалены."
            )
    finally:
        check_db.unlink(missing_ok=True)
    return verified


def cleanup_legacy(cfg, folder: Path, password: str, device: str) -> str:
    """Explicit, resumable removal of old files after all devices acknowledge."""
    if len(password) < 12:
        raise sync.SyncError("Пароль должен содержать не менее 12 символов.")
    if not folder.is_dir():
        raise sync.SyncError("Общая папка Dropbox недоступна.")
    _reject_conflict_copies(folder)
    db.migrate(cfg)
    _assert_trackable(cfg)
    path = folder / single_sync.NAME
    with path.open("rb") if path.is_file() else contextlib.nullcontext(None) as current_file:
        magic = current_file.read(len(log_file.MAGIC)) if current_file else b""
    if magic != log_file.MAGIC:
        raise sync.SyncError("Ожидается инкрементальный файл lifegraph.lgrsync.")

    log = log_file.read_log(path, password)
    state = log_file.log_state(log)
    actor, _, _ = _identity(cfg)
    if len(state.get("activeDevices", state["devices"])) < state["requiredDeviceCount"]:
        raise sync.SyncError(
            "Очистка запрещена: не все обязательные активные компьютеры подключили инкрементальную синхронизацию."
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
        remote_projection = work / "remote-shared.db"
        sync_payload.shared_snapshot(remote, remote_projection)
        local_projection = work / "local-shared.db"
        local_hash, _ = sync_payload.shared_snapshot(cfg.db_path, local_projection)
        if local_hash != remote_hash and not sync_payload.database_equal(local_projection, remote_projection):
            raise sync.SyncError(
                "Этот компьютер не совпадает с актуальным общим состоянием. "
                "Сначала выполните обычную синхронизацию."
            )

        checkpoint_meta = log["frames"][0]["meta"]
        stored_manifest = checkpoint_meta.get("cleanupFiles")
        if stored_manifest is None:
            # First cleanup attempt: fully authenticate the old chain and every
            # fixed-name backup before writing a signed, resumable allow-list.
            legacy_head = checkpoint_meta.get("legacyHead")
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

            legacy_single = sorted(folder.glob("lifegraph-legacy-*.lgrlegacy"))
            expected_legacy_salt = legacy_salt if legacy else None
            legacy_single_check = work / "legacy-single-check.db"
            archived_legacy_anchor_found = False
            for old_path in legacy_single:
                old, old_salt, old_cipher, _ = single_sync.read_current(old_path, password)
                if old_path.name != f"lifegraph-legacy-{old['meta']['id']}.lgrlegacy":
                    raise sync.SyncError(f"Имя резервной копии «{old_path.name}» не соответствует её ID.")
                if old["meta"].get("hash") != checkpoint_meta.get("logicalHash"):
                    raise sync.SyncError(
                        f"Резервная копия «{old_path.name}» не совпадает с текущим checkpoint."
                    )
                if old["meta"].get("legacyHead") != legacy_head:
                    raise sync.SyncError(
                        f"Резервная копия «{old_path.name}» указывает на другую старую историю."
                    )
                archived_ancestors = old["meta"].get("ancestors") or []
                if legacy_head and any(
                    isinstance(item, list) and len(item) == 2 and item[0] == legacy_head
                    for item in archived_ancestors
                ):
                    archived_legacy_anchor_found = True
                if expected_legacy_salt is None:
                    expected_legacy_salt = old_salt
                elif old_salt != expected_legacy_salt:
                    raise sync.SyncError(
                        f"Резервная копия «{old_path.name}» использует другую историю шифрования."
                    )
                sync.load_payload(old, old_cipher, legacy_single_check)
                legacy_single_check.unlink(missing_ok=True)

            # A migration archive may be the only retained proof of the old
            # chain. Accept it only when its authenticated ancestry includes
            # the checkpoint's legacyHead and its payload has been verified
            # against the new checkpoint above.
            if legacy_head and not legacy and not archived_legacy_anchor_found:
                raise sync.SyncError(
                    "Не найдена старая история или её проверенный архив, указанный в checkpoint. "
                    "Файлы не удалены."
                )

            # Only include authenticated immutable-chain members and the
            # fixed-name backup that was decrypted and validated above.
            validated_paths = [item["path"] for item in legacy.values()]
            validated_paths.extend(legacy_single)
            manifest = _validate_cleanup_manifest(
                _legacy_cleanup_manifest(validated_paths, path), path
            )
            compacted = work / "checkpoint.db"
            sync_payload.shared_snapshot(remote, compacted)
            log = log_file.read_log(path, password)
            verified = _replace_with_cleanup_checkpoint(
                path, compacted, log, state, password, device, actor, manifest
            )
        else:
            manifest = _validate_cleanup_manifest(stored_manifest, path)
            if checkpoint_meta.get("legacyHead") is not None:
                raise sync.SyncError("Неполное состояние возобновляемой очистки. Старые файлы сохранены.")
            verified = log

        _reject_conflict_copies(folder)
        if log_file.digest(path) != verified["stamp"]:
            raise sync.SyncError(
                "Постоянный файл изменился после проверки checkpoint. Старые снимки сохранены."
            )

        if not manifest:
            remaining = [
                p.name for p in (
                    [item for item in folder.glob("*.lgrsync") if item != path]
                    + list(folder.glob("lifegraph-legacy-*.lgrlegacy"))
                )
            ]
            if remaining:
                raise sync.SyncError(
                    "В общей папке остались старые файлы вне манифеста: "
                    + ", ".join(sorted(remaining)[:8])
                )
            with db.session(cfg) as conn:
                sync_journal.prune_compacted(conn, state["vector"])
            _save_incremental_receipt(cfg, verified, log_file.log_state(verified), remote_hash)
            return "Старая история снимков очищена. Постоянный файл lifegraph.lgrsync сохранён; остальные файлы общей папки не затрагивались."

        removed_count, removed_bytes, failure_count, failures = _apply_cleanup_manifest(
            folder, path, manifest
        )
        _reject_conflict_copies(folder)
        if failure_count:
            with db.session(cfg) as conn:
                sync_journal.prune_compacted(conn, state["vector"])
            _save_incremental_receipt(cfg, verified, log_file.log_state(verified), remote_hash)
            detail = (
                f"Удалено старых файлов: {removed_count}; освобождаемый объём: "
                f"{removed_bytes / (1024 * 1024):.2f} МБ. "
                "Очистка сохранена в манифесте и может быть продолжена повторным запуском. "
                "Не удалось удалить: " + ", ".join(failures[:8]) + "."
            )
            return detail

        # No predecessor files remain. Clear the authenticated manifest last;
        # if the process stops before this write, the next run sees the same
        # manifest, treats already-deleted files as complete, and finishes.
        final_checkpoint = work / "final-checkpoint.db"
        sync_payload.shared_snapshot(remote, final_checkpoint)
        latest = log_file.read_log(path, password)
        final_log = _replace_with_cleanup_checkpoint(
            path, final_checkpoint, latest, state, password, device, actor, []
        )
        _reject_conflict_copies(folder)
        if log_file.digest(path) != final_log["stamp"]:
            raise sync.SyncError(
                "Постоянный файл изменился при завершении очистки. Манифест сохранён."
            )
        with db.session(cfg) as conn:
            sync_journal.prune_compacted(conn, state["vector"])
        _save_incremental_receipt(cfg, final_log, log_file.log_state(final_log), remote_hash)

    return (
        f"Удалено старых файлов: {removed_count}; освобождаемый объём: "
        f"{removed_bytes / (1024 * 1024):.2f} МБ. "
        "Старая история снимков удалена. Остальные файлы общей папки не затрагивались."
    )
