"""Explicit classification of SQLite tables for the new sync protocol.

Unknown tables fail closed. A new migration must deliberately classify every
created table as shared, local-only, or protocol-local before sync can run.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3


class SchemaClassificationError(ValueError):
    """The database schema is not safe for row-level synchronization."""


SHARED_TABLES = frozenset({
    "nodes",
    "edges",
    "checks",
    "metric_values",
    "journal",
    "reviews",
    "change_log",
    "settings",
    "journal_nodes",
    "discoveries",
    "discovery_nodes",
    "inbox",
    "inbox_nodes",
    "finance_accounts",
    "finance_categories",
    "finance_operations",
    "finance_import_rows",
    "finance_reconciliations",
    "finance_budgets",
})

LOCAL_ONLY_TABLES = frozenset({
    "ai_messages",
    "ai_summaries",
    "ai_embeddings",
    "ai_queue",
    "ai_suggestions",
    "kb_docs",
    "kb_chunks",
    "kb_source_metadata",
    # Local-only remnants from the retired incremental-sync prototype.
    "sync_local_meta",
    "sync_events",
    "sync_applied",
})

PROTOCOL_LOCAL_TABLES = frozenset({
    "sync_v2_meta",
    "sync_v2_transactions",
    "sync_v2_changes",
    "sync_v2_applied",
    "sync_v2_conflicts",
    "sync_v2_receipts",
})

ALL_CLASSIFIED_TABLES = SHARED_TABLES | LOCAL_ONLY_TABLES | PROTOCOL_LOCAL_TABLES


def quote_identifier(value: str) -> str:
    """Quote an SQLite identifier obtained from schema metadata."""
    if not isinstance(value, str) or not value:
        raise SchemaClassificationError("Пустое имя таблицы или столбца.")
    return '"' + value.replace('"', '""') + '"'


def user_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def table_info(conn: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    return conn.execute(f"PRAGMA table_info({quote_identifier(table)})").fetchall()


def primary_key_columns(conn: sqlite3.Connection, table: str) -> tuple[str, ...]:
    info = table_info(conn, table)
    keyed = sorted((int(row["pk"]), str(row["name"])) for row in info if int(row["pk"]) > 0)
    return tuple(name for _, name in keyed)


def assert_schema_classified(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Validate classification, keys, supported columns and shared FK boundaries."""
    actual = user_tables(conn)
    unknown = actual - ALL_CLASSIFIED_TABLES
    missing = SHARED_TABLES - actual
    if unknown:
        raise SchemaClassificationError(
            "Новые таблицы не классифицированы для синхронизации: " + ", ".join(sorted(unknown))
        )
    if missing:
        raise SchemaClassificationError(
            "В базе отсутствуют обязательные общие таблицы: " + ", ".join(sorted(missing))
        )

    for table in sorted(SHARED_TABLES):
        info = table_info(conn, table)
        if not info:
            raise SchemaClassificationError(f"Не удалось прочитать структуру таблицы {table}.")
        if not primary_key_columns(conn, table):
            raise SchemaClassificationError(
                f"Общая таблица {table} не имеет первичного ключа."
            )
        for column in info:
            declared_type = str(column["type"] or "").strip().upper()
            if "BLOB" in declared_type:
                raise SchemaClassificationError(
                    f"Общая таблица {table} содержит неподдерживаемый BLOB-столбец {column['name']}."
                )
        for foreign_key in conn.execute(
            f"PRAGMA foreign_key_list({quote_identifier(table)})"
        ).fetchall():
            target = str(foreign_key["table"])
            if target not in SHARED_TABLES:
                raise SchemaClassificationError(
                    f"Общая таблица {table} ссылается на локальную или неизвестную таблицу {target}."
                )

    return tuple(sorted(SHARED_TABLES))


def schema_fingerprint(conn: sqlite3.Connection) -> str:
    """Fingerprint shared DDL, including explicit indexes and table constraints."""
    tables = assert_schema_classified(conn)
    placeholders = ",".join("?" for _ in tables)
    rows = conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        f"WHERE type IN ('table','index') AND tbl_name IN ({placeholders}) "
        "AND sql IS NOT NULL ORDER BY type, name",
        tables,
    ).fetchall()
    canonical = [
        [str(row["type"]), str(row["name"]), str(row["tbl_name"]), str(row["sql"])]
        for row in rows
    ]
    raw = json.dumps(canonical, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
