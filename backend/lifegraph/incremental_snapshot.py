"""Creation and verification of shared-only SQLite checkpoints."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import incremental_schema as schema


class SnapshotError(ValueError):
    """A shared checkpoint cannot be created or verified safely."""


@dataclass(frozen=True)
class SnapshotInfo:
    schema_version: int
    schema_fingerprint: str
    shared_fingerprint: str
    row_counts: dict[str, int]
    file_size: int


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise SnapshotError("Общая база содержит неподдерживаемые значения.") from exc


def shared_fingerprint(conn: sqlite3.Connection) -> tuple[str, dict[str, int]]:
    """Hash shared schema, rows in primary-key order, and shared AUTOINCREMENT cursors."""
    tables = schema.assert_schema_classified(conn)
    digest = hashlib.sha256()
    schema_hash = schema.schema_fingerprint(conn)
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    digest.update(_canonical({"schema": schema_hash, "user_version": version}))
    row_counts: dict[str, int] = {}

    for table in tables:
        keys = schema.primary_key_columns(conn, table)
        order_by = ",".join(schema.quote_identifier(name) for name in keys)
        cursor = conn.execute(
            f"SELECT * FROM {schema.quote_identifier(table)} ORDER BY {order_by}"
        )
        count = 0
        digest.update(table.encode("utf-8") + b"\0")
        for row in cursor:
            raw = _canonical(dict(row))
            digest.update(len(raw).to_bytes(8, "big"))
            digest.update(raw)
            count += 1
        row_counts[table] = count
        digest.update(count.to_bytes(8, "big"))

    has_sequence = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
    ).fetchone()
    if has_sequence:
        placeholders = ",".join("?" for _ in tables)
        sequences = conn.execute(
            f"SELECT name,seq FROM sqlite_sequence WHERE name IN ({placeholders}) ORDER BY name",
            tables,
        ).fetchall()
        digest.update(_canonical([[str(row[0]), int(row[1])] for row in sequences]))

    return digest.hexdigest(), row_counts



def replace_shared_rows(
    destination: sqlite3.Connection,
    source: sqlite3.Connection,
) -> None:
    """Replace only shared rows, preserving local tables and AUTOINCREMENT high-watermarks."""
    schema.assert_schema_classified(destination)
    schema.assert_schema_classified(source)

    def sequence_values(conn: sqlite3.Connection) -> dict[str, int]:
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

    before_sequences = sequence_values(destination)
    source_sequences = sequence_values(source)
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

    has_sequence = destination.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
    ).fetchone()
    if has_sequence:
        # Shared AUTOINCREMENT state is part of the shared fingerprint. It must
        # match the source checkpoint exactly; retaining a higher destination
        # watermark would make an otherwise successful receive diverge from
        # the checkpoint and could cause later ACK/compaction failures.
        for table in schema.SHARED_TABLES:
            destination.execute("DELETE FROM sqlite_sequence WHERE name=?", (table,))
            source_sequence = source_sequences.get(table)
            if source_sequence is not None:
                destination.execute(
                    "INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)",
                    (table, source_sequence),
                )


def _drop_local_content(conn: sqlite3.Connection) -> None:
    triggers = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' "
        "AND (name LIKE 'lgr_sync_%' OR name LIKE 'sync_v2_%')"
    ).fetchall()
    for row in triggers:
        name = str(row[0]).replace('"', '""')
        conn.execute(f'DROP TRIGGER IF EXISTS "{name}"')

    # Child tables are dropped before their parents. These are local-only
    # tables; their rows are deliberately not copied to the checkpoint.
    drop_order = (
        "kb_source_metadata",
        "kb_chunks",
        "kb_docs",
        "ai_embeddings",
        "ai_suggestions",
        "ai_messages",
        "ai_summaries",
        "ai_queue",
        "change_log",
        "sync_v2_changes",
        "sync_v2_applied",
        "sync_v2_conflicts",
        "sync_v2_receipts",
        "sync_v2_transactions",
        "sync_v2_meta",
        "sync_local_meta",
        "sync_events",
        "sync_applied",
    )
    for table in drop_order:
        conn.execute(f"DROP TABLE IF EXISTS {schema.quote_identifier(table)}")


def _verify_connection(conn: sqlite3.Connection) -> tuple[str, dict[str, int], str]:
    integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
    if integrity.lower() != "ok":
        raise SnapshotError("SQLite integrity_check не пройден: " + integrity)
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise SnapshotError("В общей контрольной точке обнаружены нарушения внешних ключей.")
    schema_hash = schema.schema_fingerprint(conn)
    shared_hash, counts = shared_fingerprint(conn)
    return schema_hash, counts, shared_hash


def inspect_shared_snapshot(path: Path) -> SnapshotInfo:
    path = Path(path)
    if not path.is_file():
        raise SnapshotError("Файл контрольной точки не найден.")
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        # A shared checkpoint must not contain any personal or protocol tables.
        present = schema.user_tables(conn)
        forbidden = present & (schema.LOCAL_ONLY_TABLES | schema.PROTOCOL_LOCAL_TABLES)
        if forbidden:
            raise SnapshotError(
                "Контрольная точка содержит локальные таблицы: " + ", ".join(sorted(forbidden))
            )
        triggers = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' "
            "AND (name LIKE 'lgr_sync_%' OR name LIKE 'sync_v2_%')"
        ).fetchall()
        if triggers:
            raise SnapshotError("Контрольная точка содержит локальные триггеры синхронизации.")
        schema_hash, counts, shared_hash = _verify_connection(conn)
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    except sqlite3.Error as exc:
        raise SnapshotError("Не удалось проверить контрольную точку SQLite.") from exc
    finally:
        conn.close()
    return SnapshotInfo(
        schema_version=version,
        schema_fingerprint=schema_hash,
        shared_fingerprint=shared_hash,
        row_counts=counts,
        file_size=path.stat().st_size,
    )


def build_shared_snapshot(source_path: Path, destination_path: Path) -> SnapshotInfo:
    """Create a verified local-only-free snapshot without changing the source DB."""
    source_path = Path(source_path)
    destination_path = Path(destination_path)
    if not source_path.is_file():
        raise SnapshotError("Исходная локальная база не найдена.")
    if source_path.resolve() == destination_path.resolve():
        raise SnapshotError("Нельзя заменять исходную базу контрольной точкой.")
    if destination_path.exists():
        raise SnapshotError("Файл назначения уже существует; перезапись запрещена.")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination_path.with_name(
        destination_path.name + ".tmp-" + uuid.uuid4().hex
    )
    source = None
    target = None
    try:
        source = sqlite3.connect(source_path, timeout=10)
        target = sqlite3.connect(temporary, timeout=10, isolation_level=None)
        target.row_factory = sqlite3.Row
        source.backup(target)
        target.execute("PRAGMA foreign_keys=OFF")
        _drop_local_content(target)
        target.execute("PRAGMA foreign_keys=ON")
        target.execute("PRAGMA journal_mode=DELETE")
        _verify_connection(target)
        target.execute("VACUUM")
        target.close()
        target = None
        source.close()
        source = None
        if destination_path.exists():
            raise SnapshotError("Файл назначения появился во время создания; замена запрещена.")
        os.rename(temporary, destination_path)
        return inspect_shared_snapshot(destination_path)
    except (SnapshotError, schema.SchemaClassificationError):
        raise
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise SnapshotError("Не удалось создать общую контрольную точку.") from exc
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
