"""Focused browser acceptance for the redesigned Overview page only.

Runs against an isolated temporary database. It deliberately does not visit
or test unrelated modules such as Finance.
"""
import datetime
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright, expect


ROOT = Path(__file__).resolve().parents[2]
URL = "http://127.0.0.1:8898/"
today = datetime.date.today().isoformat()
yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()


def api(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        URL + "api/" + path,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"API {path} returned HTTP {error.code}: {detail}") from error


with tempfile.TemporaryDirectory() as work:
    server = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "backend/run.py"),
            "--data",
            work,
            "--port",
            "8898",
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

        # Minimal graph fixture for the Overview cards and state indicators.
        api(
            "sync",
            {
                "nodes": {
                    "upsert": [
                        {"id": "sphere", "type": "sphere", "title": "Работа"},
                        {
                            "id": "task",
                            "type": "action",
                            "title": "Проверить проект",
                            "status": "active",
                            "due": today,
                        },
                        {
                            "id": "habit",
                            "type": "habit",
                            "title": "Читать по 10 минут",
                            "status": "active",
                        },
                        {
                            "id": "goal",
                            "type": "goal",
                            "title": "Развитие проекта",
                            "status": "active",
                            "deadline": today,
                        },
                        *[
                            {
                                "id": f"goal-{index}",
                                "type": "goal",
                                "title": f"Долгосрочная цель {index}",
                                "status": "active",
                                "deadline": (datetime.date.today() + datetime.timedelta(days=index)).isoformat(),
                            }
                            for index in range(2, 11)
                        ],
                        {
                            "id": "prod",
                            "type": "metric",
                            "title": "Продуктивность",
                            "kind": "scale",
                            "unit": "балл",
                        },
                        {
                            "id": "health",
                            "type": "metric",
                            "title": "Самочувствие",
                            "kind": "scale",
                            "unit": "балл",
                        },
                    ]
                },
                "edges": {
                    "upsert": [
                        {
                            "id": "goal-sphere",
                            "source": "goal",
                            "target": "sphere",
                            "type": "part",
                            "weight": 1,
                        }
                    ]
                },
                "journal": {"upsert": {today: {"text": "Запись для обзора"}}},
                "inbox": {
                    "upsert": [
                        {
                            "id": "event-error",
                            "text": "Тестовая запись с типом ошибки",
                            "date": today,
                            "type": "error",
                            "t": int(time.time() * 1000) + 100,
                            "updated": int(time.time() * 1000) + 100,
                            "nodeIds": [],
                        },
                        {
                            "id": "old-now",
                            "text": "Мысль из прежнего блока Сейчас",
                            "date": today,
                            "type": "thought",
                            "t": int(time.time() * 1000) + 120,
                            "updated": int(time.time() * 1000) + 120,
                            "nodeIds": [],
                        },
                        {
                            "id": "old-soon",
                            "text": "Мысль из прежнего блока Ближайшие планы",
                            "date": today,
                            "type": "thought",
                            "t": int(time.time() * 1000) + 110,
                            "updated": int(time.time() * 1000) + 110,
                            "nodeIds": [],
                        },
                        *[
                            {
                                "id": f"inbox-{index}",
                                "text": f"Входящая мысль {index}: проверить и уточнить содержание",
                                "date": today,
                                "type": "thought",
                                "t": int(time.time() * 1000) + index,
                                "updated": int(time.time() * 1000) + index,
                                "nodeIds": [],
                            }
                            for index in range(1, 11)
                        ]
                    ]
                },
                "metricValues": {
                    "upsert": [
                        ["prod", yesterday, 6],
                        ["prod", today, 8],
                        ["health", yesterday, 7],
                    ]
                },
                "settings": {
                    "theme": "dark",
                    "overviewItems": {
                        "old-now": {"horizon": "now"},
                        "old-soon": {"horizon": "soon"},
                    },
                },
            },
        )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(URL)

            expect(page.locator(".ov-dashboard")).to_be_visible(timeout=15000)
            page.wait_for_function("() => !AI.checking", timeout=10000)

            # Only the quick-entry pair, long-term goals and inbox remain.
            expect(page.locator("#navItems .nav-item")).to_have_count(5)
            expect(page.locator("#viewTitle svg[data-icon=overview]")).to_be_visible()
            expect(page.locator(".ov-card")).to_have_count(4)
            expect(page.locator(".ov-card .ov-head h3[data-lg-icon]")).to_have_count(4)
            expect(page.locator(".ov-today,.ov-opening,.ov-now-card,.ov-upcoming-card,.ov-events-card,.ov-state-card")).to_have_count(0)

            grid = page.locator(".ov-intentions-grid")
            quick_entry = page.locator(".ov-quick-entry")
            rocket_panel = page.locator(".ov-rocket-panel")
            expect(quick_entry.locator("h3[data-lg-icon=journal]")).to_be_visible()
            expect(quick_entry.locator("#journalBox")).to_be_visible()
            expect(quick_entry.locator("#recordType")).to_have_value("entry")
            expect(rocket_panel.locator(".day-create-rocket")).to_have_count(1)
            expect(rocket_panel).to_contain_text("Shift + щелчок мышью")

            goals_card = page.locator(".ov-goals-card")
            inbox_card = page.locator(".ov-inbox-card")
            expect(goals_card).to_contain_text("Развитие проекта")
            expect(goals_card).to_contain_text("Долгосрочная цель 2")
            expect(goals_card.locator(".ov-goal-item")).to_have_count(8)
            expect(goals_card.locator(".ov-count")).to_have_text("10 целей")
            expect(inbox_card).to_contain_text("Тестовая запись с типом ошибки")
            expect(inbox_card).to_contain_text("Входящая мысль 10")
            expect(inbox_card).to_contain_text("Мысль из прежнего блока Сейчас")
            expect(inbox_card).to_contain_text("Мысль из прежнего блока Ближайшие планы")
            expect(inbox_card.locator(".ov-record-card")).to_have_count(8)
            expect(inbox_card.locator(".ov-count")).to_have_text("13 записей")

            error_card = inbox_card.locator(".ov-record-card").filter(
                has_text="Тестовая запись с типом ошибки"
            )
            expect(error_card.locator(".ov-record-open")).to_have_count(1)
            expect(error_card.locator("select, button:not(.ov-record-open), a, [data-ov-field]")).to_have_count(0)
            error_card.locator(".ov-record-open").click()
            expect(page.locator("#inboxEditText")).to_have_value("Тестовая запись с типом ошибки")
            page.locator("#modal [data-close]").click()

            goal_row = goals_card.locator(".ov-goal-item").filter(has_text="Развитие проекта")
            expect(goal_row.locator("select, [data-ov-field], button:not(.ov-node-open)")).to_have_count(0)
            expect(goal_row.locator(".ov-goal-progress")).to_be_visible()
            goal_row.locator(".ov-goal-open").click()
            expect(page.locator('#panel input[data-ch="title"]')).to_have_value("Развитие проекта")
            page.locator('#panel [data-act="panelClose"]').click()

            # The starting layout keeps the input/action pair in the left zone,
            # goals below them, and Inbox as a full-height right column.
            expect(grid.locator(".ov-grid-block")).to_have_count(4)
            assert grid.evaluate(
                """el => {
                    const bounds = el.getBoundingClientRect();
                    const get = id => el.querySelector('[data-ov-block="' + id + '"]').getBoundingClientRect();
                    const input = get("quick-entry"), action = get("quick-action");
                    const goals = get("goals"), inbox = get("inbox");
                    const ratio = r => r.width / bounds.width;
                    return Math.abs(input.top - action.top) < 3
                        && Math.abs(input.bottom - action.bottom) < 3
                        && Math.abs((action.left - input.right) - parseFloat(getComputedStyle(el).columnGap)) < 3
                        && ratio(input) > .35 && ratio(input) < .40
                        && ratio(action) > .18 && ratio(action) < .23
                        && Math.abs(goals.left - bounds.left) < 3
                        && goals.top > input.bottom
                        && Math.abs((inbox.left - goals.right) - parseFloat(getComputedStyle(el).columnGap)) < 3
                        && Math.abs(inbox.top - bounds.top) < 3
                        && Math.abs(inbox.bottom - bounds.bottom) < 3
                        && Math.abs(goals.bottom - inbox.bottom) < 3;
                }"""
            ), "Initial magnetic-grid placement is incorrect"

            # Common desktop sizes: no page scroll, no nested list scrolling,
            # and all visible records stay within their cards.
            for width, height in [(1440, 900), (1366, 768), (1600, 790)]:
                page.set_viewport_size({"width": width, "height": height})
                assert page.locator("#view").evaluate(
                    "el => el.scrollHeight <= el.clientHeight + 2"
                ), (width, height, "unexpected page-level vertical scrolling")
                assert page.locator(".ov-dashboard").evaluate(
                    """el => {
                        const bounds = document.querySelector("#view").getBoundingClientRect();
                        return [...el.querySelectorAll(".ov-card")].every(card => {
                            const r = card.getBoundingClientRect();
                            return r.height > 0
                                && r.bottom <= bounds.bottom + 2
                                && r.top >= bounds.top - 2;
                        });
                    }"""
                ), (width, height, "a dashboard card is outside the visible workspace")
                list_metrics = page.locator(".ov-card-list").evaluate_all(
                    """els => els.map(list => {
                        const bounds = list.getBoundingClientRect();
                        const children = [...list.children].map(child => {
                            const r = child.getBoundingClientRect();
                            return {height: Math.round(r.height), bottom: Math.round(r.bottom),
                                overflow: Math.round(r.bottom - bounds.bottom)};
                        });
                        return {block: list.closest(".ov-grid-block")?.dataset.ovBlock,
                            overflowY: getComputedStyle(list).overflowY,
                            height: Math.round(bounds.height), scrollHeight: list.scrollHeight,
                            children};
                    })"""
                )
                assert all(item["overflowY"] == "visible" and
                           all(child["overflow"] <= 2 for child in item["children"])
                           for item in list_metrics), (width, height, "record lists must fit without inner scrolling", list_metrics)

            # Drag a block by its dedicated handle. The layout snaps to the
            # grid, repacks the remaining cards, and persists the new order.
            initial_order = grid.get_attribute("data-order")
            page.locator(".ov-quick-entry .ov-drag-handle").drag_to(
                page.locator(".ov-goals-card")
            )
            page.wait_for_function(
                """initial => {
                    const grid = document.querySelector("#ovBlockGrid");
                    return grid && grid.dataset.order !== initial;
                }""",
                arg=initial_order,
                timeout=5000,
            )
            reordered = grid.get_attribute("data-order").split(",")
            assert len(reordered) == 4 and len(set(reordered)) == 4, reordered
            expect(page.locator("#saveState")).to_contain_text("Сохранено на сервере", timeout=10000)
            state = api("state")
            assert state["settings"]["overviewLayout"] == reordered, state["settings"]
            page.reload()
            expect(page.locator(".ov-dashboard")).to_be_visible(timeout=15000)
            expect(page.locator("#ovBlockGrid")).to_have_attribute("data-order", ",".join(reordered))

            # Tablet and mobile layouts: no horizontal overflow and no nested
            # list scroll areas; narrow content flows vertically.
            for width in (800, 390):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.locator(".ov-dashboard").evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 2"
                ), (width, "dashboard horizontal overflow")
                assert grid.evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 2"
                ), (width, "intentions grid horizontal overflow")
                assert grid.locator(".ov-grid-block").evaluate_all(
                    """els => {
                        const width = document.querySelector("#ovBlockGrid").getBoundingClientRect().width;
                        return els.every(el => el.getBoundingClientRect().width <= width + 2);
                    }"""
                ), (width, "a dashboard block exceeds the responsive grid")
                assert page.locator(".ov-card-list").evaluate_all(
                    "els => els.every(el => getComputedStyle(el).overflowY === 'visible')"
                ), (width, "card list should not create a nested vertical scroller")

            assert not errors, errors
            browser.close()

        print("Overview layout acceptance passed")
    finally:
        server.terminate()
        server.wait(timeout=15)
