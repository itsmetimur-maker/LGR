"""Filtered XLSX/PDF export tests for the finance ledger."""
from pathlib import Path

from starlette.testclient import TestClient

from lifegraph.app import create_app
from lifegraph.config import Config


def _account(key, name):
    return {"id": key, "name": name, "opening": 100000, "opening_verified": True,
            "account_type": "bank", "archived": False, "hidden": False}


def _operation(key, kind, amount, account, date="2026-12-10", category=None, target=None):
    return {"id": key, "date": date, "kind": kind, "amount": amount,
            "account_id": account, "target_id": target, "category_id": category,
            "note": key}


def test_finance_report_exports_filtered_xlsx_and_pdf(tmp_path):
    cfg = Config(tmp_path / "data")
    with TestClient(create_app(cfg, static_dir=tmp_path / "none")) as client:
        base = "/api/modules/finance"
        assert client.post(base + "/accounts", json=_account("a", "Карта A")).status_code == 200
        assert client.post(base + "/accounts", json=_account("b", "Карта B")).status_code == 200
        expense_category = "rule_exp_pitanie"
        assert client.post(base + "/operations", json=_operation(
            "expense_a", "expense", 12500, "a", category=expense_category
        )).status_code == 200
        assert client.post(base + "/operations", json=_operation(
            "income_b", "income", 30000, "b"
        )).status_code == 200
        assert client.post(base + "/operations", json=_operation(
            "transfer_a_b", "transfer", 5000, "a", target="b"
        )).status_code == 200

        xlsx = client.get("/api/finance/report/xlsx?from=2026-12-01&to=2026-12-31&account=a")
        assert xlsx.status_code == 200, xlsx.text
        assert "spreadsheetml" in xlsx.headers["content-type"]
        from io import BytesIO
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(xlsx.content), data_only=True)
        sheet = workbook["Операции"]
        assert sheet["B4"].value == 0
        assert sheet["B5"].value == 125
        assert sheet["B6"].value == 50
        assert sheet["B7"].value == -125
        assert sheet.max_row == 11  # 3 summary rows + blank + header + 2 account-A rows

        all_xlsx = client.get("/api/finance/report/xlsx?all_accounts=1")
        assert all_xlsx.status_code == 200
        all_sheet = load_workbook(BytesIO(all_xlsx.content), data_only=True)["Операции"]
        assert all_sheet.max_row == 12

        pdf = client.get("/api/finance/report/pdf?from=2026-12-01&to=2026-12-31&kind=expense")
        assert pdf.status_code == 200, pdf.text
        assert pdf.content.startswith(b"%PDF")
        assert "application/pdf" in pdf.headers["content-type"]


def test_finance_report_rejects_invalid_period(tmp_path):
    cfg = Config(tmp_path / "data")
    with TestClient(create_app(cfg, static_dir=tmp_path / "none")) as client:
        response = client.get("/api/finance/report/xlsx?from=2026-12-31&to=2026-12-01")
        assert response.status_code == 400
