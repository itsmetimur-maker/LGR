"""Read-only, cross-checked comparison of two encrypted LifeGraph sync snapshots.

The utility decrypts both snapshots into a temporary directory. It never writes
to either .lgrsync file or to the live LifeGraph database. The report contains
a detailed local recovery review plan with changed record values; treat the JSON report as sensitive financial data.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as dt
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
from lifegraph.modules.finance import ledger_calculations, operation_delta  # noqa: E402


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


def recovery_details(main_path: Path, conflict_path: Path, as_of: str | None = None):
    """Build a local review plan with selected values; never modify either database."""
    report = {
        "notice": "Содержит финансовые значения и описания. Хранить локально; не отправлять в репозиторий.",
        "automatic_merge_performed": False,
        "decisions": "Все предложения являются кандидатами на проверку, не командами к объединению.",
    }
    with contextlib.ExitStack() as stack:
        main = stack.enter_context(contextlib.closing(sqlite3.connect(main_path)))
        conflict = stack.enter_context(contextlib.closing(sqlite3.connect(conflict_path)))
        def table_map(conn, table):
            cols = [row[1] for row in conn.execute("PRAGMA table_info(" + sql_name(table) + ")")]
            if not cols:
                return {}, []
            rows = conn.execute("SELECT * FROM " + sql_name(table)).fetchall()
            return ({row[0]: dict(zip(cols, row)) for row in rows}, cols)

        def amount_text(value):
            if value is None:
                return None
            value = int(value)
            sign = "-" if value < 0 else ""
            value = abs(value)
            return f"{sign}{value // 100}.{value % 100:02d}"

        def selected(row, fields):
            if row is None:
                return None
            result = {}
            for field in fields:
                if field in row:
                    value = row[field]
                    if isinstance(value, bytes):
                        value = safe_value(value)
                    result[field] = value
            if "amount" in result:
                result["amount_currency_units"] = amount_text(result["amount"])
            if "opening" in result:
                result["opening_currency_units"] = amount_text(result["opening"])
            return result

        def compare(table, fields, label, name_maps=None):
            left, _ = table_map(main, table)
            right, _ = table_map(conflict, table)
            only_left, only_right, changed = [], [], []
            for ident in sorted(set(left) - set(right), key=str):
                entry = {"id": ident, "main": selected(left[ident], fields),
                         "review_status": "candidate_from_main_only"}
                only_left.append(entry)
            for ident in sorted(set(right) - set(left), key=str):
                entry = {"id": ident, "conflict": selected(right[ident], fields),
                         "review_status": "candidate_from_conflict_only"}
                only_right.append(entry)
            for ident in sorted(set(left) & set(right), key=str):
                a, b = left[ident], right[ident]
                changed_fields = [key for key in fields if key in a and key in b and a[key] != b[key]]
                if changed_fields:
                    changed.append({
                        "id": ident,
                        "changed_fields": changed_fields,
                        "main": selected(a, fields),
                        "conflict": selected(b, fields),
                        "review_status": "manual_review_required",
                    })
            return {"only_main": only_left, "only_conflict": only_right, "changed_shared": changed}

        # Resolve display names without exposing the unabridged database rows.
        main_accounts, _ = table_map(main, "finance_accounts")
        conflict_accounts, _ = table_map(conflict, "finance_accounts")
        main_categories, _ = table_map(main, "finance_categories")
        conflict_categories, _ = table_map(conflict, "finance_categories")
        account_names = {
            "main": {ident: row.get("name") for ident, row in main_accounts.items()},
            "conflict": {ident: row.get("name") for ident, row in conflict_accounts.items()},
        }
        category_names = {
            "main": {ident: row.get("name") for ident, row in main_categories.items()},
            "conflict": {ident: row.get("name") for ident, row in conflict_categories.items()},
        }

        ops = compare("finance_operations",
                      ["date", "kind", "amount", "account_id", "target_id",
                       "category_id", "note", "node_id", "sequence"], "operations")
        for side in ("only_main", "only_conflict", "changed_shared"):
            for item in ops[side]:
                for version in ("main", "conflict"):
                    record = item.get(version)
                    if record is None:
                        continue
                    record["account_name"] = account_names[version].get(record.get("account_id"))
                    record["target_account_name"] = account_names[version].get(record.get("target_id"))
                    record["category_name"] = category_names[version].get(record.get("category_id"))
        report["operations"] = ops

        imports = compare("finance_import_rows",
                          ["source", "row_number", "operation_id", "reason"], "imports")
        report["import_rows"] = imports

        accounts = compare("finance_accounts",
                           ["name", "account_type", "opening", "opening_verified",
                            "archived", "revision"], "accounts")
        report["accounts"] = accounts

        reconciliations = compare(
            "finance_reconciliations",
            ["date", "amount", "included_ids", "revision"],
            "reconciliations",
        )
        report["reconciliations"] = reconciliations
        for side in ("only_main", "only_conflict", "changed_shared"):
            for item in reconciliations[side]:
                for version in ("main", "conflict"):
                    record = item.get(version)
                    if record:
                        record["included_ids"] = json.loads(record.get("included_ids") or "[]")
                        record["included_operation_count"] = len(record["included_ids"])

        # Use the same balance calculation as the Finance module. A differing
        # opening balance is not enough to judge an account if a reconciliation
        # checkpoint anchors its balance on a later date.
        balance_date = as_of or dt.date.today().isoformat()

        def balance_audit(conn, peer_operation_ids):
            account_map, _ = table_map(conn, "finance_accounts")
            operation_map, _ = table_map(conn, "finance_operations")
            reconciliation_map, _ = table_map(conn, "finance_reconciliations")
            reconciliations_for_calc = []
            for item in reconciliation_map.values():
                normalized = dict(item)
                normalized["included_ids"] = json.loads(normalized.get("included_ids") or "[]")
                reconciliations_for_calc.append(normalized)
            balances, _, ordered_operations = ledger_calculations(
                list(account_map.values()),
                list(operation_map.values()),
                reconciliations_for_calc,
                today=balance_date,
            )
            result = {}
            for account_id, account in account_map.items():
                checkpoint = reconciliation_map.get(account_id)
                included_ids = (
                    json.loads(checkpoint.get("included_ids") or "[]")
                    if checkpoint else []
                )
                balance = balances.get(account_id)

                bridge = None
                if checkpoint:
                    movement_groups = {
                        "shared_with_other_snapshot": {"operation_count": 0, "net_movement": 0},
                        "only_in_this_snapshot": {"operation_count": 0, "net_movement": 0},
                    }
                    for operation in operation_map.values():
                        is_before_checkpoint = operation.get("date", "") < checkpoint["date"]
                        is_included_on_checkpoint_date = (
                            operation.get("date") == checkpoint["date"]
                            and operation.get("id") in included_ids
                        )
                        if not (is_before_checkpoint or is_included_on_checkpoint_date):
                            continue
                        delta = operation_delta(operation, account_id)
                        if not delta:
                            continue
                        group = (
                            "shared_with_other_snapshot"
                            if operation["id"] in peer_operation_ids
                            else "only_in_this_snapshot"
                        )
                        movement_groups[group]["operation_count"] += 1
                        movement_groups[group]["net_movement"] += delta

                    total_count = sum(item["operation_count"] for item in movement_groups.values())
                    total_movement = sum(item["net_movement"] for item in movement_groups.values())
                    expected_checkpoint = int(account["opening"]) + total_movement
                    bridge_difference = expected_checkpoint - int(checkpoint["amount"])
                    opening_verified = bool(account.get("opening_verified", 1))
                    for item in movement_groups.values():
                        item["net_movement_currency_units"] = amount_text(item["net_movement"])
                    bridge = {
                        "date": checkpoint.get("date"),
                        "opening": account.get("opening"),
                        "opening_currency_units": amount_text(account.get("opening")),
                        "opening_verified": account.get("opening_verified", 1),
                        "operations_before_or_included_on_reconciliation_date": {
                            "operation_count": total_count,
                            "net_movement": total_movement,
                            "net_movement_currency_units": amount_text(total_movement),
                            **movement_groups,
                        },
                        "expected_reconciliation_amount": expected_checkpoint,
                        "expected_reconciliation_amount_currency_units": amount_text(expected_checkpoint),
                        "recorded_reconciliation_amount": checkpoint.get("amount"),
                        "recorded_reconciliation_amount_currency_units": amount_text(checkpoint.get("amount")),
                        "difference_expected_minus_recorded": bridge_difference,
                        "difference_expected_minus_recorded_currency_units": amount_text(bridge_difference),
                        "status": (
                            "opening_unverified" if not opening_verified
                            else "matches" if bridge_difference == 0
                            else "mismatch"
                        ),
                    }

                result[account_id] = {
                    "id": account_id,
                    "name": account.get("name"),
                    "account_type": account.get("account_type"),
                    "opening": account.get("opening"),
                    "opening_currency_units": amount_text(account.get("opening")),
                    "opening_verified": account.get("opening_verified", 1),
                    "reconciliation_date": checkpoint.get("date") if checkpoint else None,
                    "reconciliation_amount": checkpoint.get("amount") if checkpoint else None,
                    "reconciliation_amount_currency_units": (
                        amount_text(checkpoint.get("amount")) if checkpoint else None
                    ),
                    "reconciliation_included_operation_count": len(included_ids),
                    "reconciliation_included_operation_ids": included_ids,
                    "operation_count": sum(
                        1 for operation in ordered_operations
                        if operation.get("account_id") == account_id
                        or (operation.get("kind") == "transfer"
                            and operation.get("target_id") == account_id)
                    ),
                    "calculated_balance": balance,
                    "calculated_balance_currency_units": amount_text(balance),
                    "balance_basis": (
                        "reconciliation_checkpoint" if checkpoint
                        else "verified_opening" if account.get("opening_verified", 1)
                        else "unverified_opening"
                    ),
                    "reconciliation_bridge": bridge,
                }
            return result

        main_operation_ids = set(table_map(main, "finance_operations")[0])
        conflict_operation_ids = set(table_map(conflict, "finance_operations")[0])
        main_balance_audit = balance_audit(main, conflict_operation_ids)
        conflict_balance_audit = balance_audit(conflict, main_operation_ids)
        changed_balance_audit = []
        for account_id in sorted(set(main_balance_audit) & set(conflict_balance_audit)):
            left = main_balance_audit[account_id]
            right = conflict_balance_audit[account_id]
            compared_fields = (
                "opening", "opening_verified", "reconciliation_date",
                "reconciliation_amount", "reconciliation_included_operation_ids",
                "calculated_balance", "reconciliation_bridge",
            )
            if any(left.get(field) != right.get(field) for field in compared_fields):
                changed_balance_audit.append({
                    "id": account_id,
                    "main": left,
                    "conflict": right,
                    "review_status": "manual_review_required",
                })
        report["account_balance_audit"] = {
            "as_of": balance_date,
            "calculation_source": "lifegraph.modules.finance.ledger_calculations",
            "main": main_balance_audit,
            "conflict": conflict_balance_audit,
            "changed_shared": changed_balance_audit,
            "notice": (
                "Calculated balances use the production Finance calculation. "
                "The reconciliation bridge compares opening plus signed movements before the checkpoint "
                "and operations included on its date against the recorded checkpoint. "
                "A mismatch may also reflect backdated operations entered after reconciliation; "
                "shared and snapshot-only movements are reported separately."
            ),
        }

        categories = compare("finance_categories",
                             ["name", "kind", "archived", "revision"], "categories")
        report["categories"] = categories

        budgets = compare("finance_budgets",
                          ["period", "category_id", "amount", "revision"], "budgets")
        for side in ("only_main", "only_conflict", "changed_shared"):
            for item in budgets[side]:
                for version in ("main", "conflict"):
                    record = item.get(version)
                    if record:
                        record["category_name"] = category_names[version].get(record.get("category_id"))
        report["budgets"] = budgets

        nodes = compare("nodes",
                        ["type", "title", "description", "tags", "importance",
                         "status", "archived", "props"], "nodes")
        report["nodes"] = nodes

        edges = compare("edges",
                        ["source", "target", "type", "weight", "comment", "origin"], "edges")
        report["edges"] = edges

        # Give each changed import row the selected operation metadata on both sides.
        main_imports, _ = table_map(main, "finance_import_rows")
        conflict_imports, _ = table_map(conflict, "finance_import_rows")
        main_ops, _ = table_map(main, "finance_operations")
        conflict_ops, _ = table_map(conflict, "finance_operations")
        import_context = []
        changed_ids = {
            item["id"] for group in ("only_main", "only_conflict", "changed_shared")
            for item in imports[group]
        }
        for ident in sorted(changed_ids, key=str):
            a, b = main_imports.get(ident), conflict_imports.get(ident)
            def linked(op_id, op_map, accounts_map, categories_map):
                row = op_map.get(op_id) if op_id else None
                if row is None:
                    return None
                return {
                    "operation_id": op_id,
                    "date": row.get("date"),
                    "kind": row.get("kind"),
                    "amount_currency_units": amount_text(row.get("amount")),
                    "account_name": accounts_map.get(row.get("account_id"), {}).get("name"),
                    "category_name": categories_map.get(row.get("category_id"), {}).get("name"),
                    "note": row.get("note"),
                }
            import_context.append({
                "import_row_id": ident,
                "main": {
                    "source": a.get("source"), "row_number": a.get("row_number"),
                    "operation_id": a.get("operation_id"), "reason": a.get("reason"),
                    "linked_operation": linked(a.get("operation_id"), main_ops, main_accounts, main_categories),
                } if a else None,
                "conflict": {
                    "source": b.get("source"), "row_number": b.get("row_number"),
                    "operation_id": b.get("operation_id"), "reason": b.get("reason"),
                    "linked_operation": linked(b.get("operation_id"), conflict_ops, conflict_accounts, conflict_categories),
                } if b else None,
            })
        report["import_row_operation_context"] = import_context

    return report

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
    parser.add_argument("--as-of", help="balance calculation date (YYYY-MM-DD); defaults to the local current date")
    args = parser.parse_args()
    if args.as_of:
        try:
            if dt.date.fromisoformat(args.as_of).isoformat() != args.as_of:
                raise ValueError()
        except ValueError:
            parser.error("--as-of должен иметь формат YYYY-MM-DD")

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
        report["recovery_plan"] = recovery_details(main_db, conflict_db, as_of=args.as_of)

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
