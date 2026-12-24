"""Browser acceptance check on isolated data (not the user's real database)."""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[2]
URL="http://127.0.0.1:8899/"
today=datetime.date.today().isoformat()
yesterday=(datetime.date.today()-datetime.timedelta(days=1)).isoformat()
def api(path, body=None):
    data=None if body is None else json.dumps(body).encode()
    req=urllib.request.Request(URL+"api/"+path,data=data,headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=5) as r:
        return json.load(r)

with tempfile.TemporaryDirectory() as work:
    server=subprocess.Popen([sys.executable,str(ROOT/"backend/run.py"),"--data",work,"--port","8899","--no-browser"],cwd=ROOT)
    try:
        for i in range(80):
            if server.poll() is not None:
                raise RuntimeError("Server exited")
            try:
                api("health")
                break
            except OSError:
                time.sleep(.2)
        else:
            raise RuntimeError("Server not ready")
        api("sync",{"nodes":{"upsert":[
            {"id":"sphere","type":"sphere","title":"Работа"},
            {"id":"task","type":"action","title":"Проверить проект","status":"active","due":today},
            {"id":"goal","type":"goal","title":"Развитие проекта","status":"active","deadline":today},
            {"id":"idea-goal","type":"goal","title":"Цель-идея","status":"idea"},
            {"id":"paused-goal","type":"goal","title":"Цель на паузе","status":"paused","deadline":yesterday},
            {"id":"future-goal","type":"goal","title":"Цель в будущем","status":"active","deadline":(datetime.date.today()+datetime.timedelta(days=1)).isoformat()},
            {"id":"done-goal","type":"goal","title":"Достигнутая цель","status":"done"},
            {"id":"dropped-goal","type":"goal","title":"Отменённая цель","status":"dropped"},
            {"id":"archived-goal","type":"goal","title":"Архивная цель","status":"active","archived":True},
            {"id":"prod","type":"metric","title":"Продуктивность","kind":"scale","unit":"балл"},
            {"id":"health","type":"metric","title":"Самочувствие","kind":"scale","unit":"балл"}
        ]},"edges":{"upsert":[{"id":"e","source":"goal","target":"sphere","type":"part","weight":1}]},
        "journal":{"upsert":{today:{"text":"Запись для обзора"}}},
        "metricValues":{"upsert":[["prod",yesterday,6],["prod",today,8],["health",yesterday,7]]},
        "settings":{"theme":"dark"}})
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            page=browser.new_page(viewport={"width":1440,"height":900})
            errors=[]
            def log_page_error(error):
                errors.append(str(error))
                print("Browser error:",error,flush=True)
            page.on("pageerror",log_page_error)
            page.goto(URL)
            expect(page.locator(".ov-dashboard")).to_be_visible(timeout=15000)

            # The Reflection workspace is named "Мои мысли" in navigation and page title.
            page.locator('#navItems [data-v="reflection"]').click()
            expect(page.locator('#navItems [data-v="reflection"]')).to_contain_text("Мои мысли")
            expect(page.locator("#viewTitle")).to_contain_text("Мои мысли")
            page.locator('#navItems [data-v="overview"]').click()
            expect(page.locator(".ov-dashboard")).to_be_visible()

            # The overview Inbox card is the thought stream; record pictograms follow the category.
            page.locator("#journalBox").fill("Тестовая запись-вопрос для потока мыслей")
            page.locator("#recordType").select_option("question")
            page.locator("#recordAdd").click()
            inbox_card = page.locator(".ov-inbox-card")
            expect(inbox_card.locator("h3")).to_contain_text("Поток мыслей")
            thought_icon = inbox_card.locator(".ov-record-card .ov-record-icon").first
            expect(thought_icon).to_have_attribute("data-icon", "help")
            assert thought_icon.evaluate("(el) => getComputedStyle(el).width") == "18px"
            assert thought_icon.evaluate("(el) => getComputedStyle(el).height") == "18px"

            # Dragging a text selection out of a dialog must not dismiss it.
            page.evaluate("UI.createDialog({type:'goal'})")
            expect(page.locator("#modal .dlg")).to_be_visible()
            label_box = page.locator("#modal label[for='cTitle'], #modal .fld span").first.bounding_box()
            assert label_box, "The dialog input label is not visible"
            page.mouse.move(label_box["x"] + label_box["width"] / 2,
                            label_box["y"] + label_box["height"] / 2)
            page.mouse.down()
            page.mouse.move(8, 8, steps=8)
            page.mouse.up()
            expect(page.locator("#modal .dlg")).to_be_visible()

            # A deliberate press on the backdrop still dismisses the dialog.
            page.mouse.click(8, 8)
            expect(page.locator("#modal")).to_be_hidden()
            page.wait_for_function("() => !AI.checking", timeout=10000)
            # Open goal list: active, idea and paused goals are visible; closed and archived are not.
            goals_card=page.locator(".ov-goals-card")
            expect(goals_card).to_contain_text("Развитие проекта")
            expect(goals_card).to_contain_text("Цель-идея")
            expect(goals_card).to_contain_text("Цель на паузе")
            expect(goals_card).to_contain_text("Цель в будущем")
            expect(goals_card).to_contain_text("Срок сегодня")
            expect(goals_card).to_contain_text("Просрочена на 1 дн.")
            expect(goals_card).to_contain_text("Срок не задан")
            expect(goals_card).not_to_contain_text("Достигнутая цель")
            expect(goals_card).not_to_contain_text("Отменённая цель")
            expect(goals_card).not_to_contain_text("Архивная цель")

            # A deadline change without a reason is rejected and leaves the goal unchanged.
            goal_row=goals_card.locator(".ov-goal-row").filter(has_text="Развитие проекта")
            expect(goal_row.locator("select, [data-ov-field], button:not(.ov-node-open)")).to_have_count(0)
            expect(goal_row.locator(".ov-goal-progress")).to_be_visible()
            goal_row.locator('[data-act="sel"]').click()
            deadline=page.locator('#panel input[data-k="deadline"]')
            expect(deadline).to_have_value(today)
            deadline.fill((datetime.date.today()+datetime.timedelta(days=1)).isoformat())
            deadline.dispatch_event("change")
            expect(deadline).to_have_value(today)
            assert next(n for n in api("state")["nodes"] if n["id"]=="goal").get("deadline")==today

            # With a reason, moving and removing a deadline must be saved to history.
            reason=page.locator("#goalDeadlineReason")
            reason.fill("Пересмотрел реальный объём работ")
            tomorrow=(datetime.date.today()+datetime.timedelta(days=1)).isoformat()
            deadline.fill(tomorrow)
            with page.expect_response(lambda r:r.url.endswith("/api/sync") and r.request.method=="POST") as sync_result:
                deadline.dispatch_event("change")
            assert sync_result.value.status==200, sync_result.value.text()
            saved=next(n for n in api("state")["nodes"] if n["id"]=="goal")
            assert saved["deadline"]==tomorrow
            assert len(saved["deadlineHistory"])==1
            assert saved["deadlineHistory"][0]["from"]==today and saved["deadlineHistory"][0]["to"]==tomorrow
            assert saved["deadlineHistory"][0]["reason"]=="Пересмотрел реальный объём работ"
            page.locator('#panel [data-act="ptab"][data-v="hist"]').click()
            expect(page.locator("#panel")).to_contain_text("Срок перенесён")
            expect(page.locator("#panel")).to_contain_text("Пересмотрел реальный объём работ")

            page.locator('#panel [data-act="ptab"][data-v="props"]').click()
            reason=page.locator("#goalDeadlineReason")
            reason.fill("Цель переведена в режим без фиксированной даты")
            deadline=page.locator('#panel input[data-k="deadline"]')
            deadline.fill("")
            with page.expect_response(lambda r:r.url.endswith("/api/sync") and r.request.method=="POST") as sync_result:
                deadline.dispatch_event("change")
            assert sync_result.value.status==200, sync_result.value.text()
            saved=next(n for n in api("state")["nodes"] if n["id"]=="goal")
            assert saved.get("deadline") in (None,"")
            assert len(saved["deadlineHistory"])==2 and saved["deadlineHistory"][-1]["to"] is None
            assert saved["deadlineHistory"][-1]["reason"]=="Цель переведена в режим без фиксированной даты"
            page.locator('#panel [data-act="ptab"][data-v="hist"]').click()
            expect(page.locator("#panel")).to_contain_text("Срок снят")
            page.locator('#panel [data-act="panelClose"]').click()
            # Test the AI indicator synchronously; background AI refreshes may update it between browser assertions.
            indicator_state = page.evaluate("""() => {
                const saved = {
                    status: AI.status,
                    llmBusy: AI.llmBusy,
                    dailyBusy: AI.dailyBusy,
                    suggBusy: AI.suggBusy,
                    chatBusy: AI.chatBusy
                };
                AI.status = {...(AI.status || {}), enabled:true, model:'test-model'};
                AI.llmBusy = true;
                AI.dailyBusy = false;
                AI.suggBusy = false;
                AI.renderBar();
                const status = document.querySelector('#chatAiStatus');
                const bot = document.querySelector('#chatAiBot .bot-antenna-tip');
                const active = {
                    text: status.textContent,
                    hidden: status.hidden,
                    working: document.querySelector('#chat').classList.contains('ai-working'),
                    animation: getComputedStyle(bot).animationName
                };
                AI.status = saved.status;
                AI.llmBusy = saved.llmBusy;
                AI.dailyBusy = saved.dailyBusy;
                AI.suggBusy = saved.suggBusy;
                AI.chatBusy = saved.chatBusy;
                AI.renderBar();
                return active;
            }""")
            assert indicator_state["text"] == "Обрабатываю запрос…", indicator_state
            assert not indicator_state["hidden"], indicator_state
            assert indicator_state["working"], indicator_state
            assert indicator_state["animation"] == "chat-ai-pulse", indicator_state
            expect(page.locator("#navItems .nav-item")).to_have_count(5)
            # The first optional module, independent from the five core navigation entries.
            page.locator('#moduleItems [data-v="finance"]').click()
            expect(page.locator('.fin-workspace')).to_be_visible(timeout=10000)
            page.locator('.fin-summary [data-fin="account"]').click()
            page.locator('#finName').fill("Тестовая карта")
            page.locator('#finOpening').fill("1000,25")
            page.locator('#finSave').click()
            expect(page.locator('.fin-account')).to_contain_text("Тестовая карта")
            main_account_id = next(x["id"] for x in api("modules/finance")["accounts"] if x["name"]=="Тестовая карта")
            # An unresolved imported row for another account must not hide this account's balance.
            api("modules/finance/accounts", {
                "id":"pending_cash","name":"Тестовые наличные","opening":250000,"archived":False,
            })
            # An account with an unverified opening balance must remain hidden without any pending row.
            api("modules/finance/accounts", {
                "id":"unverified_account","name":"Неподтверждённый счёт",
                "opening":50000,"opening_verified":False,"archived":False,
            })
            api("modules/finance/import", {
                "format":"lifegraph-finance-import","version":1,"currency":"RUB",
                "source":"browser_pending_account",
                "accounts":[{"id":"pending_cash","name":"Тестовые наличные"}],
                "categories":[],
                "rows":[{
                    "raw":{"row":1,"date":today,"category":"Прочее","note":"Отложенная тестовая строка",
                           "amount":1000,"type":"Расход","account":"Тестовые наличные"},
                    "operation":None,"reason":"Тестовая строка требует уточнения",
                }],
            })
            api("modules/finance/operations", {
                "id":"pending_account_operation","date":today,"kind":"expense","amount":100,
                "account_id":"pending_cash","category_id":"rule_exp_pitanie","note":"Операция по счёту с незавершённым импортом",
            })
            page.locator('#toolbar [data-fin="reload"]').click()
            main_card = page.locator('.fin-account').filter(has_text="Тестовая карта")
            pending_card = page.locator('.fin-account').filter(has_text="Тестовые наличные")
            unverified_card = page.locator('.fin-account').filter(has_text="Неподтверждённый счёт")
            expect(main_card.locator('b')).to_contain_text("1 000,25")
            expect(page.locator('.fin-analytics .fin-total')).to_contain_text("1 000,25")
            reconcile_link=page.locator('.fin-summary [data-fin="reconcile"]')
            expect(reconcile_link).to_have_count(1)
            assert reconcile_link.evaluate("(el)=>el.classList.contains('fin-inline-link')")
            expect(pending_card.locator('b')).to_have_text("—")
            expect(unverified_card.locator('b')).to_have_text("—")
            pending_operation=page.locator('#finOperations .fin-op').filter(has_text="Операция по счёту с незавершённым импортом")
            expect(pending_operation).to_contain_text("Остаток после операции: —")
            page.locator('[data-fin="new-op"][data-kind="expense"]').click()
            page.locator('#finDate').fill(today)
            page.locator('#finSource').select_option(main_account_id)
            page.locator('#finAmount').fill("25,10")
            category_picker=page.locator('#modal .fin-category-picker[data-fin-category-field="operationCategory"]')
            trigger=category_picker.locator('[data-fin-category-toggle]')
            trigger.focus()
            trigger.press("ArrowDown")
            expect(category_picker.locator('.fin-category-option:focus')).to_have_count(1)
            category_ids=category_picker.locator('.fin-category-option').evaluate_all(
                "els => els.map(el => el.dataset.finCategoryOption)"
            )
            page.keyboard.press("End")
            expect(category_picker.locator('.fin-category-option:focus')).to_have_attribute(
                "data-fin-category-option", category_ids[-1]
            )
            page.keyboard.press("Home")
            expect(category_picker.locator('.fin-category-option:focus')).to_have_attribute(
                "data-fin-category-option", category_ids[0]
            )
            page.keyboard.press("Escape")
            expect(trigger).to_have_attribute("aria-expanded", "false")
            trigger.click()
            picker_state=category_picker.evaluate("(p)=>{const m=p.querySelector('.fin-category-menu'),t=p.querySelector('[data-fin-category-toggle]');return {hidden:m.hidden,display:getComputedStyle(m).display,expanded:t.getAttribute('aria-expanded'),rect:[m.getBoundingClientRect().width,m.getBoundingClientRect().height]};}")
            assert not picker_state["hidden"] and picker_state["display"]!="none", picker_state
            expect(category_picker.locator('.fin-category-menu [data-fin-category-option]')).to_have_count(20)
            assert category_picker.locator('.fin-category-menu [data-fin-category-option]').evaluate_all(
                "els => els.every(el => !!el.querySelector('svg.fin-category-icon'))"
            )
            expected_icons=sorted(["food","child","parents","fuel","home","building","power","clothing","medical","paw","wrench","package","gift","book","phone","tools","cashout","wallet","adjust"])
            actual_icons=category_picker.locator('.fin-category-option[data-fin-category-option]:not([data-fin-category-option=""]) svg').evaluate_all(
                "(els)=>els.map(el=>el.dataset.icon).sort()"
            )
            assert actual_icons==expected_icons, actual_icons
            icon_dimensions=category_picker.locator('.fin-category-menu svg.fin-category-icon').evaluate_all(
                "els => els.map(el => { const r=el.getBoundingClientRect(), c=getComputedStyle(el); return {rect:[r.width,r.height],css:[c.width,c.height]}; })"
            )
            assert all(round(x["rect"][0])==20 and round(x["rect"][1])==20 for x in icon_dimensions), (
                "Finance category icons must render at 20x20 px: "+str(icon_dimensions)
            )
            category_picker.locator('[data-fin-category-option="rule_exp_pitanie"]').click()
            page.locator('#finNote').fill("Финансовая проверка")
            page.locator('#finNode').select_option("goal")
            with page.expect_response(lambda r:r.url.endswith("/api/modules/finance/operations") and r.request.method=="POST") as saved:
                page.locator('#finSave').click()
            assert saved.value.status==200, saved.value.text()
            expect(page.locator('#finOperations')).to_contain_text("Финансовая проверка")
            expect(page.locator('#finOperations')).to_contain_text("Остаток после операции: 975,15 ₽")
            # Operations can be filtered by an independent arbitrary date interval.
            today_date=datetime.date.fromisoformat(today)
            before_date=(today_date-datetime.timedelta(days=30)).isoformat()
            range_start=(today_date-datetime.timedelta(days=20)).isoformat()
            range_end=(today_date-datetime.timedelta(days=10)).isoformat()
            after_date=(today_date-datetime.timedelta(days=5)).isoformat()
            for ident,date,note in (
                ("period_before",before_date,"До периода"),
                ("period_inside",range_start,"В периоде"),
                ("period_after",after_date,"После периода"),
            ):
                api("modules/finance/operations",{
                    "id":ident,"date":date,"kind":"expense","amount":100,
                    "account_id":main_account_id,"category_id":"rule_exp_pitanie","note":note,
                })
            page.locator('#toolbar [data-fin="reload"]').click()
            # Date filters belong to the dedicated full-history screen, not the dashboard preview.
            page.locator('[data-fin="show-history"]').click()
            page.locator('#finDateFrom').fill(range_start)
            page.locator('#finDateTo').fill(range_end)
            expect(page.locator('#finOperations')).to_contain_text("В периоде")
            expect(page.locator('#finOperations')).not_to_contain_text("До периода")
            expect(page.locator('#finOperations')).not_to_contain_text("После периода")
            page.locator('#view [data-fin="clear-period"]').click()
            expect(page.locator('#finOperations')).to_contain_text("До периода")
            expect(page.locator('#finOperations')).to_contain_text("После периода")
            # Open-ended intervals are supported as well.
            page.locator('#finDateFrom').fill(range_start)
            expect(page.locator('#finOperations')).to_contain_text("В периоде")
            expect(page.locator('#finOperations')).to_contain_text("После периода")
            expect(page.locator('#finOperations')).not_to_contain_text("До периода")
            page.locator('#finDateFrom').fill("")
            page.locator('#finDateTo').fill(range_end)
            expect(page.locator('#finOperations')).to_contain_text("До периода")
            expect(page.locator('#finOperations')).to_contain_text("В периоде")
            expect(page.locator('#finOperations')).not_to_contain_text("После периода")
            page.locator('#view [data-fin="clear-period"]').click()
            # Date-filter fixtures are temporary; remove them so they do not
            # alter the ledger balances and operation counts checked below.
            period_ids={"period_before","period_inside","period_after"}
            for item in api("modules/finance")["operations"]:
                if item["id"] in period_ids:
                    deleted=api("modules/finance/operations",{
                        "id":item["id"],"revision":item["revision"],"delete":True,
                    })
            assert not period_ids.intersection(
                x["id"] for x in api("modules/finance")["operations"]
            )
            operation_state=api("modules/finance")["operations"]
            operation_state=next(x for x in operation_state if x["note"]=="Финансовая проверка")
            assert operation_state["amount"]==2510
            assert operation_state["balance_after"]==97515
            page.locator('#view [data-fin="back-dashboard"]').click()
            # Income operations may be categorized and the category can be changed later.
            created_income_category=api("modules/finance/categories",{
                "id":"category_salary_browser","name":"Зарплата (тест)","kind":"income","archived":False,
            })
            assert created_income_category["name"]=="Зарплата (тест)"
            page.locator('#toolbar [data-fin="reload"]').click()
            page.locator('[data-fin="new-op"][data-kind="income"]').click()
            income_picker=page.locator('#modal .fin-category-picker[data-fin-category-field="operationCategory"]')
            expect(income_picker).to_be_visible()
            expect(page.locator('.fin-income-no-category')).to_have_count(0)
            page.locator('#finDate').fill(today)
            page.locator('#finSource').select_option(main_account_id)
            page.locator('#finAmount').fill("100")
            income_picker.locator('[data-fin-category-toggle]').click()
            income_picker.locator('[data-fin-category-option="category_salary_browser"]').click()
            page.locator('#finNote').fill("Тестовый доход с категорией")
            with page.expect_response(lambda r:r.url.endswith("/api/modules/finance/operations") and r.request.method=="POST") as income_saved:
                page.locator('#finSave').click()
            assert income_saved.value.status==200, income_saved.value.text()
            income_operation=next(x for x in api("modules/finance")["operations"] if x["note"]=="Тестовый доход с категорией")
            assert income_operation["kind"]=="income"
            assert income_operation["category_id"]=="category_salary_browser"

            page.locator('#finOperations .fin-op').filter(has_text="Тестовый доход с категорией").click()
            expect(page.locator('#finCat')).to_have_value("category_salary_browser")
            income_picker=page.locator('#modal .fin-category-picker[data-fin-category-field="operationCategory"]')
            income_picker.locator('[data-fin-category-toggle]').click()
            income_picker.locator('[data-fin-category-option="rule_inc_korrektirovka"]').click()
            with page.expect_response(lambda r:r.url.endswith("/api/modules/finance/operations") and r.request.method=="POST") as income_updated:
                page.locator('#finSave').click()
            assert income_updated.value.status==200, income_updated.value.text()
            income_operation=next(x for x in api("modules/finance")["operations"] if x["id"]==income_operation["id"])
            assert income_operation["category_id"]=="rule_inc_korrektirovka"

            api("modules/finance/operations",{
                "id":income_operation["id"],"revision":income_operation["revision"],"delete":True,
            })
            category_state=api("modules/finance")["categories"]
            salary_category=next(x for x in category_state if x["id"]=="category_salary_browser")
            api("modules/finance/categories",{
                "id":salary_category["id"],"revision":salary_category["revision"],"delete":True,
            })
            page.locator('#toolbar [data-fin="reload"]').click()
            assert all(x["id"]!="category_salary_browser" for x in api("modules/finance")["categories"])
            assert all(x["id"]!=income_operation["id"] for x in api("modules/finance")["operations"])
            assert operation_state["node_id"]=="goal"
            page.locator('[data-fin="reconcile"]').click()
            page.locator('#finActualBalance').fill("12345,67")
            page.locator('#finSave').click()
            expect(page.locator('.fin-summary .fin-total')).to_contain_text("12\u00a0345,67", timeout=10000)
            finance_operations = api("modules/finance")["operations"]
            assert any(x["id"]=="pending_account_operation" for x in finance_operations)
            assert any(x["note"]=="Финансовая проверка" for x in finance_operations)
            assert not period_ids.intersection(x["id"] for x in finance_operations)
            assert api("modules/finance")["reconciliations"][0]["amount"]==1234567
            page.locator('[data-fin="new-op"][data-kind="expense"]').click()
            page.locator('#finDate').fill(today)
            page.locator('#finAmount').fill("10")
            category_picker=page.locator('#modal .fin-category-picker[data-fin-category-field="operationCategory"]')
            category_picker.locator('[data-fin-category-toggle]').click()
            category_picker.locator('[data-fin-category-option="rule_exp_pitanie"]').click()
            page.locator('#finSave').click()
            expect(page.locator('.fin-summary .fin-total')).to_contain_text("12\u00a0335,67",timeout=10000)
            page.locator('#globalSearch').fill("Финансовая проверка")
            expect(page.locator('#globalSearchResults .global-search-result').filter(has_text="Финансы")).to_be_visible()
            page.locator('#globalSearch').press("Escape")
            if page.locator('#panel [data-act="panelClose"]').count():
                page.locator('#panel [data-act="panelClose"]').click()
            page.locator('[data-v="settings"].nav-item').click()
            expect(page.locator(".fin-settings")).to_contain_text("Справочники доходов и расходов независимы")
            expect(page.locator('.fin-setting-category[data-kind="expense"]:not(.archived)')).to_have_count(19)
            expect(page.locator('.fin-setting-category[data-kind="income"]:not(.archived)')).to_have_count(3)
            page.locator('[data-fin-setting="add-category"][data-kind="expense"]').click()
            page.locator('#finName').fill("Категория браузерного теста")
            with page.expect_response(lambda r:r.url.endswith("/api/modules/finance/categories") and r.request.method=="POST") as category_created:
                page.locator('#finSave').click()
            assert category_created.value.status==200, category_created.value.text()
            category_row=page.locator(".fin-setting-category").filter(has_text="Категория браузерного теста")
            expect(category_row).to_be_visible()
            category_row.locator('[data-fin-setting="edit-category"]').click()
            page.locator('#finName').fill("Категория переименована")
            with page.expect_response(lambda r:r.url.endswith("/api/modules/finance/categories") and r.request.method=="POST") as category_renamed:
                page.locator('#finSave').click()
            assert category_renamed.value.status==200, category_renamed.value.text()
            category_row=page.locator(".fin-setting-category").filter(has_text="Категория переименована")
            expect(category_row).to_be_visible()
            page.once("dialog", lambda dialog: dialog.accept())
            category_row.locator('[data-fin-setting="delete-category"]').click()
            expect(page.locator(".fin-setting-category").filter(has_text="Категория переименована")).to_have_count(0)
            expect(page.locator('.fin-setting-category[data-kind="expense"]:not(.archived)')).to_have_count(19)
            expect(page.locator('.fin-setting-category[data-kind="income"]:not(.archived)')).to_have_count(3)
            page.locator('[data-module-toggle="finance"]').uncheck()
            expect(page.locator('#moduleItems [data-v="finance"]')).to_have_count(0)
            remaining_operations = api("modules/finance")["operations"]
            assert any(x["id"]=="pending_account_operation" for x in remaining_operations)
            assert any(x["note"]=="Финансовая проверка" for x in remaining_operations)
            assert any(x["kind"]=="expense" and x["amount"]==1000 and
                       x["date"]==today and x["account_id"]==main_account_id
                       for x in remaining_operations)
            page.reload()
            expect(page.locator('[data-module-toggle="finance"]')).not_to_be_checked()
            page.locator('[data-module-toggle="finance"]').check()
            page.locator('#moduleItems [data-v="finance"]').click()
            expect(page.locator('#finOperations')).to_contain_text("Финансовая проверка")
            page.locator('#navItems [data-v="overview"]').click()
            expect(page.locator("#navItems .nav-item svg.lg-glyph")).to_have_count(5)
            expect(page.locator("#viewTitle svg[data-icon=overview]")).to_be_visible()
            expect(page.locator(".ov-card .ov-head h3[data-lg-icon]")).to_have_count(4)
            expect(page.locator(".ov-card")).to_have_count(4)
            expect(page.locator(".ov-today,.ov-opening")).to_have_count(0)
            detail=page.locator(".ov-quick-entry")
            expect(detail.locator("h3[data-lg-icon=journal]")).to_be_visible()
            expect(detail.locator("#journalBox")).to_be_visible()
            expect(detail.locator("#recordType")).to_have_value("entry")
            expect(page.locator('#globalSearch')).to_be_visible()
            page.locator('#globalSearch').fill("Проверить проект")
            expect(page.locator('#globalSearchResults .global-search-result').filter(has_text="Проверить проект").first).to_be_visible()
            page.locator('#globalSearch').press("Escape")
            expect(page.locator('#globalSearchResults')).not_to_be_visible()
            expect(page.locator(".ov-action-card,.ov-habit-block,.ov-now-card,.ov-upcoming-card,.ov-events-card,.ov-state-card")).to_have_count(0)
            expect(page.locator(".ov-goals-card")).to_be_visible()
            expect(page.locator(".ov-inbox-card")).to_be_visible()
            expect(page.locator('.ov-rocket-panel .day-create-rocket')).to_have_count(1)
            assert page.evaluate("()=>{const r=document.documentElement;const old=r.dataset.theme;try{r.dataset.theme='light';const light=getComputedStyle(r).getPropertyValue('--bad').trim();r.dataset.theme='dark';const dark=getComputedStyle(r).getPropertyValue('--bad').trim();return light==='#bc571c'&&dark==='#f39a50'&&displaySphereColor('#d6455d')==='#c56a28'&&displaySphereColor('#ff0000')==='#c56a28'&&displaySphereColor('#2f9e6b')==='#2f9e6b';}finally{r.dataset.theme=old;}}")
            expect(page.locator('.ov-rocket-panel [data-act="new"]')).to_have_count(0)
            expect(page.locator('.ov-rocket-panel')).to_contain_text("Shift + щелчок мышью")
            expect(page.locator('.ov-rocket-panel .day-create-rocket')).to_be_visible()
            assert page.evaluate("()=>{const r=document.documentElement;const old=r.dataset.theme;const b=document.querySelector('#recordAdd');try{return ['dark','light'].every(theme=>{r.dataset.theme=theme;const c=getComputedStyle(b);return c.backgroundColor==='rgba(0, 0, 0, 0)' && c.borderTopWidth==='2px' && c.borderTopColor===(theme==='dark'?'rgb(148, 118, 66)':'rgb(88, 153, 184)');});}finally{r.dataset.theme=old;}}")
            overview_rocket=page.locator('.ov-rocket-panel .day-create-rocket')
            expect(overview_rocket).to_be_visible()
            expect(overview_rocket).to_have_attribute("data-due",today)
            expect(overview_rocket.locator('svg.day-rocket-raster')).to_be_visible()
            expect(overview_rocket.locator('svg.day-rocket-raster')).to_have_attribute("viewBox","0 0 287 287")
            overview_rocket.click()
            expect(page.locator('#modal .node-create-types [data-t="action"]')).to_have_class("on")
            page.locator('#modal [data-close]').click()
            overview_rocket.click(modifiers=["Shift"])
            expect(page.locator('#dayPlanText')).to_be_visible()
            page.locator('#dayPlanText').fill("Действие из списка 1\nДействие из списка 2")
            page.locator('#dayPlanSave').click()
            expect(page.locator('#saveState')).to_contain_text("Сохранено на сервере",timeout=10000)
            listed=[n for n in api("state")["nodes"] if n["title"].startswith("Действие из списка")]
            assert len(listed)==2 and all(n["type"]=="action" and n["due"]==today for n in listed), listed
            expect(page.locator(".ov-action-card")).to_have_count(0)
            expect(page.locator(".ov-events-card,.ov-events")).to_have_count(0)
            expect(detail.locator('[data-lg-icon="metrics"]')).to_have_count(0)
            expect(page.locator('#journalBox')).to_have_count(1)
            detail.locator("#journalBox").focus()
            expect(page.locator('#journalBox')).to_be_focused()
            expect(page.locator(".ov-intentions-grid > .ov-grid-block")).to_have_count(4)
            expect(page.locator(".ov-main-column,.ov-capture-row,.ov-orient")).to_have_count(0)
            expect(page.locator(".ov-grid-block .ov-drag-handle")).to_have_count(4)
            assert page.locator(".ov-intentions-grid").evaluate("""el=>{
                const bounds=el.getBoundingClientRect();
                const get=id=>el.querySelector('[data-ov-block="'+id+'"]').getBoundingClientRect();
                const input=get("quick-entry"),action=get("quick-action"),goals=get("goals"),inbox=get("inbox");
                return Math.abs(input.top-action.top)<3
                    && Math.abs((action.left-input.right)-parseFloat(getComputedStyle(el).columnGap))<3
                    && goals.top>input.bottom
                    && Math.abs((inbox.left-goals.right)-parseFloat(getComputedStyle(el).columnGap))<3
                    && Math.abs(inbox.top-bounds.top)<3
                    && Math.abs(inbox.bottom-bounds.bottom)<3;
            }""")
            expect(page.locator(".ov-hero h2")).not_to_contain_text("Моя жизнь")
            expect(page.locator(".ov-hero h2")).to_contain_text(str(datetime.date.today().year))
            expect(page.locator(".ov-now-card,.ov-upcoming-card,.ov-events-card,.ov-state-card")).to_have_count(0)
            for width,height in [(1440,900),(1366,768),(1600,790)]:
                page.set_viewport_size({"width":width,"height":height})
                assert page.locator("#view").evaluate("(el)=>el.scrollHeight <= el.clientHeight+2"), (width,height)
                assert page.locator(".ov-intentions-grid").evaluate("""el=>{
                    const bounds=el.getBoundingClientRect();
                    return [...el.querySelectorAll('.ov-grid-block')].every(c=>{
                        const r=c.getBoundingClientRect();
                        return r.height>0 && r.left>=bounds.left-2 && r.right<=bounds.right+2
                            && r.top>=bounds.top-2 && r.bottom<=bounds.bottom+2;
                    });
                }"""), (width,height)
                assert page.locator(".ov-dashboard").evaluate("""el=>{
                    const bounds=document.querySelector('#view').getBoundingClientRect();
                    return [...el.querySelectorAll('.ov-card')].every(c=>{
                        const r=c.getBoundingClientRect();
                        return r.height>0 && r.bottom<=bounds.bottom+2 && r.top>=bounds.top-2;
                    });
                }"""), (width,height)
            page.set_viewport_size({"width":1440,"height":900})
            expect(page.locator(".ov-inbox")).to_have_count(0)
            expect(page.locator(".ov-life-card,.ov-state-card")).to_have_count(0)
            page.locator('#nav [data-v="settings"]').click()
            expect(page.locator('.ov-life-setting-name svg[data-icon="work"]')).to_be_visible()
            expect(page.locator('#uiFontSelect')).to_have_value('system')
            expect(page.locator('#uiFontSizeSelect')).to_have_value('14')
            page.locator('#uiFontSelect').select_option('arial')
            page.locator('#uiFontSizeSelect').select_option('16')
            expect(page.locator('body')).to_have_css('font-size','16px')
            assert page.locator('body').evaluate("(el)=>getComputedStyle(el).fontFamily.toLowerCase().startsWith('arial')")
            assert float(page.locator('#viewTitle').evaluate("(el)=>parseFloat(getComputedStyle(el).fontSize)")) > 19
            expect(page.locator('#saveState')).to_contain_text("Сохранено на сервере",timeout=10000)
            assert api("state")["settings"]["uiFont"]=="arial"
            assert api("state")["settings"]["uiFontSize"]==16
            page.reload()
            expect(page.locator('#uiFontSelect')).to_have_value('arial')
            expect(page.locator('#uiFontSizeSelect')).to_have_value('16')
            expect(page.locator('body')).to_have_css('font-size','16px')
            page.locator('[data-act="fontReset"]').click()
            expect(page.locator('#uiFontSelect')).to_have_value('system')
            expect(page.locator('body')).to_have_css('font-size','14px')
            expect(page.locator('h3[data-lg-icon="server"]')).to_be_visible()
            page.locator('[data-ch="lifeMapMode"][data-id="sphere"]').select_option("priority")
            expect(page.locator("#saveState")).to_contain_text("Сохранено на сервере",timeout=10000)
            assert api("state")["settings"]["lifeMapModes"]["sphere"]=="priority"
            page.locator('#navItems [data-v="overview"]').click()
            assert api("state")["settings"]["lifeMapModes"]["sphere"]=="priority"
            expect(page.locator(".ov-life-card,.ov-state-card,.ov-events")).to_have_count(0)
            expect(page.locator('.ov-quick-entry [data-lg-icon="metrics"]')).to_have_count(0)
            page.locator("#journalBox").fill("Свободная мысль <не разметка>")
            page.locator("#journalBox").press("Control+Enter")
            expect(page.locator(".ov-inbox-card .ov-record-card").filter(has_text="Свободная мысль")).to_contain_text("Свободная мысль <не разметка>")
            expect(page.locator("#saveState")).to_contain_text("Сохранено на сервере",timeout=10000)
            assert api("state")["inbox"][0]["text"]=="Свободная мысль <не разметка>"
            note_card=page.locator(".ov-inbox-card .ov-record-card").filter(has_text="Свободная мысль")
            record_font=note_card.locator(".ov-record-text").evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
            root_font=page.locator("html").evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
            assert record_font >= root_font - 0.1, (record_font,root_font)
            note_card.locator(".ov-record-open").click()
            expect(page.locator("#inboxEditText")).to_have_value("Свободная мысль <не разметка>")
            page.locator('#recordNodeOptions input[value="sphere"]').check()
            page.locator('#inboxEditSave').click()
            expect(page.locator(".ov-inbox-card .ov-record-card").filter(has_text="Свободная мысль")).to_contain_text("Работа")
            note_id=next(x["id"] for x in api("state")["inbox"] if x["text"]=="Свободная мысль <не разметка>")
            note_card=page.locator(".ov-inbox-card .ov-record-card").filter(has_text="Свободная мысль")
            expect(note_card.locator(".ov-record-open")).to_have_count(1)
            expect(note_card.locator("select, .record-link-button, .record-unlink, [data-ov-field]")).to_have_count(0)
            assert note_id not in api("state")["settings"].get("overviewItems",{})
            page.reload()
            note_card=page.locator(".ov-inbox-card .ov-record-card").filter(has_text="Свободная мысль")
            expect(note_card.locator(".ov-record-open")).to_have_count(1)
            expect(note_card.locator("select, .record-link-button, .record-unlink, [data-ov-field]")).to_have_count(0)
            note_card.locator(".ov-record-open").click()
            expect(page.locator("#inboxEditText")).to_have_value("Свободная мысль <не разметка>")
            page.locator('#modal [data-close]').click()
            page.locator('#journalBox').fill("Длинная запись "+("очень длинный текст " * 40))
            page.locator('#recordAdd').click()
            long_row=page.locator('.ov-inbox-card .ov-record-card').filter(has_text="Длинная запись")
            preview=long_row.locator('.ov-record-text')
            expect(preview).to_contain_text("Длинная запись")
            assert len(long_row.locator('.ov-record-open').get_attribute("title")) > 500
            assert long_row.is_visible()
            preview.click()
            expect(page.locator('#inboxEditText')).to_have_value("Длинная запись "+("очень длинный текст " * 40).rstrip())
            page.locator('#inboxDelete').click()
            page.locator('#toolbar [data-v="today"]').click()
            expect(page.locator('.day-metrics')).to_have_count(1)
            expect(page.locator('.day-metrics [data-act="metric"][data-id="prod"][data-v=""]')).to_have_text("8")
            page.locator('[data-act="check"][data-id="task"][data-r="done"]').click()
            page.locator('#navItems [data-v="overview"]').click()
            expect(page.locator('.ov-action-card,.ov-events-card,.ov-events')).to_have_count(0)
            expect(page.locator("#saveState")).to_contain_text("Сохранено на сервере",timeout=10000)
            page.locator('#toolbar [data-v="journal"]').click()
            expect(page.locator('.day-detail-card [data-lg-icon="metrics"]')).to_have_count(0)
            expect(page.locator('.personal-record').first).to_contain_text("Свободная мысль")
            page.locator('#journalBox').fill("Вторая запись дня")
            page.locator('#recordType').select_option('idea')
            page.locator('#recordAdd').click()
            expect(page.locator('#journalBox')).to_have_value('')
            expect(page.locator('.record-day-list')).to_contain_text("Вторая запись дня")
            entry=page.locator('.record-day-list .personal-record').filter(has_text="Вторая запись дня")
            entry.locator('.record-category').select_option('discovery')
            entry.locator('.record-text').click()
            page.locator('#recordNodeOptions input[value="sphere"]').check()
            page.locator('#inboxEditSave').click()
            expect(entry).to_contain_text("Работа")
            expect(page.locator("#saveState")).to_contain_text("Сохранено на сервере",timeout=10000)
            new=next(x for x in api("state")["inbox"] if x["text"]=="Вторая запись дня")
            assert new["type"]=="discovery" and new["nodeIds"]==["sphere"] and new["date"]==today
            # Remove fixture note before the subsequent existing reflection scenario.
            entry.locator('.record-text').click()
            page.locator('#inboxDelete').click()
            page.locator('#navItems [data-v="knowledge"]').click()
            page.locator('[data-act="knowledgeMode"][data-v="inbox"]').click()
            expect(page.locator("#knowledgeItems")).to_contain_text("Свободная мысль")
            page.locator("#knowledgeSearch").fill("несуществующий")
            expect(page.locator("#knowledgeItems")).to_contain_text("Записи не найдены")
            page.locator("#knowledgeSearch").fill("")
            page.locator('#knowledgeItems .record-text').filter(has_text="Свободная мысль").click()
            page.locator("#inboxEditText").fill("Уточнённая мысль")
            page.locator("#inboxEditSave").click()
            expect(page.locator("#knowledgeItems")).to_contain_text("Уточнённая мысль")
            page.locator('#navItems [data-v="overview"]').click()
            expect(page.locator(".ov-inbox-card .ov-record-card").filter(has_text="Уточнённая мысль")).to_contain_text("Уточнённая мысль")
            page.locator('#navItems [data-v="reflection"]').click()
            expect(page.locator(".lg-thought")).to_contain_text("Уточнённая мысль")
            expect(page.locator('.lg-library h3[data-lg-icon="reflection"]')).to_be_visible()
            # Convert a thought once, preserving the original and its existing associations.
            assert page.locator('.lg-reflection-workspace').evaluate("el=>{const a=el.children[0].getBoundingClientRect().width,b=el.children[1].getBoundingClientRect().width;return a/b>0.7}")
            thought=page.locator('.lg-thought-row').filter(has_text="Уточнённая мысль")
            wand=thought.locator('[data-act="convertThought"]')
            expect(wand.locator('svg[data-icon="wand"]')).to_be_visible()
            rid=wand.get_attribute("data-id")
            expect(page.locator('#saveState')).to_contain_text("Сохранено на сервере",timeout=10000)
            original=next(x for x in api("state")["inbox"] if x["id"]==rid)
            assert original["text"]=="Уточнённая мысль", original
            wand.click()
            expect(wand).to_have_class(__import__('re').compile("converted"))
            expect(page.locator('#saveState')).to_contain_text("Сохранено на сервере",timeout=10000)
            st=api("state")
            converted=[n for n in st["nodes"] if n.get("sourceRecordId")==rid]
            assert len(converted)==1 and converted[0]["type"]=="element" and converted[0]["desc"]==original["text"], (converted,original)
            nid=converted[0]["id"]
            stored=next(x for x in st["inbox"] if x["id"]==rid)
            assert stored["text"]==original["text"] and stored["date"]==original["date"] and set(stored["nodeIds"])==set(original.get("nodeIds",[]))|{nid}
            page.locator('[data-act="panelClose"]').click()
            page.reload()
            expect(page.locator('.lg-thought-row').filter(has_text="Уточнённая мысль").locator('[data-act="convertThought"]')).to_have_class(__import__('re').compile("converted"))
            page.locator('.lg-thought-row').filter(has_text="Уточнённая мысль").locator('[data-act="convertThought"]').click()
            expect(page.locator('#cy')).to_be_visible()
            assert page.evaluate("(id)=>Graph.cy.getElementById(id).selected() && !Graph.cy.getElementById(id).hasClass('filtered')",nid)
            assert len([n for n in api("state")["nodes"] if n.get("sourceRecordId")==rid])==1
            page.locator('[data-act="panelClose"]').click()
            page.locator('#navItems [data-v="reflection"]').click()

            expect(page.locator('.lg-main h3[data-lg-icon="ai"]')).to_be_visible()
            page.locator("#reflectionConclusion").fill("Личный вывод без ИИ")
            page.locator("#reflectionSave").click()
            expect(page.locator(".lg-result")).to_contain_text("Личный вывод без ИИ")
            expect(page.locator("#saveState")).to_contain_text("Сохранено на сервере",timeout=10000)
            assert any(x["text"]=="Личный вывод без ИИ" for x in api("state")["discoveries"])
            page.locator('#navItems [data-v="overview"]').click()
            discovery_card=page.locator('.ov-inbox-card .ov-discovery-card').filter(has_text="Личный вывод без ИИ")
            expect(discovery_card).to_contain_text("Личный вывод без ИИ")
            expect(discovery_card.locator(".ov-record-open")).to_have_count(1)
            expect(discovery_card.locator("select, button:not(.ov-record-open), [data-ov-field]")).to_have_count(0)
            discovery_card.locator(".ov-record-open").click()
            expect(page.locator("#discEditText")).to_have_value("Личный вывод без ИИ")
            page.locator('#modal [data-close]').click()
            page.reload()
            page.locator('#navItems [data-v="reflection"]').click()
            expect(page.locator(".lg-result")).to_contain_text("Личный вывод без ИИ")
            page.locator('#navItems [data-v="development"]').click()
            expect(page.locator(".lg-main")).to_contain_text("Создайте первый навык")
            expect(page.locator('.lg-library h3[data-lg-icon="skill"]')).to_be_visible()
            # External web chat: no API, no network access to a provider in the test.
            page.locator('#navItems [data-v="reflection"]').click()
            page.locator('#workspaceAIMode').select_option("external")
            page.locator('#reflectionQuestion').fill("Вопрос о мысли")
            page.locator('#reflectionAsk').click()
            expect(page.locator('#externalPrompt')).to_have_value(__import__('re').compile("Уточнённая мысль"))
            expect(page.locator('#externalPrompt')).to_have_value(__import__('re').compile("Личный вывод без ИИ"))
            page.locator('#externalProvider').select_option("claude")
            expect(page.locator('#externalOpen')).to_have_attribute("href","https://claude.ai/")
            page.locator('#externalReply').fill("Ответ наставника <script>не исполняется</script>")
            page.locator('#externalAccept').click()
            expect(page.locator('.lg-ai-reply')).to_contain_text("Ответ наставника <script>не исполняется</script>")
            expect(page.locator('#saveState')).to_contain_text("Сохранено на сервере",timeout=10000)
            assert any(x["source"].startswith("Ответ внешнего ИИ · Рефлексия") and "Claude" in x["source"] for x in api("state")["discoveries"])
            # New skill fixture only after the empty-skill scenario above.
            api("sync",{"nodes":{"upsert":[{"id":"skill","type":"skill","title":"Системное мышление","desc":"Научиться анализировать причины","level":2,"targetLevel":4}]},
                "inbox":{"upsert":[{"id":"skill-note","text":"Предыдущая тренировка причинных связей","date":today,"type":"thought","t":1000,"updated":1000,"nodeIds":["skill"]}]}})
            page.reload()
            page.locator('#navItems [data-v="development"]').click()
            expect(page.locator('.lg-main')).to_contain_text("Системное мышление")
            page.locator('#workspaceAIMode').select_option("external")
            page.locator('#skillPractice').fill("Хочу отработать причинность")
            page.locator('#skillTask').click()
            prompt=page.locator('#externalPrompt').input_value()
            assert "Системное мышление" in prompt and "Предыдущая тренировка" in prompt and "Самооценка уровня: 2" in prompt
            expect(page.locator('#externalProvider')).to_have_value("claude")
            page.locator('#externalReply').fill("Упражнение: проверь альтернативную причину.")
            page.locator('#externalAccept').click()
            expect(page.locator('.lg-ai-reply')).to_contain_text("Упражнение")
            expect(page.locator('#saveState')).to_contain_text("Сохранено на сервере",timeout=10000)
            assert any(x["source"]=="Ответ внешнего ИИ · Практика навыка · Claude" and x["nodeIds"]==["skill"] for x in api("state")["discoveries"])
            page.reload()
            page.locator('#workspaceAIMode').select_option("external")
            page.locator('#skillPractice').fill("Мой ответ")
            page.locator('#skillFeedback').click()
            assert "Упражнение: проверь альтернативную причину." in page.locator('#externalPrompt').input_value()
            page.locator('#modal [data-close]').click()
            # Practice materials (including existing records) are not daily events.
            page.locator('#skillConclusion').fill("Личный результат тренировки навыка")
            page.locator('#skillSave').click()
            expect(page.locator('.lg-result').filter(has_text="Личный результат тренировки навыка")).to_be_visible()
            expect(page.locator('#saveState')).to_contain_text("Сохранено на сервере",timeout=10000)
            practice=next(x for x in api("state")["discoveries"] if x["text"]=="Личный результат тренировки навыка")
            assert practice["source"]=="Практика навыка" and practice["nodeIds"]==["skill"]
            page.locator('.lg-result').filter(has_text="Личный результат тренировки навыка").locator('[data-act="discoveryEdit"]').click()
            expect(page.locator('#discSource')).to_have_attribute("readonly","")
            page.locator('#discSave').click()
            page.locator('#navItems [data-v="overview"]').click()
            expect(page.locator('.ov-inbox-card')).not_to_contain_text("Личный результат тренировки навыка")
            expect(page.locator('.ov-inbox-card')).not_to_contain_text("Упражнение: проверь альтернативную причину.")
            expect(page.locator('.ov-events-card,.ov-events')).to_have_count(0)
            page.locator('#toolbar [data-v="journal"]').click()
            page.locator('#jSearch').fill("Личный результат тренировки навыка")
            expect(page.locator('#view')).not_to_contain_text("Личный результат тренировки навыка",timeout=5000)
            page.locator('#jSearch').fill("Предыдущая тренировка причинных связей")
            expect(page.locator('#view .personal-record').filter(has_text="Предыдущая тренировка причинных связей").first).to_be_visible()
            expect(page.locator('.day-detail-card .personal-record').filter(has_text="Предыдущая тренировка причинных связей")).to_be_visible()
            page.locator('#jSearch').fill("")
            page.locator('#navItems [data-v="knowledge"]').click()
            page.locator('[data-act="knowledgeMode"][data-v="discoveries"]').click()
            expect(page.locator('#knowledgeItems')).not_to_contain_text("Личный результат тренировки навыка")
            expect(page.locator('#knowledgeItems')).not_to_contain_text("Упражнение: проверь альтернативную причину.")
            page.locator('#navItems [data-v="development"]').click()
            expect(page.locator('.lg-result').filter(has_text="Личный результат тренировки навыка")).to_be_visible()
            expect(page.locator('.lg-result').filter(has_text="Упражнение: проверь альтернативную причину.")).to_be_visible()
            page.locator('#navItems [data-v="overview"]').click()
            page.locator('#toolbar [data-v="today"]').click()
            expect(page.locator("#journalBox")).to_be_visible()
            rocket=page.locator('#view .day-create-rocket')
            expect(rocket).to_be_visible()
            expect(rocket.locator('svg.day-rocket-raster')).to_be_visible()
            assert rocket.evaluate("(el)=>{const r=el.getBoundingClientRect();return r.width===r.height&&r.width>=44}")
            rocket.click()
            expect(page.locator('#modal .dlg')).to_be_visible()
            for kind in ("goal","action","sphere","habit","skill","metric","element"):
                expect(page.locator('#modal .node-create-types [data-t="'+kind+'"]')).to_be_visible()
            page.locator('#modal [data-t="sphere"]').click()
            expect(page.locator('#modal [data-t="sphere"]')).to_have_class("on")
            page.locator('#modal [data-close]').click()
            rocket.click()
            expect(page.locator('#modal [data-t="action"]')).to_have_class("on")
            page.locator('#cTitle').fill("Действие через ракету")
            page.locator('#cOk').click()
            expect(page.locator('#saveState')).to_contain_text("Сохранено на сервере",timeout=10000)
            created=[n for n in api("state")["nodes"] if n["title"]=="Действие через ракету"]
            assert len(created)==1 and created[0]["type"]=="action" and created[0]["due"]==today
            page.locator('[data-act="panelClose"]').click()
            page.locator('#navItems [data-v="graph"]').click()
            expect(page.locator("#cy")).to_be_visible()
            page.locator('#navItems [data-v="overview"]').click()
            page.set_viewport_size({"width":800,"height":900})
            assert page.locator(".ov-layout").evaluate("(el)=>el.scrollWidth <= el.clientWidth+2")
            # The removed legacy #cloudQuick control is not part of the current UI.
            assert not errors, errors
            browser.close()
        print("Browser acceptance passed")
    finally:
        server.terminate()
        server.wait(timeout=15)
