"""Browser acceptance for finance category icons, optional income categories and i18n."""
import json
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
        print("DEBUG API INCOME CATEGORIES", [(x["id"],x["kind"],x["archived"],x["usage_count"]) for x in seeded["categories"] if x["kind"]=="income"])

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

            # Both category dropdowns use semantic SVG pictograms.
            filter_picker = page.locator('.fin-category-picker[data-fin-category-field="filterCategory"]')
            filter_picker.locator("[data-fin-category-toggle]").click()
            options = filter_picker.locator(".fin-category-menu [data-fin-category-option]")
            assert options.count() >= 10, options.count()
            print("DEBUG FILTER PICKER IDS", options.evaluate_all("(els)=>els.map(x=>x.dataset.finCategoryOption)"))
            assert options.evaluate_all(
                "els => els.every(el => !!el.querySelector('svg.fin-category-icon'))"
            ), "A finance category option has no SVG pictogram"
            filter_picker.locator("[data-fin-category-toggle]").click()
            expect(filter_picker.locator(".fin-category-menu")).to_be_hidden()

            # Income has its own localized catalog; the most-used category appears first.
            page.locator('[data-fin="new-op"][data-kind="income"]').click()
            expect(page.locator("#finAmount")).to_be_visible()
            income_picker=page.locator('#modal .fin-category-picker[data-fin-category-field="operationCategory"]')
            expect(income_picker).to_be_visible()
            income_picker.locator("[data-fin-category-toggle]").click()
            expect(income_picker.locator(".fin-category-menu")).to_be_visible()
            income_options=income_picker.locator(".fin-category-menu [data-fin-category-option]")
            print("DEBUG INCOME MODAL TITLE", page.locator("#modal h3").inner_text())
            print("DEBUG INCOME PICKER IDS", income_options.evaluate_all("(els)=>els.map(x=>x.dataset.finCategoryOption)"))
            assert income_options.locator('[data-fin-category-option="browser_income_salary"]').count()==1
            assert income_options.locator('[data-fin-category-option="rule_exp_pitanie"]').count()==0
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

            # Expenses still require a category and can be assigned from the icon picker.
            page.locator('[data-fin="new-op"][data-kind="expense"]').click()
            picker = page.locator('#modal .fin-category-picker[data-fin-category-field="operationCategory"]')
            picker.locator("[data-fin-category-toggle]").click()
            expect(picker.locator(".fin-category-menu")).to_be_visible()
            expense_options=picker.locator(".fin-category-menu [data-fin-category-option]")
            assert expense_options.locator('[data-fin-category-option="browser_income_salary"]').count()==0
            category = picker.locator('[data-fin-category-option="rule_exp_pitanie"]')
            expect(category.locator("svg.fin-category-icon")).to_be_visible()
            category.click()
            page.locator("#finAmount").fill("125.00")
            page.locator("#finDate").fill("2026-12-08")
            page.locator("#finSource").select_option("browser_main_account")
            page.locator("#finSave").click()
            expect(page.locator("#modal")).to_be_hidden(timeout=10000)
            state = api("modules/finance")
            expense = next(x for x in state["operations"] if x["kind"] == "expense")
            assert expense["amount"] == 12500 and expense["category_id"] == "rule_exp_pitanie", expense
            assert not errors, errors
            browser.close()

        print("Finance and localization browser acceptance passed")
    finally:
        server.terminate()
        server.wait(timeout=15)
