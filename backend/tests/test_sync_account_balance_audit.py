from __future__ import annotations

import json
import sqlite3

from scripts.diagnose_sync_conflict import recovery_details


SCHEMA = """
CREATE TABLE finance_accounts (
    id TEXT PRIMARY KEY, name TEXT, account_type TEXT, opening INTEGER,
    opening_verified INTEGER, archived INTEGER, revision TEXT
);
CREATE TABLE finance_categories (
    id TEXT PRIMARY KEY, name TEXT, kind TEXT, archived INTEGER, revision TEXT
);
CREATE TABLE finance_operations (
    id TEXT PRIMARY KEY, date TEXT, sequence INTEGER, kind TEXT, amount INTEGER,
    account_id TEXT, target_id TEXT, category_id TEXT, note TEXT, node_id TEXT, revision TEXT
);
CREATE TABLE finance_import_rows (
    id TEXT PRIMARY KEY, source TEXT, row_number INTEGER, operation_id TEXT, reason TEXT
);
CREATE TABLE finance_budgets (
    id TEXT PRIMARY KEY, period TEXT, category_id TEXT, amount INTEGER, revision TEXT
);
CREATE TABLE finance_reconciliations (
    id TEXT PRIMARY KEY, date TEXT, amount INTEGER, included_ids TEXT, revision TEXT
);
CREATE TABLE nodes (
    id TEXT PRIMARY KEY, type TEXT, title TEXT, description TEXT, tags TEXT,
    importance REAL, status TEXT, archived INTEGER, props TEXT
);
CREATE TABLE edges (
    id TEXT PRIMARY KEY, source TEXT, target TEXT, type TEXT, weight REAL,
    comment TEXT, origin TEXT
);
"""


def make_snapshot(path, opening: int, verified: int, checkpoint_amount: int) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT INTO finance_accounts VALUES (?,?,?,?,?,?,?)",
            ("acc", "Основной счёт", "bank", opening, verified, 0, "rev"),
        )
        conn.execute(
            "INSERT INTO finance_operations VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("op1", "2026-12-01", 1, "expense", 2000, "acc", None, "cat", "", None, "r1"),
        )
        conn.execute(
            "INSERT INTO finance_operations VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("op2", "2026-12-02", 1, "expense", 1000, "acc", None, "cat", "", None, "r2"),
        )
        conn.execute(
            "INSERT INTO finance_reconciliations VALUES (?,?,?,?,?)",
            ("acc", "2026-12-01", checkpoint_amount, json.dumps(["op1"]), "rec-rev"),
        )
        conn.commit()
    finally:
        conn.close()


def test_recovery_report_calculates_balances_from_reconciliation_checkpoints(tmp_path):
    main_path = tmp_path / "main.db"
    conflict_path = tmp_path / "conflict.db"
    make_snapshot(main_path, opening=14500, verified=1, checkpoint_amount=12000)
    make_snapshot(conflict_path, opening=0, verified=0, checkpoint_amount=13000)

    main_conn = sqlite3.connect(main_path)
    try:
        main_conn.execute(
            "INSERT INTO finance_operations VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("op3", "2026-11-30", 1, "expense", 500, "acc", None, "cat", "", None, "r3"),
        )
        main_conn.commit()
    finally:
        main_conn.close()

    report = recovery_details(main_path, conflict_path, as_of="2026-12-04")
    audit = report["account_balance_audit"]

    assert audit["as_of"] == "2026-12-04"
    assert audit["main"]["acc"]["calculated_balance"] == 11000
    assert audit["conflict"]["acc"]["calculated_balance"] == 12000
    assert audit["main"]["acc"]["reconciliation_included_operation_ids"] == ["op1"]
    assert audit["main"]["acc"]["balance_basis"] == "reconciliation_checkpoint"
    main_bridge = audit["main"]["acc"]["reconciliation_bridge"]
    conflict_bridge = audit["conflict"]["acc"]["reconciliation_bridge"]
    assert main_bridge["status"] == "matches"
    assert main_bridge["difference_expected_minus_recorded"] == 0
    movement = main_bridge["operations_before_or_included_on_reconciliation_date"]
    assert movement["operation_count"] == 2
    assert movement["net_movement"] == -2500
    assert movement["shared_with_other_snapshot"]["net_movement"] == -2000
    assert movement["only_in_this_snapshot"]["net_movement"] == -500
    assert conflict_bridge["status"] == "opening_unverified"
    assert conflict_bridge["difference_expected_minus_recorded"] == -15000
    assert audit["changed_shared"][0]["review_status"] == "manual_review_required"
    assert report["reconciliations"]["changed_shared"][0]["main"]["amount_currency_units"] == "120.00"
