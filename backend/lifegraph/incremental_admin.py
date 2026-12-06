"""Device administration and synchronization readiness checks."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Any

from . import incremental_state as state
from . import incremental_apply as apply
from . import incremental_protocol as protocol
from . import incremental_snapshot as snapshot
from . import incremental_journal as journal
from . import incremental_schema as schema
from . import incremental_identity as identity
from . import incremental_engine as engine
from .config import Config
from .incremental_lock import locked_sync


def _receipt(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM sync_v2_receipts WHERE key=?", (key,)
    ).fetchone()
    return str(row[0]) if row else None


class AdminError(ValueError):
    """A device-management operation is not safe or not permitted."""


def inspect_sync_state(log_path: Path, password: str) -> dict[str, Any]:
    try:
        current, log = state.read_state(log_path, password)
    except (protocol.ProtocolError, state.StateError, identity.IdentityError) as exc:
        raise AdminError(str(exc)) from exc

    devices: list[dict[str, Any]] = []
    for device_id, device in sorted(current.devices.items()):
        ack = current.ack_vectors.get(device_id, {})
        required_vector = (
            device.retired_vector if device.retired and device.retired_vector is not None
            else current.vector
        )
        missing = {
            actor: sequence
            for actor, sequence in required_vector.items()
            if ack.get(actor, 0) < sequence
        }
        devices.append({
            "device_id": device_id,
            "registered_utc": device.registered_utc,
            "retired": device.retired,
            "ack_vector": dict(sorted(ack.items())),
            "missing": dict(sorted(missing.items())),
            "acknowledged": not missing,
        })

    return {
        "file_id": log.file_id,
        "file_hash": log.file_hash,
        "file_size": log.file_size,
        "frame_count": log.frame_count,
        "vector": dict(sorted(current.vector.items())),
        "devices": devices,
        "can_compact": state.can_compact(current),
        "can_cleanup_legacy": state.can_cleanup_legacy(current),
        "required_device_count": current.required_device_count,
    }


@locked_sync
def retire_device(
    cfg: Config,
    log_path: Path,
    password: str,
    device_id: str,
    *,
    confirmation: str,
) -> dict[str, Any]:
    """Retire an acknowledged device only after explicit user confirmation."""
    if confirmation != "ДА":
        raise AdminError("Для отключения устройства требуется явное подтверждение «ДА».")
    try:
        log = protocol.read_log(log_path, password, include_frames=True)
        current = state.reduce_frames(log.frames, file_id=log.file_id)
    except (protocol.ProtocolError, state.StateError) as exc:
        raise AdminError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        retired_by = identity.ensure_identity(cfg, conn)
        local_hash, _ = snapshot.shared_fingerprint(conn)
        last_shared = _receipt(conn, "last_shared_fingerprint")
        pending = journal.pending_transactions(conn, limit=1)

    if pending or (last_shared is not None and last_shared != local_hash):
        raise AdminError("Нельзя отключить устройство: локальные общие изменения ещё не опубликованы.")

    target = current.devices.get(device_id)
    if target is None or target.retired:
        raise AdminError("Устройство не найдено или уже отключено.")
    if device_id == retired_by:
        raise AdminError("Нельзя отключить устройство, с которого выполняется операция.")
    if not state.dominates(current.ack_vectors.get(device_id, {}), current.vector):
        raise AdminError("Устройство ещё не подтвердило все опубликованные изменения.")

    # For post-checkpoint history, retirement requires a real ACK bound to the
    # exact journal prefix and to the same materialized shared state. The
    # reducer's vector alone is not sufficient evidence of successful apply.
    if current.vector != current.checkpoint_vector:
        latest_ack = None
        for index, item in enumerate(log.frames[1:], start=1):
            if item.get("type") == "ACK" and item.get("device_id") == device_id:
                if index >= len(log.frame_prefix_file_hashes):
                    raise AdminError("Не удалось проверить версию журнала, подтверждённую устройством.")
                if item.get("observed_file_hash") != log.frame_prefix_file_hashes[index]:
                    raise AdminError("Подтверждение устройства ссылается на другую версию журнала.")
                latest_ack = item
        if (
            latest_ack is None
            or not state.dominates(latest_ack.get("vector", {}), current.vector)
            or latest_ack.get("shared_fingerprint") != local_hash
        ):
            raise AdminError(
                "Нельзя отключить устройство: нет подтверждения получения и применения полного текущего состояния."
            )

    frame = {
        "type": "DEVICE_RETIRE",
        "device_id": device_id,
        "retired_by": retired_by,
        "retired_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    try:
        state.reduce_frame(current, frame)
        updated = protocol.append_frame(
            log_path,
            password,
            frame,
            expected_file_hash=log.file_hash,
        )
        verified, _ = state.read_state(log_path, password)
    except (protocol.ProtocolError, state.StateError) as exc:
        raise AdminError(str(exc)) from exc

    return {
        "device_id": device_id,
        "retired": verified.devices[device_id].retired,
        "can_compact": state.can_compact(verified),
        "file_hash": updated.file_hash,
    }



def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@locked_sync
def compact_log(
    cfg: Config,
    log_path: Path,
    password: str,
) -> dict[str, Any]:
    """Replace a fully acknowledged event history with one verified checkpoint."""
    log_path = Path(log_path)
    try:
        log = protocol.read_log(log_path, password, include_frames=True)
        current = state.reduce_frames(log.frames, file_id=log.file_id)
    except (protocol.ProtocolError, state.StateError) as exc:
        raise AdminError(str(exc)) from exc

    if not state.can_compact(current):
        raise AdminError("Уплотнение запрещено: не все активные устройства подтвердили весь журнал.")

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        local_device = identity.ensure_identity(cfg, conn)
        local_hash, row_counts = snapshot.shared_fingerprint(conn)
        pending = journal.pending_transactions(conn, limit=1)
        last_shared = conn.execute(
            "SELECT value FROM sync_v2_receipts WHERE key='last_shared_fingerprint'"
        ).fetchone()
    if local_device not in current.devices or current.devices[local_device].retired:
        raise AdminError("Уплотнение может выполнять только активное зарегистрированное устройство.")
    if pending:
        raise AdminError("Есть неопубликованные локальные изменения; сначала выполните обмен.")
    if local_hash != (last_shared[0] if last_shared else None):
        raise AdminError("Локальная база не совпадает с последним подтверждённым состоянием.")
    if current.vector == current.checkpoint_vector and (
        local_hash != current.shared_fingerprint or row_counts != current.row_counts
    ):
        raise AdminError("Локальная база не совпадает с исходной контрольной точкой.")

    active_ids = [
        device_id for device_id, device in current.devices.items() if not device.retired
    ]
    if current.vector != current.checkpoint_vector:
        latest_acks: dict[str, dict[str, Any]] = {}
        for index, frame in enumerate(log.frames[1:], start=1):
            if frame.get("type") != "ACK":
                continue
            if index >= len(log.frame_prefix_file_hashes):
                raise AdminError(
                    "Нельзя проверить контрольную сумму префикса для подтверждения устройства."
                )
            expected_prefix_hash = log.frame_prefix_file_hashes[index]
            if frame.get("observed_file_hash") != expected_prefix_hash:
                raise AdminError(
                    "Подтверждение устройства ссылается не на ту версию облачного журнала."
                )
            latest_acks[str(frame["device_id"])] = frame
        for device_id in active_ids:
            ack = latest_acks.get(device_id)
            if (
                ack is None
                or not state.dominates(ack.get("vector", {}), current.vector)
                or ack.get("shared_fingerprint") != local_hash
            ):
                raise AdminError(
                    "Уплотнение запрещено: нет подтверждения полного итогового состояния от каждого активного устройства."
                )
    elif local_hash != current.shared_fingerprint:
        raise AdminError("Локальная база не совпадает с исходной контрольной точкой.")

    cfg.ensure()
    with tempfile.TemporaryDirectory(prefix="lgr-sync-compact-") as temp_dir:
        checkpoint_path = Path(temp_dir) / "shared.db"
        info = snapshot.build_shared_snapshot(cfg.db_path, checkpoint_path)
        if info.shared_fingerprint != local_hash or info.row_counts != row_counts:
            raise AdminError("Общие данные изменились во время подготовки уплотнения.")
        checkpoint = state.checkpoint_payload(
            checkpoint_path,
            schema_version=info.schema_version,
            schema_fingerprint=info.schema_fingerprint,
            shared_fingerprint=info.shared_fingerprint,
            row_counts=info.row_counts,
            vector=current.vector,
            created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
        )
        temporary_log = log_path.with_name(
            log_path.name + ".compact-" + uuid.uuid4().hex + ".tmp"
        )
        try:
            new_log = protocol.create_log(temporary_log, password, checkpoint)
            active_actor = active_ids[0]
            for device_id, device in sorted(current.devices.items()):
                registration = {
                    "type": "DEVICE_REGISTER",
                    "device_id": device_id,
                    "registered_utc": device.registered_utc,
                    "checkpoint_file_id": new_log.file_id,
                    "checkpoint_shared_fingerprint": info.shared_fingerprint,
                    "base_vector": checkpoint["vector"],
                }
                new_log = protocol.append_frame(
                    temporary_log,
                    password,
                    registration,
                    expected_file_hash=new_log.file_hash,
                )

            # All devices must be registered before any retirement frame can
            # refer to the active actor which performs the retirement.
            for device_id, device in sorted(current.devices.items()):
                if not device.retired:
                    continue
                retired_frame = {
                    "type": "DEVICE_RETIRE",
                    "device_id": device_id,
                    "retired_by": active_actor,
                    "retired_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                }
                new_log = protocol.append_frame(
                    temporary_log,
                    password,
                    retired_frame,
                    expected_file_hash=new_log.file_hash,
                )

            verified_log = protocol.read_log(
                temporary_log, password, include_frames=True
            )
            verified_state = state.reduce_frames(
                verified_log.frames, file_id=verified_log.file_id
            )
            if (
                not state.can_compact(verified_state)
                or verified_state.vector != current.vector
                or verified_state.shared_fingerprint != info.shared_fingerprint
            ):
                raise AdminError("Новая контрольная точка не прошла итоговую проверку.")

            # Dropbox has no compare-and-swap. Recheck the exact old file hash
            # immediately before replacement; keep a verified local recovery copy.
            latest_old = protocol.read_log(log_path, password)
            if latest_old.file_hash != log.file_hash:
                raise AdminError("Облачный файл изменился во время уплотнения; операция отменена.")
            with sqlite3.connect(cfg.db_path, timeout=10) as conn:
                current_hash, _ = snapshot.shared_fingerprint(conn)
                if current_hash != info.shared_fingerprint or journal.pending_transactions(conn, limit=1):
                    raise AdminError("Локальная база изменилась во время уплотнения; операция отменена.")

            backup_path = cfg.backups_dir / (
                "lifegraph-sync-" + log.file_id + ".lgrsync.bak"
            )
            if backup_path.exists():
                raise AdminError("Резервная копия старого журнала уже существует; перезапись запрещена.")
            shutil.copy2(log_path, backup_path)
            if _sha256_file(backup_path) != _sha256_file(log_path):
                backup_path.unlink(missing_ok=True)
                raise AdminError("Не удалось проверить резервную копию старого журнала.")

            os.replace(temporary_log, log_path)
            try:
                final_log = protocol.read_log(log_path, password, include_frames=True)
                final_state = state.reduce_frames(
                    final_log.frames, file_id=final_log.file_id
                )
                if (
                    final_log.file_id != verified_log.file_id
                    or final_log.file_hash != verified_log.file_hash
                    or not state.can_compact(final_state)
                ):
                    raise AdminError("Новый облачный файл не прошёл проверку после замены.")
            except BaseException:
                shutil.copy2(backup_path, log_path)
                raise

            with sqlite3.connect(cfg.db_path, timeout=10) as conn:
                values = {
                    "file_id": final_log.file_id,
                    "checkpoint_shared_fingerprint": info.shared_fingerprint,
                    "last_shared_fingerprint": info.shared_fingerprint,
                    "last_ack_shared_fingerprint": info.shared_fingerprint,
                    "last_ack_vector": json.dumps(current.vector, sort_keys=True),
                    "last_file_hash": final_log.file_hash,
                    "last_ack_file_hash": final_log.file_hash,
                    "last_frame_count": str(final_log.frame_count),
                }
                conn.executemany(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES(?,?)",
                    list(values.items()),
                )
                conn.commit()

            return {
                "old_file_id": log.file_id,
                "new_file_id": final_log.file_id,
                "backup_path": str(backup_path),
                "file_hash": final_log.file_hash,
                "file_size": final_log.file_size,
                "frame_count": final_log.frame_count,
                "vector": current.vector,
            }
        finally:
            temporary_log.unlink(missing_ok=True)



def _checkpoint_fingerprint_after_reverting_pending(
    cfg: Config,
    pending: list[dict[str, Any]],
    device_id: str,
    checkpoint_sequence: int,
    checkpoint_path: Path,
) -> tuple[str, dict[str, int], list[str]]:
    """Undo only local events newer than the new checkpoint in a disposable DB."""
    covered = [item for item in pending if int(item["sequence"]) <= checkpoint_sequence]
    newer = [item for item in pending if int(item["sequence"]) > checkpoint_sequence]
    expected = checkpoint_sequence + 1
    for batch in newer:
        if str(batch["device_id"]) != device_id or int(batch["sequence"]) != expected:
            raise AdminError(
                "Локальный журнал не продолжает вектор новой контрольной точки без пропусков."
            )
        expected += 1

    source = sqlite3.connect(cfg.db_path, timeout=10)
    target = sqlite3.connect(checkpoint_path, timeout=10)
    target.row_factory = sqlite3.Row
    try:
        source.backup(target)
        target.execute("PRAGMA foreign_keys=ON")
        target.execute("BEGIN IMMEDIATE")
        with journal.suppress_events(target):
            undo_device = "undo-" + uuid.uuid4().hex
            undo_sequence = 0
            for batch in reversed(newer):
                undo_sequence += 1
                inverse_changes = []
                for change in reversed(batch["changes"]):
                    operation = change["operation"]
                    before = change["before"]
                    after = change["after"]
                    pk = dict(change["pk"])
                    if operation == "insert":
                        inverse_operation = "delete"
                        inverse_before, inverse_after = after, None
                    elif operation == "delete":
                        inverse_operation = "insert"
                        inverse_before, inverse_after = None, before
                    elif operation == "update":
                        inverse_operation = "update"
                        inverse_before, inverse_after = after, before
                        pk_columns = schema.primary_key_columns(target, change["table"])
                        if any(before[name] != after[name] for name in pk_columns):
                            pk = {name: after[name] for name in pk_columns}
                    else:
                        raise AdminError("Локальный журнал содержит неизвестную операцию.")
                    inverse_changes.append({
                        "ordinal": len(inverse_changes),
                        "table": change["table"],
                        "pk": pk,
                        "operation": inverse_operation,
                        "before": inverse_before,
                        "after": inverse_after,
                    })
                inverse = {
                    "type": "EVENT_BATCH",
                    "device_id": undo_device,
                    "sequence": undo_sequence,
                    "transaction_id": "undo-" + str(batch["transaction_id"]),
                    "created_utc": str(batch["created_utc"]),
                    "changes": inverse_changes,
                }
                apply.apply_batch(target, inverse)
        target.commit()
        integrity = str(target.execute("PRAGMA integrity_check").fetchone()[0])
        if integrity.lower() != "ok":
            raise AdminError("Временная проверка локальных изменений не прошла integrity_check.")
        violations = target.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise AdminError("Откат локальных событий нарушил внешние ключи.")
        fingerprint, counts = snapshot.shared_fingerprint(target)
        return fingerprint, counts, [str(item["transaction_id"]) for item in covered]
    except apply.ConflictError as exc:
        if target.in_transaction:
            target.rollback()
        raise AdminError(
            "Локальные неопубликованные события нельзя безопасно сопоставить с новой контрольной точкой."
        ) from exc
    finally:
        target.close()
        source.close()



@locked_sync
def adopt_compacted_log(
    cfg: Config,
    log_path: Path,
    password: str,
) -> dict[str, Any]:
    """Adopt a compacted checkpoint only if this device had acknowledged it."""
    try:
        log = protocol.read_log(log_path, password, include_frames=True)
        checkpoint = engine._checkpoint_from_log(log)
        current = state.reduce_frames(log.frames, file_id=log.file_id)
    except (protocol.ProtocolError, state.StateError, engine.ExchangeError) as exc:
        raise AdminError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        device_id = identity.ensure_identity(cfg, conn)
        device = current.devices.get(device_id)
        if device is None or device.retired:
            raise AdminError("Устройство отсутствует в новом журнале или отключено.")
        old_file_id = _receipt(conn, "file_id")
        if old_file_id == log.file_id:
            return {"adopted": False, "file_id": log.file_id}
        try:
            ack_vector = json.loads(_receipt(conn, "last_ack_vector") or "{}")
            ack_vector = state.validate_vector(ack_vector)
        except (TypeError, ValueError, state.StateError) as exc:
            raise AdminError("Локальная квитанция подтверждения повреждена.") from exc
        local_hash, counts = snapshot.shared_fingerprint(conn)
        pending = journal.pending_transactions(conn)
        checkpoint_sequence = int(checkpoint["vector"].get(device_id, 0))
        if (
            not state.dominates(ack_vector, checkpoint["vector"])
            or _receipt(conn, "last_ack_shared_fingerprint")
            != checkpoint["shared_fingerprint"]
            or int(conn.execute("PRAGMA user_version").fetchone()[0])
            != checkpoint["schema_version"]
            or schema.schema_fingerprint(conn) != checkpoint["schema_fingerprint"]
        ):
            raise AdminError(
                "Этот компьютер не подтвердил данные новой контрольной точки. "
                "Автоматическое принятие запрещено."
            )
        if local_hash != checkpoint["shared_fingerprint"] or counts != checkpoint["row_counts"]:
            with tempfile.TemporaryDirectory(prefix="lgr-sync-adopt-") as temp_dir:
                check_path = Path(temp_dir) / "reverted.db"
                base_hash, base_counts, covered_txids = (
                    _checkpoint_fingerprint_after_reverting_pending(
                        cfg, pending, device_id, checkpoint_sequence, check_path
                    )
                )
            if base_hash != checkpoint["shared_fingerprint"] or base_counts != checkpoint["row_counts"]:
                raise AdminError(
                    "Локальная база содержит изменения, не подтверждённые в новой контрольной точке. "
                    "Автоматическое принятие запрещено."
                )
        else:
            covered_txids = [
                str(item["transaction_id"])
                for item in pending
                if int(item["sequence"]) <= checkpoint_sequence
            ]
        values = {
            "file_id": log.file_id,
            "checkpoint_shared_fingerprint": checkpoint["shared_fingerprint"],
            "last_shared_fingerprint": checkpoint["shared_fingerprint"],
            "last_ack_shared_fingerprint": checkpoint["shared_fingerprint"],
            "last_ack_vector": json.dumps(checkpoint["vector"], sort_keys=True),
            "last_file_hash": log.file_hash,
            "last_ack_file_hash": log.file_hash,
            "last_frame_count": str(log.frame_count),
        }
        conn.executemany(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES(?,?)",
            list(values.items()),
        )
        journal.mark_exported(conn, covered_txids)
        conn.commit()

    return {
        "adopted": True,
        "device_id": device_id,
        "old_file_id": old_file_id,
        "new_file_id": log.file_id,
        "shared_fingerprint": checkpoint["shared_fingerprint"],
    }
