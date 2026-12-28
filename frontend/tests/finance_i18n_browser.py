"""Browser acceptance for finance category icons, optional income categories and i18n."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright, expect


ROOT = Path(__file__).resolve().parents[2]
URL = "http://127.0.0.1:8897/"


def api(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        URL + "api/" + path,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


with tempfile.TemporaryDirectory() as work:
    server = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "backend/run.py"),
            "--data",
            work,
            "--port",
            "8897",
            "--no-browser",
        ],
        cwd=ROOT,
    )
    try:
        for _ in range(80):
            if server.poll() is not None:
                raise RuntimeError("LifeGraph server exited before becoming ready")
            try:
                api("health")
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("LifeGraph server did not become ready")

        account = {
            "id": "browser_main_account",
            "name": "Основной счёт",
            "opening": 0,
            "opening_verified": True,
            "account_type": "bank",
            "archived": False,
        }
        created = urllib.request.Request(
            URL + "api/modules/finance/accounts",
            data=json.dumps(account).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(created, timeout=5) as response:
            assert response.status == 200

        deposit_account = {
            "id": "browser_deposit_account",
            "name": "Накопительный вклад",
            "opening": 100000,
            "opening_verified": True,
            "account_type": "deposit",
            "archived": False,
        }
        api("modules/finance/accounts", deposit_account)

        # Avoid the first-run welcome modal so browser interactions hit the
        # actual interface controls under test.
        api("sync", {
            "nodes": {"upsert": [{
                "id": "finance_i18n_test_sphere",
                "type": "sphere",
                "title": "Тестовая сфера",
            }]}
        })

        # Create separate income categories and seed different usage counts
        # after the sync setup so the fixture cannot be overwritten by it.
        for category in (
            {"id":"browser_income_salary","name":"Оклад","kind":"income","archived":False},
            {"id":"browser_income_interest","name":"Проценты","kind":"income","archived":False},
        ):
            api("modules/finance/categories", category)
        for operation in (
            {"id":"browser_salary_usage","date":"2026-12-01","kind":"income","amount":1000,
             "account_id":"browser_main_account","category_id":"browser_income_salary","note":"seed"},
            {"id":"browser_interest_usage_1","date":"2026-12-02","kind":"income","amount":2000,
             "account_id":"browser_main_account","category_id":"browser_income_interest","note":"seed"},
            {"id":"browser_interest_usage_2","date":"2026-12-03","kind":"income","amount":3000,
             "account_id":"browser_main_account","category_id":"browser_income_interest","note":"seed"},
        ):
            api("modules/finance/operations", operation)
        seeded=api("modules/finance")
        assert any(x["id"]=="browser_income_salary" and x["kind"]=="income" for x in seeded["categories"])
        assert any(x["id"]=="browser_income_interest" and x["kind"]=="income" for x in seeded["categories"])

        # Seed category-specific monthly expenses for the analytics dialog.
        for category in (
            {"id":"browser_expense_food","name":"Еда для графика","kind":"expense","archived":False},
            {"id":"browser_expense_home","name":"Домашние покупки","kind":"expense","archived":False},
        ):
            api("modules/finance/categories", category)
        for operation in (
            {"id":"chart_food_oct","date":"2026-10-05","kind":"expense","amount":70000,
             "account_id":"browser_main_account","category_id":"browser_expense_food","note":"chart seed"},
            {"id":"chart_food_nov","date":"2026-11-05","kind":"expense","amount":80000,
             "account_id":"browser_main_account","category_id":"browser_expense_food","note":"chart seed"},
            {"id":"chart_food_dec","date":"2026-12-05","kind":"expense","amount":90000,
             "account_id":"browser_main_account","category_id":"browser_expense_food","note":"chart seed"},
            {"id":"chart_home_nov","date":"2026-11-10","kind":"expense","amount":10000,
             "account_id":"browser_main_account","category_id":"browser_expense_home","note":"chart seed"},
            {"id":"chart_home_dec","date":"2026-12-10","kind":"expense","amount":25000,
             "account_id":"browser_main_account","category_id":"browser_expense_home","note":"chart seed"},
        ):
            api("modules/finance/operations", operation)
        hidden_account = {
            "id":"browser_hidden_account","name":"Скрытый резерв",
            "opening":50000,"opening_verified":True,"account_type":"bank",
            "hidden":True,"archived":False,
        }
        api("modules/finance/accounts", hidden_account)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(URL + "#settings")
            expect(page.locator("#languageSelect")).to_be_visible(timeout=15000)

            # The language preference is stored in settings and survives reload.
            page.locator("#languageSelect").select_option("en")
            expect(page.locator("#viewTitle")).to_contain_text("Settings & data")
            expect(page.locator("html")).to_have_attribute("lang", "en")
            expect(page.locator('#navItems [data-v="overview"]')).to_contain_text("Overview")
            expect(page.locator("#saveState")).to_contain_text("Сохранено на сервере", timeout=10000)
            state = api("state")
            assert state["settings"]["language"] == "en", state["settings"]
            page.reload()
            expect(page.locator("#viewTitle")).to_contain_text("Settings & data", timeout=15000)
            expect(page.locator('#moduleItems [data-v="finance"]')).to_contain_text("Finance")

            # Open the module view directly so the test is independent of
            # navigation overlay state after changing the settings form.
            page.goto(URL + "?test=finance#finance")
            expect(page.locator(".fin-workspace")).to_be_visible(timeout=15000)
            page.locator('#toolbar [data-fin="reload"]').click()
            expect(page.locator(".fin-workspace")).to_be_visible(timeout=10000)

            # The dashboard keeps a compact recent-operations preview; full filters live in history.
            expect(page.locator(".fin-operations-preview")).to_be_visible()
            preview_operations = page.locator(".fin-operations-preview #finOperations .fin-op")
            expect(preview_operations).to_have_count(min(8, len(api("modules/finance")["operations"])))
            page.locator('[data-fin="show-history"]').click()
            expect(page.locator(".fin-history-page")).to_be_visible()

            # Both category dropdowns use semantic SVG pictograms.
            filter_picker = page.locator('.fin-category-picker[data-fin-category-field="filterCategory"]')
            filter_picker.locator("[data-fin-category-toggle]").click()
            options = filter_picker.locator(".fin-category-menu [data-fin-category-option]")
            assert options.count() >= 10, options.count()
            assert options.evaluate_all(
                "els => els.every(el => !!el.querySelector('svg.fin-category-icon'))"
            ), "A finance category option has no SVG pictogram"
            filter_picker.locator("[data-fin-category-toggle]").click()
            expect(filter_picker.locator(".fin-category-menu")).to_be_hidden()
            page.locator('[data-fin="back-dashboard"]').click()
            expect(page.locator(".fin-workspace")).to_be_visible()

            # Income has its own localized catalog; the most-used category appears first.
            page.locator('[data-fin="new-op"][data-kind="income"]').click()
            expect(page.locator("#finAmount")).to_be_visible()
            expect(page.locator("#finAmount")).to_have_attribute("autocomplete", "off")
            expect(page.locator("#finNote")).to_have_attribute("autocomplete", "off")
            income_picker=page.locator('#modal .fin-category-picker[data-fin-category-field="operationCategory"]')
            expect(income_picker).to_be_visible()
            income_picker.locator("[data-fin-category-toggle]").click()
            expect(income_picker.locator(".fin-category-menu")).to_be_visible()
            income_options=income_picker.locator(".fin-category-menu [data-fin-category-option]")
            assert income_picker.locator('.fin-category-menu [data-fin-category-option="browser_income_salary"]').count()==1
            assert income_picker.locator('.fin-category-menu [data-fin-category-option="rule_exp_pitanie"]').count()==0
            assert income_options.nth(1).get_attribute("data-fin-category-option")=="browser_income_interest"
            income_picker.locator("[data-fin-category-toggle]").click()
            expect(income_picker.locator(".fin-category-menu")).to_be_hidden()
            expect(income_picker.locator("[data-fin-category-toggle]")).to_have_attribute("aria-label","Choose category")
            assert page.locator("#finCat").count() == 1
            expect(page.locator(".fin-income-no-category")).to_have_count(0)
            page.locator("#finAmount").fill("1234.56")
            page.locator("#finDate").fill("2026-12-08")
            page.locator("#finNote").fill("Browser-created income")
            page.locator("#finSource").select_option("browser_main_account")
            page.locator("#finSave").click()
            expect(page.locator("#modal")).to_be_hidden(timeout=10000)
            state = api("modules/finance")
            income = next(x for x in state["operations"] if x["note"] == "Browser-created income")
            assert income["amount"] == 123456 and income["category_id"] is None, income

            # The deposit-specific shortcut opens an ordinary income form with
            # the correct deposit account and dedicated interest category selected.
            interest_action = page.locator('[data-fin="interest"][data-id="browser_deposit_account"]')
            expect(interest_action).to_be_visible()
            expect(interest_action).to_contain_text("Record interest")
            interest_action.click()
            expect(page.locator("#modal h3")).to_contain_text("Deposit interest")
            expect(page.locator("#modal")).to_contain_text("Enter the amount actually credited by the bank")
            expect(page.locator("#finSource")).to_have_value("browser_deposit_account")
            expect(page.locator("#finCat")).to_have_value("rule_inc_procenty_vklady")
            expect(page.locator('#modal .fin-category-picker [data-fin-category-toggle]')).to_contain_text("Deposit interest")
            page.locator("#finAmount").fill("25.75")
            page.locator("#finDate").fill("2026-12-09")
            page.locator("#finSave").click()
            expect(page.locator("#modal")).to_be_hidden(timeout=10000)
            interest_state = api("modules/finance")
            interest_operation = next(
                x for x in interest_state["operations"]
                if x["note"] == "Deposit interest"
            )
            interest_deposit = next(
                x for x in interest_state["accounts"]
                if x["id"] == "browser_deposit_account"
            )
            assert interest_operation["amount"] == 2575
            assert interest_operation["category_id"] == "rule_inc_procenty_vklady"
            assert interest_operation["account_id"] == "browser_deposit_account"
            assert interest_deposit["current_balance"] == 102575

            # Expenses still require a category and can be assigned from the icon picker.
            page.locator('[data-fin="new-op"][data-kind="expense"]').click()
            picker = page.locator('#modal .fin-category-picker[data-fin-category-field="operationCategory"]')
            picker.locator("[data-fin-category-toggle]").click()
            expect(picker.locator(".fin-category-menu")).to_be_visible()
            expense_options=picker.locator(".fin-category-menu [data-fin-category-option]")
            assert picker.locator('.fin-category-menu [data-fin-category-option="browser_income_salary"]').count()==0
            category = picker.locator('[data-fin-category-option="rule_exp_pitanie"]')
            expect(category.locator("svg.fin-category-icon")).to_be_visible()
            category.click()
            page.locator("#finAmount").fill("125.00")
            page.locator("#finDate").fill("2026-12-08")
            page.locator("#finSource").select_option("browser_main_account")
            page.locator("#finSave").click()
            expect(page.locator("#modal")).to_be_hidden(timeout=10000)
            state = api("modules/finance")
            expense = next(x for x in state["operations"] if x["kind"] == "expense" and x["amount"] == 12500)
            assert expense["category_id"] == "rule_exp_pitanie", expense

            # Operation rows show the same semantic category icon as the category picker.
            expect(page.locator('.fin-op-title svg.fin-category-icon').first).to_be_visible()
            # Save a visual artifact from the real rendered operations list for review.
            preview_path = Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir())) / "finance-operations-icons-preview.png"
            page.locator("#finOperations").screenshot(path=str(preview_path))
            print(f"FINANCE_OPERATIONS_PREVIEW={preview_path}", flush=True)
            # Hidden accounts stay in finance state but disappear from the account panel.
            expect(page.locator('.fin-account[data-id="browser_hidden_account"]')).to_have_count(0)

            # The large analytics dialog uses real monthly expense operations, not a demo series.
            page.locator('[data-fin="expense-charts"]').click()
            dialog=page.locator('#modal .fin-expense-dialog')
            expect(dialog).to_be_visible()
            expect(dialog.locator('h2')).to_contain_text("Динамика расходов по категориям")
            expect(dialog.locator('.fin-expense-line-chart')).to_be_visible()
            food=dialog.locator('[data-exp-category="browser_expense_food"]').first
            expect(food).to_be_visible()
            food.click()
            expect(dialog.locator('.fin-expense-category-title h3')).to_contain_text("Еда для графика")
            expect(dialog.locator('.fin-expense-stats').locator('b').first).to_contain_text("2,400.00")
            dialog.locator('#finExpenseRange').select_option("3m")
            expect(dialog.locator('.fin-expense-line-chart')).to_be_visible()
            dialog.locator('[data-exp-category="browser_expense_home"]').last.click()
            expect(dialog.locator('.fin-expense-category-title h3')).to_contain_text("Домашние покупки")
            dialog.locator('[data-exp-close]').click()
            expect(page.locator('#modal')).to_be_hidden()

            # Hidden state is editable in finance settings and can be reverted.
            page.goto(URL + "#settings")
            hidden_row=page.locator('.fin-setting-account').filter(has_text="Скрытый резерв")
            expect(hidden_row).to_be_visible(timeout=10000)
            hidden_row.locator('[data-fin-setting="edit-account"]').click()
            expect(page.locator('#finHidden')).to_be_checked()
            page.locator('#finHidden').uncheck()
            page.locator('#finSave').click()
            expect(page.locator('#modal')).to_be_hidden(timeout=10000)

            # Existing accounts with operations are protected from permanent deletion.
            main_row=page.locator('.fin-setting-account').filter(has_text="Основной счёт")
            expect(main_row).to_contain_text("Операций:")
            expect(main_row.locator('[data-fin-setting="delete-account"]')).to_have_count(0)

            # A new account can be created from settings and permanently deleted while unused.
            expect(page.locator('[data-fin-setting="add-account"]')).to_be_visible()
            page.locator('[data-fin-setting="add-account"]').click()
            expect(page.locator('#modal h3')).to_contain_text("Новый счёт")
            page.locator('#finName').fill("Временный счёт для удаления")
            page.locator('#finAccountType').select_option("cash")
            page.locator('#finOpening').fill("12.34")
            page.locator('#finSave').click()
            expect(page.locator('#modal')).to_be_hidden(timeout=10000)
            temp_account=next(
                x for x in api("modules/finance")["accounts"]
                if x["name"]=="Временный счёт для удаления"
            )
            temp_row=page.locator('.fin-setting-account').filter(has_text="Временный счёт для удаления")
            expect(temp_row.locator('[data-fin-setting="delete-account"]')).to_be_visible()
            page.once("dialog",lambda dialog:dialog.accept())
            temp_row.locator('[data-fin-setting="delete-account"]').click()
            expect(page.locator('.fin-setting-account').filter(
                has_text="Временный счёт для удаления"
            )).to_have_count(0,timeout=10000)
            assert not any(
                x["id"]==temp_account["id"] for x in api("modules/finance")["accounts"]
            )

            page.goto(URL + "?test=finance#finance")
            expect(page.locator('.fin-account[data-id="browser_hidden_account"]')).to_be_visible(timeout=10000)
            assert not errors, errors
            browser.close()

        print("Finance and localization browser acceptance passed")
    finally:
        server.terminate()
        server.wait(timeout=15)
