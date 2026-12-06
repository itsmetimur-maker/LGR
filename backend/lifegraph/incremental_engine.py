"""First-stage coordinator for creating a shared checkpoint and publishing local deltas.

This module deliberately does not download/apply remote changes yet. It makes
checkpoint creation and append-only publication crash-recoverable and testable.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import incremental_apply
from . import incremental_journal as journal
from . import incremental_identity as identity
from . import incremental_schema as schema
from . import incremental_protocol as protocol
from . import incremental_snapshot as snapshot
from . import incremental_state
from .config import Config
from .incremental_lock import locked_sync


class ExchangeError(ValueError):
    """The local journal and encrypted shared log cannot be reconciled safely."""


def _checkpoint_from_log(state: protocol.LogState) -> dict[str, Any]:
    if not state.frames:
        raise ExchangeError("Для обмена требуется полностью проверенная контрольная точка.")
    checkpoint = state.frames[0]
    try:
        incremental_state.reduce_frame(None, checkpoint)
    except incremental_state.StateError as exc:
        raise ExchangeError(str(exc)) from exc
    return checkpoint


def _decode_checkpoint(checkpoint: dict[str, Any], destination: Path) -> snapshot.SnapshotInfo:
    encoded = checkpoint["snapshot_b64"]
    if not isinstance(encoded, str):
        raise ExchangeError("Содержимое контрольной точки имеет неверный формат.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ExchangeError("Содержимое контрольной точки повреждено.") from exc
    if hashlib.sha256(raw).hexdigest() != checkpoint["snapshot_sha256"]:
        raise ExchangeError("Контрольная сумма базы в контрольной точке не совпадает.")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise ExchangeError("Файл для распаковки контрольной точки уже существует.")
    destination.write_bytes(raw)
    try:
        info = snapshot.inspect_shared_snapshot(destination)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    if (
        info.schema_version != checkpoint["schema_version"]
        or info.schema_fingerprint != checkpoint["schema_fingerprint"]
        or info.shared_fingerprint != checkpoint["shared_fingerprint"]
        or info.row_counts != checkpoint["row_counts"]
    ):
        destination.unlink(missing_ok=True)
        raise ExchangeError("Содержимое контрольной точки не совпадает с её метаданными.")
    return info


@locked_sync
def initialize_log(
    cfg: Config,
    log_path: Path,
    password: str,
    *,
    device_id: str | None = None,
) -> protocol.LogState:
    """Create the first encrypted log from the current shared DB; never overwrite."""
    log_path = Path(log_path)
    if log_path.exists():
        raise ExchangeError("Файл синхронизации уже существует; инициализация запрещена.")
    existing_snapshots = [
        item for item in log_path.parent.glob("*.lgrsync")
        if item.resolve() != log_path.resolve()
    ] if log_path.parent.exists() else []
    if existing_snapshots:
        raise ExchangeError(
            "В общей папке уже есть файлы прежней синхронизации. "
            "Инициализация разрешена только в новой пустой папке."
        )
    cfg.ensure()

    # Install local-only metadata and triggers before taking the shared snapshot.
    conn = sqlite3.connect(cfg.db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        local_device = identity.ensure_identity(cfg, conn, device_id)
        journal.install_tracking(conn)
        if conn.in_transaction:
            conn.commit()
        pending = journal.pending_transactions(conn)
        max_sequence = max(
            (int(item["sequence"]) for item in pending),
            default=0,
        )
        # The checkpoint contains the current complete shared state, so every
        # transaction already in the local journal is represented by its vector.
        next_sequence = int(
            conn.execute(
                "SELECT value FROM sync_v2_meta WHERE key='next_sequence'"
            ).fetchone()[0]
        )
        max_sequence = max(max_sequence, next_sequence - 1)
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()

    with tempfile.TemporaryDirectory(prefix="lgr-sync-checkpoint-") as temp_dir:
        checkpoint_path = Path(temp_dir) / "shared.db"
        info = snapshot.build_shared_snapshot(cfg.db_path, checkpoint_path)
        raw = checkpoint_path.read_bytes()
        checkpoint = incremental_state.checkpoint_payload(
            checkpoint_path,
            schema_version=info.schema_version,
            schema_fingerprint=info.schema_fingerprint,
            shared_fingerprint=info.shared_fingerprint,
            row_counts=info.row_counts,
            vector={local_device: max_sequence} if max_sequence else {},
            created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
        )
        try:
            state = protocol.create_log(log_path, password, checkpoint)
            registration = {
                "type": "DEVICE_REGISTER",
                "device_id": local_device,
                "registered_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                "checkpoint_file_id": state.file_id,
                "checkpoint_shared_fingerprint": info.shared_fingerprint,
                "base_vector": checkpoint["vector"],
            }
            initial_state = incremental_state.reduce_frame(None, checkpoint)
            incremental_state.reduce_frame(initial_state, registration)
            state = protocol.append_frame(
                log_path,
                password,
                registration,
                expected_file_hash=state.file_hash,
            )
            with sqlite3.connect(cfg.db_path, timeout=10) as local:
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('file_id',?)",
                    (state.file_id,),
                )
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('checkpoint_shared_fingerprint',?)",
                    (info.shared_fingerprint,),
                )
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('registered_device_id',?)",
                    (local_device,),
                )
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('last_shared_fingerprint',?)",
                    (info.shared_fingerprint,),
                )
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('last_ack_vector',?)",
                    (json.dumps(checkpoint["vector"], sort_keys=True),),
                )
                local.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('last_ack_shared_fingerprint',?)",
                    (info.shared_fingerprint,),
                )
                local.commit()
            return state
        except (protocol.ProtocolError, incremental_state.StateError, identity.IdentityError) as exc:
            raise ExchangeError(str(exc)) from exc


def _validated_event_index(
    state: protocol.LogState,
    checkpoint: dict[str, Any],
) -> tuple[dict[tuple[str, int], str], dict[str, int]]:
    try:
        reduced = incremental_state.reduce_frames(state.frames, file_id=state.file_id)
    except incremental_state.StateError as exc:
        raise ExchangeError(str(exc)) from exc
    event_hashes: dict[tuple[str, int], str] = {}
    for frame in state.frames[1:]:
        if frame.get("type") == "EVENT_BATCH":
            key = (str(frame["device_id"]), int(frame["sequence"]))
            if key in event_hashes:
                raise ExchangeError("Облачный журнал содержит повторный номер события устройства.")
            event_hashes[key] = incremental_apply.event_hash(frame)
    return event_hashes, dict(reduced.vector)


def _mark_batch_published(
    cfg: Config,
    batch: dict[str, Any],
    digest: str,
) -> None:
    """Atomically mark export and local application of an event already in the log."""
    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        key = (batch["device_id"], batch["sequence"])
        prior = conn.execute(
            "SELECT event_hash FROM sync_v2_applied WHERE device_id=? AND sequence=?",
            key,
        ).fetchone()
        if prior is not None and str(prior["event_hash"]) != digest:
            raise ExchangeError("Локальная квитанция события содержит другое содержимое.")
        conn.execute(
            "INSERT OR IGNORE INTO sync_v2_applied"
            "(device_id,sequence,transaction_id,event_hash,applied_utc) "
            "VALUES(?,?,?,?,?)",
            (
                batch["device_id"],
                batch["sequence"],
                batch["transaction_id"],
                digest,
                dt.datetime.now(dt.timezone.utc).isoformat(),
            ),
        )
        conn.execute(
            "UPDATE sync_v2_transactions SET exported=1 WHERE txid=?",
            (batch["transaction_id"],),
        )
        conn.commit()



@contextmanager
def _materialized_remote_connection(
    cfg: Config,
    log_state: protocol.LogState,
    checkpoint: dict[str, Any],
) -> Iterator[sqlite3.Connection]:
    """Build the cloud's current shared state from checkpoint plus every event.

    The projection is disposable and starts from the encrypted checkpoint, not
    from this computer's potentially stale shared rows. This prevents a local
    pending event from being appended if its before-image no longer matches the
    cloud's current state.
    """
    with tempfile.TemporaryDirectory(prefix="lgr-sync-remote-") as temp_dir:
        checkpoint_path = Path(temp_dir) / "checkpoint.db"
        remote_path = Path(temp_dir) / "remote.db"
        checkpoint_info = _decode_checkpoint(checkpoint, checkpoint_path)
        source = sqlite3.connect(cfg.db_path, timeout=10)
        remote = sqlite3.connect(remote_path, timeout=10)
        remote.row_factory = sqlite3.Row
        checkpoint_conn = sqlite3.connect(checkpoint_path, timeout=10)
        checkpoint_conn.row_factory = sqlite3.Row
        try:
            source.backup(remote)
            remote.execute("PRAGMA foreign_keys=ON")
            local_version = int(remote.execute("PRAGMA user_version").fetchone()[0])
            if (
                local_version != checkpoint_info.schema_version
                or snapshot.schema_fingerprint(remote) != checkpoint_info.schema_fingerprint
            ):
                raise ExchangeError(
                    "Структура локальной базы отличается от контрольной точки облака."
                )

            remote.execute("BEGIN IMMEDIATE")
            with journal.suppress_events(remote):
                snapshot.replace_shared_rows(remote, checkpoint_conn)
            remote.execute("DELETE FROM sync_v2_applied")
            remote.commit()
            checkpoint_hash, checkpoint_counts = snapshot.shared_fingerprint(remote)
            if (
                checkpoint_hash != checkpoint_info.shared_fingerprint
                or checkpoint_counts != checkpoint_info.row_counts
            ):
                raise ExchangeError("Не удалось точно восстановить облачную контрольную точку.")

            remote.execute("BEGIN IMMEDIATE")
            try:
                with journal.suppress_events(remote):
                    for frame in log_state.frames[1:]:
                        if frame.get("type") == "EVENT_BATCH":
                            incremental_apply.apply_batch(remote, frame)
                remote.commit()
            except BaseException:
                if remote.in_transaction:
                    remote.rollback()
                raise

            integrity = str(remote.execute("PRAGMA integrity_check").fetchone()[0])
            if integrity.lower() != "ok":
                raise ExchangeError("Материализованное облачное состояние не прошло integrity_check.")
            violations = remote.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise ExchangeError("Материализованное облачное состояние содержит нарушения внешних ключей.")
            yield remote
        except incremental_apply.ConflictError as exc:
            raise ExchangeError(
                "Сам облачный журнал содержит конфликтующие изменения; публикация остановлена."
            ) from exc
        except sqlite3.Error as exc:
            raise ExchangeError("Не удалось восстановить текущее облачное состояние из журнала.") from exc
        finally:
            checkpoint_conn.close()
            remote.close()
            source.close()


def _record_publish_conflicts(
    cfg: Config,
    batch: dict[str, Any],
    conflicts: list[dict[str, Any]],
) -> int:
    """Store a blocked local event and the cloud row it conflicts with."""
    created = dt.datetime.now(dt.timezone.utc).isoformat()
    device_id = str(batch["device_id"])
    sequence = int(batch["sequence"])
    transaction_id = str(batch["transaction_id"])
    saved = 0
    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        for conflict in conflicts:
            table = str(conflict.get("table") or "")
            if table not in schema.SHARED_TABLES:
                table = ""
            pk_json = json.dumps(conflict.get("pk"), ensure_ascii=False, sort_keys=True)
            # In this direction, the event's after-image is the local choice and
            # conflict["local"] is the current cloud row.
            values = (
                device_id,
                sequence,
                transaction_id,
                table,
                pk_json,
                json.dumps(conflict.get("remote_after"), ensure_ascii=False, sort_keys=True),
                json.dumps(conflict.get("remote_before"), ensure_ascii=False, sort_keys=True),
                json.dumps(conflict.get("local"), ensure_ascii=False, sort_keys=True),
                created,
            )
            cursor = conn.execute(
                "INSERT INTO sync_v2_conflicts("
                "device_id,sequence,transaction_id,table_name,pk_json,local_json,"
                "remote_before_json,remote_after_json,detected_utc"
                ") SELECT ?,?,?,?,?,?,?,?,? WHERE NOT EXISTS ("
                "SELECT 1 FROM sync_v2_conflicts WHERE device_id=? AND sequence=? "
                "AND table_name=? AND pk_json=? AND resolved_utc IS NULL"
                ")",
                values + (device_id, sequence, table, pk_json),
            )
            saved += max(0, cursor.rowcount)
        conn.commit()
    return saved



@locked_sync
def publish_pending(
    cfg: Config,
    log_path: Path,
    password: str,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    """Append local pending transactions once; recover safely after interrupted marking."""
    log_path = Path(log_path)
    try:
        state = protocol.read_log(log_path, password, include_frames=True)
    except protocol.ProtocolError as exc:
        raise ExchangeError(str(exc)) from exc
    checkpoint = _checkpoint_from_log(state)
    event_hashes, last_by_device = _validated_event_index(state, checkpoint)

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        device_row = conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()
        if device_row is None or not device_row["value"]:
            raise ExchangeError("Локальное устройство ещё не зарегистрировано в журнале.")
        device_id = identity.ensure_identity(cfg, conn)
        reduced_state = incremental_state.reduce_frames(state.frames)
        device_state = reduced_state.devices.get(device_id)
        if device_state is None or device_state.retired:
            raise ExchangeError("Локальное устройство не зарегистрировано или отключено в облачном журнале.")
        local_file_id = conn.execute(
            "SELECT value FROM sync_v2_receipts WHERE key='file_id'"
        ).fetchone()
        local_device_id = conn.execute(
            "SELECT value FROM sync_v2_receipts WHERE key='registered_device_id'"
        ).fetchone()
        if (
            local_file_id is None or str(local_file_id["value"]) != state.file_id
            or local_device_id is None or str(local_device_id["value"]) != device_id
        ):
            raise ExchangeError("Локальная регистрация устройства не завершена.")
        pending = journal.pending_transactions(conn, limit=limit)

    appended = 0
    covered_by_checkpoint = 0
    recovered_existing = 0
    with _materialized_remote_connection(cfg, state, checkpoint) as remote:
        for batch in pending:
            sequence = int(batch["sequence"])
            key = (device_id, sequence)
            digest = incremental_apply.event_hash(batch)
            checkpoint_sequence = int(checkpoint["vector"].get(device_id, 0))

            if sequence <= checkpoint_sequence:
                covered_by_checkpoint += 1
                with sqlite3.connect(cfg.db_path, timeout=10) as conn:
                    journal.mark_exported(conn, [batch["transaction_id"]])
                continue

            existing_digest = event_hashes.get(key)
            if existing_digest is not None:
                if existing_digest != digest:
                    raise ExchangeError(
                        "Номер локального события уже присутствует в облаке с другим содержимым."
                    )
                recovered_existing += 1
                _mark_batch_published(cfg, batch, digest)
                continue

            expected = last_by_device.get(device_id, checkpoint_sequence) + 1
            if sequence != expected:
                raise ExchangeError(
                    f"Локальный журнал имеет разрыв последовательности: ожидалось {expected}, получено {sequence}."
                )

            remote.execute("BEGIN IMMEDIATE")
            try:
                incremental_apply.apply_batch(remote, batch)
                remote.commit()
            except incremental_apply.ConflictError as exc:
                if remote.in_transaction:
                    remote.rollback()
                _record_publish_conflicts(cfg, batch, exc.conflicts)
                raise ExchangeError(
                    "Локальное изменение конфликтует с актуальной облачной записью. "
                    "Событие не опубликовано; конфликт сохранён в локальном журнале."
                ) from exc
            except BaseException:
                if remote.in_transaction:
                    remote.rollback()
                raise

            try:
                state = protocol.append_frame(
                    log_path,
                    password,
                    batch,
                    expected_file_hash=state.file_hash,
                )
            except protocol.ProtocolError as exc:
                raise ExchangeError(str(exc)) from exc
            # The append has been read back and authenticated before the local
            # journal is marked. A retry recognizes the same stable event ID.
            event_hashes[key] = digest
            last_by_device[device_id] = sequence
            appended += 1
            _mark_batch_published(cfg, batch, digest)

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        remaining = journal.pending_transactions(conn, limit=1)
        if not remaining:
            shared_hash, _ = snapshot.shared_fingerprint(conn)
            conn.execute(
                "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                "VALUES('last_shared_fingerprint',?)",
                (shared_hash,),
            )
            conn.commit()

    return {
        "device_id": device_id,
        "appended": appended,
        "covered_by_checkpoint": covered_by_checkpoint,
        "recovered_existing": recovered_existing,
        "file_hash": state.file_hash,
        "file_size": state.file_size,
        "frame_count": state.frame_count,
    }


def inspect_checkpoint(
    log_path: Path,
    password: str,
    destination: Path,
) -> snapshot.SnapshotInfo:
    """Decode and verify the shared checkpoint to a new disposable file."""
    try:
        state = protocol.read_log(log_path, password, include_frames=True)
    except protocol.ProtocolError as exc:
        raise ExchangeError(str(exc)) from exc
    checkpoint = _checkpoint_from_log(state)
    return _decode_checkpoint(checkpoint, destination)
