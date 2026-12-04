"""Read-only, cross-checked comparison of two encrypted LifeGraph sync snapshots.

The utility decrypts both snapshots into a temporary directory. It never writes
to either .lgrsync file or to the live LifeGraph database. The report contains
record keys and changed column names, never cell values.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import getpass
import hashlib
import json
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from lifegraph import cloud_sync as sync  # noqa: E402


def sql_name(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def safe_value(value):
    if isinstance(value, bytes):
        return {"bytes_base64": base64.b64encode(value).decode("ascii")}
    return value


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_tables(conn):
    names = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )]
    result = {}
    for table in names:
        info = list(conn.execute("PRAGMA table_info(" + sql_name(table) + ")"))
        columns = [row[1] for row in info]
        primary_key = [row[1] for row in sorted((row for row in info if row[5]), key=lambda row: row[5])]
        result[table] = {"columns": columns, "primary_key": primary_key}
    return result


def table_rows(conn, table, columns):
    selected = ", ".join(sql_name(column) for column in columns)
    return list(conn.execute("SELECT " + selected + " FROM " + sql_name(table)))


def integrity_report(conn):
    fk_errors = [
        {"table": row[0], "rowid": row[1], "parent_table": row[2], "foreign_key_index": row[3]}
        for row in conn.execute("PRAGMA foreign_key_check")
    ]
    finance_import_orphans = 0
    table_names = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    if {"finance_import_rows", "finance_operations"} <= table_names:
        finance_import_orphans = conn.execute(
            """
            SELECT COUNT(*)
            FROM finance_import_rows AS imported
            WHERE imported.operation_id IS NOT NULL
              AND trim(imported.operation_id) <> ''
              AND NOT EXISTS (
                  SELECT 1 FROM finance_operations AS operation
                  WHERE operation.id = imported.operation_id
              )
            """
        ).fetchone()[0]
    return {
        "foreign_key_violations": fk_errors,
        "foreign_key_violation_count": len(fk_errors),
        # operation_id is intentionally not declared as a SQL foreign key in
        # the import table, so report its orphan count separately.
        "finance_import_rows_without_operation": finance_import_orphans,
    }


def compare_databases(main_path: Path, conflict_path: Path, main_name: str, conflict_name: str):
    report = {
        "main_file": main_name,
        "conflict_file": conflict_name,
        "tables": [],
        "integrity": {},
        "cross_check": {
            "meaning": "exact_only_* counts should match the row-multiset comparison used by LifeGraph",
            "all_exact_row_differences_reconciled": True,
        },
    }
    with contextlib.closing(sqlite3.connect(main_path)) as main, \
         contextlib.closing(sqlite3.connect(conflict_path)) as conflict:
        main_schema, conflict_schema = inspect_tables(main), inspect_tables(conflict)
        for table in sorted(set(main_schema) | set(conflict_schema)):
            item = {"table": table, "only_main": [], "only_conflict": [], "changed": []}
            if table not in main_schema or table not in conflict_schema:
                item["schema_status"] = "only_main" if table in main_schema else "only_conflict"
                report["tables"].append(item)
                continue

            main_def, conflict_def = main_schema[table], conflict_schema[table]
            main_cols, conflict_cols = main_def["columns"], conflict_def["columns"]
            main_pk, conflict_pk = main_def["primary_key"], conflict_def["primary_key"]
            item.update({
                "main_rows": main.execute("SELECT COUNT(*) FROM " + sql_name(table)).fetchone()[0],
                "conflict_rows": conflict.execute("SELECT COUNT(*) FROM " + sql_name(table)).fetchone()[0],
                "main_primary_key": main_pk,
                "conflict_primary_key": conflict_pk,
            })

            if main_cols != conflict_cols or main_pk != conflict_pk:
                item["schema_status"] = "different"
                item["main_columns"] = main_cols
                item["conflict_columns"] = conflict_cols
                report["tables"].append(item)
                report["cross_check"]["all_exact_row_differences_reconciled"] = False
                continue

            left_rows = table_rows(main, table, main_cols)
            right_rows = table_rows(conflict, table, conflict_cols)

            # This exact-row multiset comparison reproduces the algorithm used
            # by database_difference_summary() in the LifeGraph exchange guard.
            left_exact = Counter(tuple(row) for row in left_rows)
            right_exact = Counter(tuple(row) for row in right_rows)
            item["exact_only_main"] = sum((left_exact - right_exact).values())
            item["exact_only_conflict"] = sum((right_exact - left_exact).values())
            item["row_count_delta_conflict_minus_main"] = len(right_rows) - len(left_rows)

            if main_pk:
                positions = [main_cols.index(column) for column in main_pk]

                def keyed(rows):
                    result = {}
                    for row in rows:
                        key = tuple(row[position] for position in positions)
                        if key in result:
                            raise ValueError(f"Повторный первичный ключ в таблице {table}.")
                        result[key] = row
                    return result

                left, right = keyed(left_rows), keyed(right_rows)
                item["only_main"] = [
                    [safe_value(value) for value in key]
                    for key in sorted(set(left) - set(right), key=repr)
                ]
                item["only_conflict"] = [
                    [safe_value(value) for value in key]
                    for key in sorted(set(right) - set(left), key=repr)
                ]
                for key in sorted(set(left) & set(right), key=repr):
                    changed_columns = [
                        column for column, a, b in zip(main_cols, left[key], right[key])
                        if a != b
                    ]
                    if changed_columns:
                        item["changed"].append({
                            "key": [safe_value(value) for value in key],
                            "columns": changed_columns,
                        })
                item["primary_key_only_main_count"] = len(left) - len(set(left) & set(right))
                item["primary_key_only_conflict_count"] = len(right) - len(set(left) & set(right))
            else:
                item["unkeyed_rows_only_main"] = item["exact_only_main"]
                item["unkeyed_rows_only_conflict"] = item["exact_only_conflict"]

            # Exact row differences must include key-only and changed-key rows;
            # if not, retain the inconsistency visibly rather than hiding it.
            if main_pk:
                expected_main = item["primary_key_only_main_count"] + len(item["changed"])
                expected_conflict = item["primary_key_only_conflict_count"] + len(item["changed"])
                if (item["exact_only_main"] != expected_main
                        or item["exact_only_conflict"] != expected_conflict):
                    report["cross_check"]["all_exact_row_differences_reconciled"] = False
                    item["cross_check_warning"] = (
                        "Exact-row counts do not equal primary-key-only rows plus changed shared records."
                    )

            if (item["exact_only_main"] or item["exact_only_conflict"] or item["changed"]
                    or item.get("schema_status")):
                report["tables"].append(item)

        report["integrity"] = {
            "main": integrity_report(main),
            "conflict": integrity_report(conflict),
        }
    return report



def finance_details(main_path: Path, conflict_path: Path):
    """Expose only finance record IDs, dates, types and relationship keys; no amounts or notes."""
    details = {}
    with contextlib.closing(sqlite3.connect(main_path)) as main, \
         contextlib.closing(sqlite3.connect(conflict_path)) as conflict:
        main_tables = {r[0] for r in main.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conflict_tables = {r[0] for r in conflict.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"finance_accounts", "finance_categories", "finance_budgets",
                    "finance_operations", "finance_import_rows"}
        if not required <= main_tables or not required <= conflict_tables:
            return {"available": False, "reason": "В одном из снимков отсутствуют финансовые таблицы."}

        def keyed(conn, table):
            return {row[0]: dict(zip([c[1] for c in conn.execute(
                "PRAGMA table_info(" + sql_name(table) + ")")], row))
                for row in conn.execute("SELECT * FROM " + sql_name(table))}

        main_categories = keyed(main, "finance_categories")
        conflict_categories = keyed(conflict, "finance_categories")
        details["categories"] = {
            "only_main": [
                {"id": ident, "name": row.get("name"), "kind": row.get("kind"), "archived": row.get("archived")}
                for ident, row in sorted(main_categories.items()) if ident not in conflict_categories
            ],
            "only_conflict": [
                {"id": ident, "name": row.get("name"), "kind": row.get("kind"), "archived": row.get("archived")}
                for ident, row in sorted(conflict_categories.items()) if ident not in main_categories
            ],
        }

        main_budgets = keyed(main, "finance_budgets")
        conflict_budgets = keyed(conflict, "finance_budgets")
        details["budgets"] = {
            "only_main": [
                {"id": ident, "period": row.get("period"), "category_id": row.get("category_id"),
                 "category_name": main_categories.get(row.get("category_id"), {}).get("name")}
                for ident, row in sorted(main_budgets.items()) if ident not in conflict_budgets
            ],
            "only_conflict": [
                {"id": ident, "period": row.get("period"), "category_id": row.get("category_id"),
                 "category_name": conflict_categories.get(row.get("category_id"), {}).get("name")}
                for ident, row in sorted(conflict_budgets.items()) if ident not in main_budgets
            ],
        }

        main_ops = keyed(main, "finance_operations")
        conflict_ops = keyed(conflict, "finance_operations")

        def operation_meta(ident, row, categories):
            return {
                "id": ident,
                "date": row.get("date"),
                "kind": row.get("kind"),
                "account_id": row.get("account_id"),
                "target_id": row.get("target_id"),
                "category_id": row.get("category_id"),
                "category_name": categories.get(row.get("category_id"), {}).get("name"),
                "node_id": row.get("node_id"),
                "sequence": row.get("sequence"),
            }

        details["operations"] = {
            "only_main": [
                operation_meta(ident, row, main_categories)
                for ident, row in sorted(main_ops.items()) if ident not in conflict_ops
            ],
            "only_conflict": [
                operation_meta(ident, row, conflict_categories)
                for ident, row in sorted(conflict_ops.items()) if ident not in main_ops
            ],
        }

        main_imports = keyed(main, "finance_import_rows")
        conflict_imports = keyed(conflict, "finance_import_rows")
        changed_links = []
        main_only_op_ids = set(main_ops) - set(conflict_ops)
        conflict_only_op_ids = set(conflict_ops) - set(main_ops)
        relation_counts = Counter()
        for ident in sorted(set(main_imports) & set(conflict_imports)):
            left = main_imports[ident]
            right = conflict_imports[ident]
            left_op = left.get("operation_id")
            right_op = right.get("operation_id")
            if left_op != right_op:
                left_exists = bool(left_op and left_op in main_ops)
                right_exists = bool(right_op and right_op in conflict_ops)
                if left_op in main_only_op_ids:
                    relation_counts["main_import_points_to_main_only_operation"] += 1
                if right_op in conflict_only_op_ids:
                    relation_counts["conflict_import_points_to_conflict_only_operation"] += 1
                if left_op == right_op:
                    relation = "same"
                elif left_exists and right_exists:
                    relation = "both_exist_different_links"
                elif left_exists and not right_exists:
                    relation = "only_main_link_resolves"
                elif right_exists and not left_exists:
                    relation = "only_conflict_link_resolves"
                elif not left_op and not right_op:
                    relation = "both_unlinked"
                else:
                    relation = "neither_side_resolves"
                relation_counts[relation] += 1
                changed_links.append({
                    "import_row_id": ident,
                    "main_operation_id": left_op,
                    "conflict_operation_id": right_op,
                    "main_link_resolves": left_exists,
                    "conflict_link_resolves": right_exists,
                    "relationship": relation,
                    "reason_changed": left.get("reason") != right.get("reason"),
                })
        details["import_links"] = {
            "changed_link_count": len(changed_links),
            "relationship_counts": dict(sorted(relation_counts.items())),
            "changed_links": changed_links,
        }

        # Account labels and monetary values are intentionally omitted.
        main_accounts = keyed(main, "finance_accounts")
        conflict_accounts = keyed(conflict, "finance_accounts")
        details["accounts"] = {
            "shared_account_count": len(set(main_accounts) & set(conflict_accounts)),
            "changed_accounts": [
                {"id": ident, "changed_columns": [
                    column for column in main_accounts[ident]
                    if main_accounts[ident][column] != conflict_accounts[ident][column]
                ]}
                for ident in sorted(set(main_accounts) & set(conflict_accounts))
                if any(main_accounts[ident][column] != conflict_accounts[ident][column]
                       for column in main_accounts[ident])
            ],
        }
    return details

def decrypt_snapshot(path: Path, cipher, salt: bytes, dest: Path):
    file_salt, token, offset = sync._header(path)
    if file_salt != salt:
        raise sync.SyncError(f"Файл «{path.name}» использует другую соль шифрования.")
    try:
        meta = json.loads(cipher.decrypt(token))
    except Exception as exc:
        raise sync.SyncError(f"Не удалось проверить пароль или заголовок «{path.name}».") from exc
    if not isinstance(meta, dict):
        raise sync.SyncError(f"Некорректные метаданные «{path.name}».")
    version = {"meta": meta, "path": path, "offset": offset}
    sync.load_payload(version, cipher, dest)
    return {
        "id": meta.get("id"),
        "created": meta.get("created"),
        "device": meta.get("device"),
        "schema": meta.get("schema"),
        "logical_hash": meta.get("hash"),
        "payload_hash": meta.get("payload"),
    }


def main():
    parser = argparse.ArgumentParser(description="Read-only comparison of LifeGraph encrypted sync snapshots")
    parser.add_argument("--folder", required=True, help="Dropbox sync folder containing .lgrsync files")
    parser.add_argument("--main", default="lifegraph.lgrsync", help="main snapshot filename")
    parser.add_argument("--conflict", required=True, help="exact Dropbox conflict-copy filename")
    parser.add_argument("--output", default="lifegraph-conflict-diff.json", help="local report path")
    args = parser.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    main_file, conflict_file = folder / args.main, folder / args.conflict
    if not main_file.is_file() or not conflict_file.is_file():
        parser.error("Не найден основной файл или конфликтующая копия. Проверьте имена и путь.")

    initial_hashes = {
        "main": sha256_file(main_file),
        "conflict": sha256_file(conflict_file),
    }
    password = getpass.getpass("Пароль синхронизации LifeGraph: ")
    salt, _, _ = sync._header(main_file)
    cipher = sync._key(password, salt)

    with tempfile.TemporaryDirectory(prefix="lifegraph-diff-") as tmp:
        main_db, conflict_db = Path(tmp) / "main.db", Path(tmp) / "conflict.db"
        main_meta = decrypt_snapshot(main_file, cipher, salt, main_db)
        conflict_meta = decrypt_snapshot(conflict_file, cipher, salt, conflict_db)
        report = compare_databases(main_db, conflict_db, main_file.name, conflict_file.name)
        report["finance_details"] = finance_details(main_db, conflict_db)

    final_hashes = {
        "main": sha256_file(main_file),
        "conflict": sha256_file(conflict_file),
    }
    report["source_snapshots"] = {
        "main": {"filename": main_file.name, "encrypted_sha256": initial_hashes["main"], **main_meta},
        "conflict": {"filename": conflict_file.name, "encrypted_sha256": initial_hashes["conflict"], **conflict_meta},
        "unchanged_during_analysis": initial_hashes == final_hashes,
    }
    if initial_hashes != final_hashes:
        report["cross_check"]["all_exact_row_differences_reconciled"] = False
        report["cross_check"]["warning"] = "Один из исходных облачных файлов изменился во время анализа."

    output = Path(args.output).expanduser().resolve()
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Отчёт сохранён: {output}")
    print("Исходные файлы не изменялись программой.")
    print("Исходные снимки не менялись во время анализа:", report["source_snapshots"]["unchanged_during_analysis"])
    print("Сверка точных строк согласована:", report["cross_check"]["all_exact_row_differences_reconciled"])
    print("Проверка внешних ключей:")
    for label in ("main", "conflict"):
        integrity = report["integrity"][label]
        print(f"  {label}: SQL FK violations={integrity['foreign_key_violation_count']}, "
              f"импорт без операции={integrity['finance_import_rows_without_operation']}")
    print("Таблицы с расхождениями:")
    for item in report["tables"]:
        print(
            f"  {item['table']}: строк main={item.get('main_rows', '?')}, "
            f"копия={item.get('conflict_rows', '?')}; "
            f"точно отличается main-only={item.get('exact_only_main', '?')}, "
            f"copy-only={item.get('exact_only_conflict', '?')}; "
            f"PK-only main={item.get('primary_key_only_main_count', '?')}, "
            f"copy={item.get('primary_key_only_conflict_count', '?')}; "
            f"изменённых общих записей={len(item.get('changed', []))}"
        )


if __name__ == "__main__":
    main()
