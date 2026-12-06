"""Three-way row merge for first registration and recovery of a stale device."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import incremental_schema as schema
from . import incremental_snapshot as snapshot


class MergeError(ValueError):
    """The three database versions cannot be merged safely."""


class MergeConflictError(MergeError):
    """At least one row changed differently on both sides."""

    def __init__(self, conflicts: list[dict[str, Any]]):
        super().__init__("Обнаружены конфликтующие изменения общей базы.")
        self.conflicts = conflicts


@dataclass(frozen=True)
class MergeResult:
    snapshot: snapshot.SnapshotInfo
    local_change_count: int
    remote_change_count: int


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
        raise MergeError("База содержит неподдерживаемые значения строк.") from exc


def _row_map(
    conn: sqlite3.Connection,
    table: str,
    pk_columns: tuple[str, ...],
) -> dict[tuple[Any, ...], dict[str, Any]]:
    result: dict[tuple[Any, ...], dict[str, Any]] = {}
    cursor = conn.execute(f"SELECT * FROM {schema.quote_identifier(table)}")
    for item in cursor:
        row = dict(item)
        _canonical(row)
        key = tuple(row[column] for column in pk_columns)
        if key in result:
            raise MergeError(f"В таблице {table} обнаружен повторный первичный ключ.")
        result[key] = row
    return result


def _where_key(key: tuple[Any, ...], columns: tuple[str, ...]) -> tuple[str, tuple[Any, ...]]:
    where = " AND ".join(f"{schema.quote_identifier(name)} IS ?" for name in columns)
    return where, key


def _write_row(
    conn: sqlite3.Connection,
    table: str,
    key: tuple[Any, ...],
    pk_columns: tuple[str, ...],
    remote_row: dict[str, Any] | None,
    merged_row: dict[str, Any] | None,
) -> None:
    table_q = schema.quote_identifier(table)
    where, key_values = _where_key(key, pk_columns)
    if merged_row is None:
        conn.execute(f"DELETE FROM {table_q} WHERE {where}", key_values)
        return
    if remote_row is None:
        columns = tuple(merged_row)
        names = ",".join(schema.quote_identifier(name) for name in columns)
        placeholders = ",".join("?" for _ in columns)
        conn.execute(
            f"INSERT INTO {table_q} ({names}) VALUES ({placeholders})",
            tuple(merged_row[name] for name in columns),
        )
        return
    columns = tuple(merged_row)
    assignments = ",".join(f"{schema.quote_identifier(name)}=?" for name in columns)
    conn.execute(
        f"UPDATE {table_q} SET {assignments} WHERE {where}",
        tuple(merged_row[name] for name in columns) + key_values,
    )


def merge_shared_databases(
    base_path: Path,
    local_path: Path,
    remote_path: Path,
    destination_path: Path,
) -> MergeResult:
    """Merge local and remote changes made since the same shared baseline.

    The output is a shared-only database copied from the remote side and updated
    with non-conflicting local row changes. Inputs are opened read-only in
    practice and are never modified.
    """
    base_path, local_path = Path(base_path), Path(local_path)
    remote_path, destination_path = Path(remote_path), Path(destination_path)
    for path in (base_path, local_path, remote_path):
        if not path.is_file():
            raise MergeError(f"Не найден файл базы для трёхстороннего объединения: {path.name}")
    if destination_path.exists():
        raise MergeError("Файл результата уже существует; перезапись запрещена.")
    if destination_path.resolve() in {
        base_path.resolve(), local_path.resolve(), remote_path.resolve()
    }:
        raise MergeError("Результат не может заменять одну из исходных баз.")

    base_info = snapshot.inspect_shared_snapshot(base_path)
    remote_info = snapshot.inspect_shared_snapshot(remote_path)
    base = local = remote = target = None
    temporary = destination_path.with_name(
        destination_path.name + ".tmp-" + uuid.uuid4().hex
    )
    local_changes = 0
    remote_changes = 0
    conflicts: list[dict[str, Any]] = []

    try:
        base = sqlite3.connect(base_path, timeout=10)
        local = sqlite3.connect(local_path, timeout=10)
        remote = sqlite3.connect(remote_path, timeout=10)
        for conn in (base, local, remote):
            conn.row_factory = sqlite3.Row

        base_schema = schema.schema_fingerprint(base)
        local_schema = schema.schema_fingerprint(local)
        remote_schema = schema.schema_fingerprint(remote)
        versions = [
            int(conn.execute("PRAGMA user_version").fetchone()[0])
            for conn in (base, local, remote)
        ]
        if len(set(versions)) != 1 or len({base_schema, local_schema, remote_schema}) != 1:
            raise MergeError("Схемы трёх баз различаются; сначала требуется согласовать версии LifeGraph.")

        destination_path.parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(temporary, timeout=10, isolation_level=None)
        target.row_factory = sqlite3.Row
        remote.backup(target)
        target.execute("PRAGMA foreign_keys=OFF")
        target.execute("BEGIN IMMEDIATE")

        tables = schema.assert_schema_classified(local)
        for table in tables:
            pk = schema.primary_key_columns(local, table)
            base_rows = _row_map(base, table, pk)
            local_rows = _row_map(local, table, pk)
            remote_rows = _row_map(remote, table, pk)
            all_keys = set(base_rows) | set(local_rows) | set(remote_rows)

            for key in sorted(all_keys, key=lambda item: _canonical(list(item))):
                base_row = base_rows.get(key)
                local_row = local_rows.get(key)
                remote_row = remote_rows.get(key)

                if local_row == base_row:
                    merged_row = remote_row
                elif remote_row == base_row:
                    merged_row = local_row
                elif local_row == remote_row:
                    merged_row = local_row
                else:
                    if len(conflicts) < 1000:
                        conflicts.append({
                            "table": table,
                            "pk": dict(zip(pk, key)),
                            "base": base_row,
                            "local": local_row,
                            "remote": remote_row,
                        })
                    continue

                if remote_row != base_row:
                    remote_changes += 1
                if merged_row != remote_row:
                    local_changes += 1
                    _write_row(target, table, key, pk, remote_row, merged_row)

        if conflicts:
            target.rollback()
            raise MergeConflictError(conflicts)
        target.commit()
        target.execute("PRAGMA foreign_keys=ON")
        violations = target.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise MergeConflictError([{
                "reason": "foreign_key_check",
                "violations": [tuple(row) for row in violations[:1000]],
            }])
        integrity = str(target.execute("PRAGMA integrity_check").fetchone()[0])
        if integrity.lower() != "ok":
            raise MergeError("SQLite integrity_check не пройден: " + integrity)
        target.execute("PRAGMA journal_mode=DELETE")
        target.execute("VACUUM")
        target.close()
        target = None
        base.close()
        base = None
        local.close()
        local = None
        remote.close()
        remote = None

        if destination_path.exists():
            raise MergeError("Файл результата появился во время объединения; перезапись запрещена.")
        os.rename(temporary, destination_path)
        info = snapshot.inspect_shared_snapshot(destination_path)
        return MergeResult(info, local_changes, remote_changes)

    except (MergeError, snapshot.SnapshotError, schema.SchemaClassificationError):
        raise
    except sqlite3.IntegrityError as exc:
        raise MergeConflictError([{"reason": "constraint", "message": str(exc)}]) from exc
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise MergeError("Не удалось выполнить трёхстороннее объединение.") from exc
    finally:
        for conn in (target, base, local, remote):
            if conn is not None:
                conn.close()
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
