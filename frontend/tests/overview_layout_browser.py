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
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.load(response)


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
                            "updated": int(time.time() * 1000),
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

            capture = page.locator(".ov-capture-row")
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

            # The input/action pair uses the former "Сейчас" column width.
            grid = page.locator(".ov-intentions-grid")
            assert grid.evaluate(
                """el => {
                    const bounds = el.getBoundingClientRect();
                    const left = el.querySelector(".ov-main-column").getBoundingClientRect();
                    const capture = el.querySelector(".ov-capture-row").getBoundingClientRect();
                    const goals = el.querySelector(".ov-goals-card").getBoundingClientRect();
                    const inbox = el.querySelector(".ov-inbox-card").getBoundingClientRect();
                    return Math.abs(capture.width - left.width) < 2
                        && left.width / bounds.width > .55
                        && left.width / bounds.width < .57
                        && capture.top <= goals.top
                        && goals.top >= capture.bottom - 1
                        && Math.abs(goals.bottom - left.bottom) < 3
                        && Math.abs(inbox.top - bounds.top) < 3
                        && Math.abs(inbox.bottom - bounds.bottom) < 3;
                }"""
            ), "Capture width or two-column dashboard geometry is incorrect"

            # Common desktop sizes: no page scroll, no nested list scrolling,
            # and all visible records stay within their cards.
            for width, height in [(1440, 900), (1366, 768), (1600, 790)]:
                page.set_viewport_size({"width": width, "height": height})
                assert page.locator("#view").evaluate(
                    "el => el.scrollHeight <= el.clientHeight + 2"
                ), (width, height, "unexpected page-level vertical scrolling")
                assert capture.evaluate(
                    """el => {
                        const row = el.getBoundingClientRect();
                        const left = document.querySelector(".ov-main-column").getBoundingClientRect();
                        return Math.abs(row.width - left.width) < 2
                            && row.top >= left.top - 2
                            && row.bottom < document.querySelector(".ov-goals-card").getBoundingClientRect().top + 2;
                    }"""
                ), (width, height, "capture pair must fit the former Сейчас column")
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
                assert page.locator(".ov-card-list").evaluate_all(
                    """els => els.every(list => getComputedStyle(list).overflowY === "visible"
                        && [...list.children].every(child =>
                            child.getBoundingClientRect().bottom
                            <= list.parentElement.getBoundingClientRect().bottom + 2))"""
                ), (width, height, "record lists must fit without inner scrolling")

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
                assert capture.evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 2"
                ), (width, "capture row horizontal overflow")
                assert page.locator(".ov-card-list").evaluate_all(
                    "els => els.every(el => getComputedStyle(el).overflowY === 'visible')"
                ), (width, "card list should not create a nested vertical scroller")

            assert not errors, errors
            browser.close()

        print("Overview layout acceptance passed")
    finally:
        server.terminate()
        server.wait(timeout=15)
