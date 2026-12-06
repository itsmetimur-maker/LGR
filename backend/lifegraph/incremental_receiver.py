"""Prepare remote changes in a disposable copy of the local database.

No function in this module writes to the live application database. A separate,
explicit commit step will be added after staging behavior is fully tested.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import incremental_apply
from . import incremental_engine
from . import incremental_journal as journal
from . import incremental_protocol as protocol
from . import incremental_snapshot as snapshot
from . import incremental_state
from . import incremental_schema as schema
from . import db
from . import incremental_identity as identity
from . import db
from . import incremental_identity as identity
from .config import Config
from .incremental_lock import locked_sync


class ReceiveError(ValueError):
    """Remote state cannot safely be prepared against the local database."""


@dataclass(frozen=True)
class ReceivePlan:
    staging_path: Path
    file_id: str
    file_hash: str
    frame_count: int
    applied_transactions: int
    base_shared_fingerprint: str
    shared_fingerprint: str
    row_counts: dict[str, int]


def _receipt(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM sync_v2_receipts WHERE key=?", (key,)
    ).fetchone()
    return str(row[0]) if row else None


@locked_sync
def register_device(
    cfg: Config,
    log_path: Path,
    password: str,
) -> dict[str, Any]:
    """Register or recover this device against the original shared checkpoint."""
    try:
        state = protocol.read_log(log_path, password, include_frames=True)
        checkpoint = incremental_engine._checkpoint_from_log(state)
        try:
            _, current_vector = incremental_engine._validated_event_index(state, checkpoint)
            reduced_state = incremental_state.reduce_frames(
                state.frames, file_id=state.file_id
            )
        except incremental_engine.ExchangeError:
            # Recover the narrow crash window where the checkpoint was written
            # but the very first DEVICE_REGISTER frame was not.
            if state.frame_count != 1:
                raise
            current_vector = dict(checkpoint["vector"])
            reduced_state = None
    except (protocol.ProtocolError, incremental_engine.ExchangeError) as exc:
        raise ReceiveError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        device_id = identity.ensure_identity(cfg, conn)
        journal.install_tracking(conn)
        existing_file = _receipt(conn, "file_id")
        existing_checkpoint = _receipt(conn, "checkpoint_shared_fingerprint")
        existing_device = _receipt(conn, "registered_device_id")
        device_state = (
            reduced_state.devices.get(device_id) if reduced_state is not None else None
        )

        if device_state is not None:
            if device_state.retired:
                raise ReceiveError("Локальное устройство отключено в облачном журнале.")
            receipts_match = (
                existing_file == state.file_id
                and existing_checkpoint == checkpoint["shared_fingerprint"]
                and existing_device == device_id
            )
            if not receipts_match:
                if any((existing_file, existing_checkpoint, existing_device)):
                    raise ReceiveError("Локальные квитанции регистрации противоречат облачному журналу.")
                local_hash, local_counts = snapshot.shared_fingerprint(conn)
                if (
                    local_hash != checkpoint["shared_fingerprint"]
                    or local_counts != checkpoint["row_counts"]
                ):
                    raise ReceiveError(
                        "Не удалось восстановить регистрацию: локальные данные уже отличаются от исходной контрольной точки."
                    )
                conn.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('file_id',?)",
                    (state.file_id,),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('checkpoint_shared_fingerprint',?)",
                    (checkpoint["shared_fingerprint"],),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('registered_device_id',?)",
                    (device_id,),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('last_shared_fingerprint',?)",
                    (checkpoint["shared_fingerprint"],),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('last_ack_vector',?)",
                    (json.dumps(checkpoint["vector"], sort_keys=True),),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                    "VALUES('last_ack_shared_fingerprint',?)",
                    (checkpoint["shared_fingerprint"],),
                )
                conn.commit()
            return {
                "device_id": device_id,
                "file_id": state.file_id,
                "checkpoint_shared_fingerprint": checkpoint["shared_fingerprint"],
                "local_row_counts": None,
                "already_registered": True,
            }

        if any((existing_file, existing_checkpoint, existing_device)) and (
            existing_file != state.file_id
            or existing_checkpoint != checkpoint["shared_fingerprint"]
            or existing_device != device_id
        ):
            raise ReceiveError("Устройство уже связано с другим облачным журналом.")

        local_hash, local_counts = snapshot.shared_fingerprint(conn)
        if (
            local_hash != checkpoint["shared_fingerprint"]
            or local_counts != checkpoint["row_counts"]
        ):
            raise ReceiveError(
                "Локальная общая база не совпадает с контрольной точкой. "
                "Автоматическая регистрация без сопоставления данных запрещена."
            )

        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('file_id',?)",
            (state.file_id,),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
            "VALUES('checkpoint_shared_fingerprint',?)",
            (checkpoint["shared_fingerprint"],),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('registered_device_id',?)",
            (device_id,),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
            "VALUES('last_shared_fingerprint',?)",
            (checkpoint["shared_fingerprint"],),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
            "VALUES('last_ack_vector',?)",
            (json.dumps(checkpoint["vector"], sort_keys=True),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
            "VALUES('last_ack_shared_fingerprint',?)",
            (checkpoint["shared_fingerprint"],),
        )
        conn.commit()

    registration = {
        "type": "DEVICE_REGISTER",
        "device_id": device_id,
        "registered_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "checkpoint_file_id": state.file_id,
        "checkpoint_shared_fingerprint": checkpoint["shared_fingerprint"],
        "base_vector": checkpoint["vector"],
    }
    try:
        base_state = reduced_state or incremental_state.reduce_frame(None, checkpoint)
        incremental_state.reduce_frame(base_state, registration)
    except incremental_state.StateError as exc:
        raise ReceiveError(str(exc)) from exc
    try:
        state = protocol.append_frame(
            log_path,
            password,
            registration,
            expected_file_hash=state.file_hash,
        )
    except protocol.ProtocolError as exc:
        raise ReceiveError(str(exc)) from exc

    return {
        "device_id": device_id,
        "file_id": state.file_id,
        "checkpoint_shared_fingerprint": checkpoint["shared_fingerprint"],
        "local_row_counts": local_counts,
        "already_registered": False,
    }


@locked_sync
def prepare_receive(
    cfg: Config,
    log_path: Path,
    password: str,
    staging_path: Path,
) -> ReceivePlan:
    """Apply verified remote transactions to a full disposable copy of local DB."""
    log_path = Path(log_path)
    staging_path = Path(staging_path)
    if staging_path.exists():
        raise ReceiveError("Файл временной базы уже существует; перезапись запрещена.")

    try:
        state = protocol.read_log(log_path, password, include_frames=True)
        checkpoint = incremental_engine._checkpoint_from_log(state)
    except (protocol.ProtocolError, incremental_engine.ExchangeError) as exc:
        raise ReceiveError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as local:
        local.row_factory = sqlite3.Row
        file_id = _receipt(local, "file_id")
        checkpoint_hash = _receipt(local, "checkpoint_shared_fingerprint")
        device_id = _receipt(local, "registered_device_id")
        if (
            file_id != state.file_id
            or checkpoint_hash != checkpoint["shared_fingerprint"]
            or not device_id
        ):
            raise ReceiveError("Устройство не зарегистрировано в этой контрольной точке.")

        local_schema = schema.schema_fingerprint(local)
        local_version = int(local.execute("PRAGMA user_version").fetchone()[0])
        base_shared_fingerprint, _ = snapshot.shared_fingerprint(local)
        if (
            local_schema != checkpoint["schema_fingerprint"]
            or local_version != checkpoint["schema_version"]
        ):
            raise ReceiveError("Версия или структура локальной общей базы отличается от облачной.")

    # Validate the frame sequence before touching even the staging database.
    try:
        event_hashes, _ = incremental_engine._validated_event_index(state, checkpoint)
    except incremental_engine.ExchangeError as exc:
        raise ReceiveError(str(exc)) from exc

    staging_path.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(cfg.db_path, timeout=10)
    target = sqlite3.connect(staging_path, timeout=10)
    target.row_factory = sqlite3.Row
    applied = 0
    active_batch: dict[str, Any] | None = None
    try:
        source.backup(target)
        target.execute("PRAGMA foreign_keys=ON")
        target.execute("BEGIN IMMEDIATE")
        for frame in state.frames[1:]:
            if frame.get("type") != "EVENT_BATCH":
                continue
            active_batch = frame
            # Verify each event's canonical hash again at the application boundary.
            key = (str(frame["device_id"]), int(frame["sequence"]))
            if key not in event_hashes:
                raise ReceiveError("Транзакция отсутствует в проверенном индексе журнала.")
            if incremental_apply.apply_batch(target, frame):
                applied += 1
        target.commit()

        integrity = str(target.execute("PRAGMA integrity_check").fetchone()[0])
        if integrity.lower() != "ok":
            raise ReceiveError("Временная база не прошла SQLite integrity_check.")
        violations = target.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise ReceiveError("Временная база содержит нарушения внешних ключей.")
        final_hash, counts = snapshot.shared_fingerprint(target)
        return ReceivePlan(
            staging_path=staging_path,
            file_id=state.file_id,
            file_hash=state.file_hash,
            frame_count=state.frame_count,
            applied_transactions=applied,
            base_shared_fingerprint=base_shared_fingerprint,
            shared_fingerprint=final_hash,
            row_counts=counts,
        )
    except incremental_apply.ConflictError as exc:
        if target.in_transaction:
            target.rollback()
        target.close()
        source.close()
        staging_path.unlink(missing_ok=True)
        if active_batch is not None:
            _record_conflicts(cfg, active_batch, exc.conflicts)
        raise ReceiveError(str(exc)) from exc
    except BaseException:
        if target.in_transaction:
            target.rollback()
        target.close()
        source.close()
        staging_path.unlink(missing_ok=True)
        raise
    finally:
        try:
            target.close()
        except sqlite3.Error:
            pass
        source.close()




def _record_conflicts(
    cfg: Config,
    batch: dict[str, Any],
    conflicts: list[dict[str, Any]],
) -> int:
    """Persist conflict evidence locally without changing shared application rows."""
    created = dt.datetime.now(dt.timezone.utc).isoformat()
    device_id = str(batch["device_id"])
    sequence = int(batch["sequence"])
    transaction_id = str(batch["transaction_id"])
    saved = 0
    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        for conflict in conflicts:
            table = conflict.get("table")
            if not isinstance(table, str) or table not in schema.SHARED_TABLES:
                table = ""
            pk_json = json.dumps(conflict.get("pk"), ensure_ascii=False, sort_keys=True)
            values = (
                device_id, sequence, transaction_id, table, pk_json,
                json.dumps(conflict.get("local"), ensure_ascii=False, sort_keys=True),
                json.dumps(conflict.get("remote_before"), ensure_ascii=False, sort_keys=True),
                json.dumps(conflict.get("remote_after"), ensure_ascii=False, sort_keys=True),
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



def _sequence_values(conn: sqlite3.Connection) -> dict[str, int]:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
    ).fetchone()
    if not exists:
        return {}
    return {
        str(row["name"]): int(row["seq"])
        for row in conn.execute(
            "SELECT name,seq FROM sqlite_sequence WHERE name IN ("
            + ",".join("?" for _ in schema.SHARED_TABLES)
            + ")",
            tuple(sorted(schema.SHARED_TABLES)),
        ).fetchall()
    }


def _copy_shared_rows(
    destination: sqlite3.Connection,
    source: sqlite3.Connection,
) -> None:
    schema.assert_schema_classified(destination)
    schema.assert_schema_classified(source)
    before_sequences = _sequence_values(destination)
    source_sequences = _sequence_values(source)

    destination.execute("PRAGMA defer_foreign_keys=ON")
    for table in sorted(schema.SHARED_TABLES):
        destination.execute(f"DELETE FROM {schema.quote_identifier(table)}")

    for table in sorted(schema.SHARED_TABLES):
        columns = tuple(str(row["name"]) for row in schema.table_info(source, table))
        names = ",".join(schema.quote_identifier(name) for name in columns)
        placeholders = ",".join("?" for _ in columns)
        cursor = source.execute(
            f"SELECT {names} FROM {schema.quote_identifier(table)}"
        )
        insert_sql = (
            f"INSERT INTO {schema.quote_identifier(table)} ({names}) "
            f"VALUES ({placeholders})"
        )
        while True:
            rows = cursor.fetchmany(1000)
            if not rows:
                break
            destination.executemany(
                insert_sql,
                [tuple(row[name] for name in columns) for row in rows],
            )

    if destination.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
    ).fetchone():
        for table in schema.SHARED_TABLES:
            candidates = [
                value for value in (
                    before_sequences.get(table),
                    source_sequences.get(table),
                ) if value is not None
            ]
            if not candidates:
                continue
            destination.execute(
                "DELETE FROM sqlite_sequence WHERE name=?", (table,)
            )
            destination.execute(
                "INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)",
                (table, max(candidates)),
            )


@locked_sync
def commit_receive(
    cfg: Config,
    plan: ReceivePlan,
    log_path: Path,
    password: str,
) -> dict[str, Any]:
    """Atomically promote a prepared shared projection while preserving local tables."""
    staging_path = Path(plan.staging_path)
    if not staging_path.is_file():
        raise ReceiveError("Подготовленная временная база не найдена.")

    try:
        log_state = protocol.read_log(log_path, password, include_frames=True)
        checkpoint = incremental_engine._checkpoint_from_log(log_state)
        event_hashes, _ = incremental_engine._validated_event_index(log_state, checkpoint)
    except (protocol.ProtocolError, incremental_engine.ExchangeError) as exc:
        raise ReceiveError(str(exc)) from exc

    if (
        log_state.file_id != plan.file_id
        or log_state.file_hash != plan.file_hash
        or log_state.frame_count != plan.frame_count
    ):
        raise ReceiveError("Облачный файл изменился после подготовки приёма.")

    stage = sqlite3.connect(staging_path, timeout=10)
    stage.row_factory = sqlite3.Row
    try:
        stage.execute("PRAGMA foreign_keys=ON")
        staged_hash, staged_counts = snapshot.shared_fingerprint(stage)
        if (
            staged_hash != plan.shared_fingerprint
            or staged_counts != plan.row_counts
        ):
            raise ReceiveError("Временная база изменилась после подготовки приёма.")

        # Every event in the cloud log must have a matching durable receipt
        # in the staged DB before any live data can be changed.
        for (device_id, sequence), digest in event_hashes.items():
            receipt = stage.execute(
                "SELECT event_hash FROM sync_v2_applied WHERE device_id=? AND sequence=?",
                (device_id, sequence),
            ).fetchone()
            if receipt is None or str(receipt["event_hash"]) != digest:
                raise ReceiveError("Во временной базе отсутствует подтверждение применённой транзакции.")

        with db.reader(cfg) as live:
            current_hash, _ = snapshot.shared_fingerprint(live)
            already_committed = (
                _receipt(live, "last_file_hash") == plan.file_hash
                and current_hash == plan.shared_fingerprint
            )
            if already_committed:
                return {
                    "already_committed": True,
                    "applied_transactions": 0,
                    "shared_fingerprint": current_hash,
                }
            if current_hash != plan.base_shared_fingerprint:
                raise ReceiveError(
                    "Локальные общие данные изменились после подготовки. "
                    "Повторите подготовку; текущая база не изменена."
                )

        if plan.base_shared_fingerprint != plan.shared_fingerprint:
            db.backup(cfg, reason="before-incremental-receive")

        with db.session(cfg) as live:
            with journal.suppress_events(live):
                _copy_shared_rows(live, stage)

                for (device_id, sequence), digest in event_hashes.items():
                    receipt = stage.execute(
                        "SELECT transaction_id,applied_utc,event_hash "
                        "FROM sync_v2_applied WHERE device_id=? AND sequence=?",
                        (device_id, sequence),
                    ).fetchone()
                    live.execute(
                        "INSERT OR IGNORE INTO sync_v2_applied"
                        "(device_id,sequence,transaction_id,event_hash,applied_utc) "
                        "VALUES(?,?,?,?,?)",
                        (
                            device_id,
                            sequence,
                            receipt["transaction_id"],
                            digest,
                            receipt["applied_utc"],
                        ),
                    )

                live.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('last_file_hash',?)",
                    (plan.file_hash,),
                )
                live.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('last_frame_count',?)",
                    (str(plan.frame_count),),
                )
                live.execute(
                    "INSERT OR REPLACE INTO sync_v2_receipts(key,value) VALUES('last_shared_fingerprint',?)",
                    (plan.shared_fingerprint,),
                )
                final_hash, final_counts = snapshot.shared_fingerprint(live)
                if (
                    final_hash != plan.shared_fingerprint
                    or final_counts != plan.row_counts
                ):
                    raise ReceiveError("Итоговая локальная общая база не совпала с подготовленной.")
                violations = live.execute("PRAGMA foreign_key_check").fetchall()
                if violations:
                    raise ReceiveError("После применения обнаружены нарушения внешних ключей.")

        return {
            "already_committed": False,
            "applied_transactions": plan.applied_transactions,
            "shared_fingerprint": plan.shared_fingerprint,
            "row_counts": plan.row_counts,
        }
    finally:
        stage.close()



@locked_sync
def acknowledge_receive(
    cfg: Config,
    log_path: Path,
    password: str,
) -> dict[str, Any]:
    """Append a durable ACK only after the local shared state is fully applied."""
    try:
        state = protocol.read_log(log_path, password, include_frames=True)
        checkpoint = incremental_engine._checkpoint_from_log(state)
        event_hashes, vector = incremental_engine._validated_event_index(state, checkpoint)
    except (protocol.ProtocolError, incremental_engine.ExchangeError) as exc:
        raise ReceiveError(str(exc)) from exc

    with db.reader(cfg) as conn:
        device_row = conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()
        if device_row is None or not device_row["value"]:
            raise ReceiveError("Локальное устройство не зарегистрировано.")
        device_id = str(device_row["value"])
        if (
            _receipt(conn, "file_id") != state.file_id
            or _receipt(conn, "checkpoint_shared_fingerprint")
            != checkpoint["shared_fingerprint"]
        ):
            raise ReceiveError("Локальное устройство зарегистрировано в другом журнале.")
        local_hash, _ = snapshot.shared_fingerprint(conn)
        expected_hash = _receipt(conn, "last_shared_fingerprint")
        if expected_hash is None:
            # The initial checkpoint itself is a valid acknowledged state.
            expected_hash = checkpoint["shared_fingerprint"]
        if local_hash != expected_hash:
            raise ReceiveError("Локальная общая база изменилась после последнего применения; ACK запрещён.")

        if journal.pending_transactions(conn, limit=1):
            raise ReceiveError(
                "ACK запрещён: в локальной базе появились неопубликованные изменения. "
                "Сначала отправьте их и повторите обмен."
            )
        for (remote_device, sequence), digest in event_hashes.items():
            receipt = conn.execute(
                "SELECT event_hash FROM sync_v2_applied WHERE device_id=? AND sequence=?",
                (remote_device, sequence),
            ).fetchone()
            if receipt is None or str(receipt["event_hash"]) != digest:
                raise ReceiveError(
                    "Нельзя подтвердить журнал: не все удалённые транзакции применены."
                )

    ack_vector = {key: int(value) for key, value in sorted(vector.items())}
    reduced = incremental_state.reduce_frames(state.frames, file_id=state.file_id)
    device_state = reduced.devices.get(device_id)
    if device_state is None or device_state.retired:
        raise ReceiveError("Локальное устройство не зарегистрировано или отключено.")
    if reduced.ack_vectors.get(device_id, {}) == ack_vector:
        with sqlite3.connect(cfg.db_path, timeout=10) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                "VALUES('last_ack_file_hash',?)",
                (state.file_hash,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                "VALUES('last_ack_vector',?)",
                (json.dumps(ack_vector, sort_keys=True),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
                "VALUES('last_ack_shared_fingerprint',?)",
                (local_hash,),
            )
            conn.commit()
        return {
            "appended": False,
            "device_id": device_id,
            "vector": ack_vector,
            "file_hash": state.file_hash,
        }

    ack = {
        "type": "ACK",
        "device_id": device_id,
        "vector": ack_vector,
        "shared_fingerprint": local_hash,
        "observed_file_hash": state.file_hash,
    }
    try:
        updated = protocol.append_frame(
            log_path,
            password,
            ack,
            expected_file_hash=state.file_hash,
        )
    except protocol.ProtocolError as exc:
        raise ReceiveError(str(exc)) from exc

    with sqlite3.connect(cfg.db_path, timeout=10) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
            "VALUES('last_ack_file_hash',?)",
            (updated.file_hash,),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
            "VALUES('last_ack_vector',?)",
            (json.dumps(ack_vector, sort_keys=True),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO sync_v2_receipts(key,value) "
            "VALUES('last_ack_shared_fingerprint',?)",
            (local_hash,),
        )
        conn.commit()

    return {
        "appended": True,
        "device_id": device_id,
        "vector": ack_vector,
        "file_hash": updated.file_hash,
        "frame_count": updated.frame_count,
    }
