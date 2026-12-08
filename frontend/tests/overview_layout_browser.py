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
                                "deadline": today,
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
                "settings": {"theme": "dark"},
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

            # Page structure and content: quick capture + action launcher + six cards.
            expect(page.locator("#navItems .nav-item")).to_have_count(5)
            expect(page.locator("#viewTitle svg[data-icon=overview]")).to_be_visible()
            expect(page.locator(".ov-card")).to_have_count(8)
            expect(page.locator(".ov-card .ov-head h3[data-lg-icon]")).to_have_count(8)
            expect(page.locator(".ov-today,.ov-opening")).to_have_count(0)

            capture = page.locator(".ov-capture-row")
            quick_entry = page.locator(".ov-quick-entry")
            rocket_panel = page.locator(".ov-rocket-panel")
            expect(quick_entry.locator("h3[data-lg-icon=journal]")).to_be_visible()
            expect(quick_entry.locator("#journalBox")).to_be_visible()
            expect(quick_entry.locator("#recordType")).to_have_value("entry")
            expect(rocket_panel.locator(".day-create-rocket")).to_have_count(1)
            expect(rocket_panel).to_contain_text("Shift + щелчок мышью")

            expect(page.locator(".ov-now-card .ov-action-card")).to_contain_text(
                "Проверить проект"
            )
            expect(page.locator(".ov-goals-card")).to_contain_text("Развитие проекта")
            expect(page.locator(".ov-events")).to_contain_text("Запись для обзора")
            error_event = page.locator(".ov-events-card .ov-event-tone-error")
            expect(error_event).to_have_count(1)
            expect(error_event.locator(".ov-event-kind")).to_have_text("Ошибка")
            expect(error_event.locator(".ov-event-title")).to_have_attribute("data-act", "inboxEdit")
            expect(error_event.locator(".ov-event-date")).to_have_attribute("datetime", today)
            error_card = page.locator(".ov-inbox-card .ov-record-card").filter(
                has_text="Тестовая запись с типом ошибки"
            )
            expect(error_card.locator(".ov-record-open")).to_have_count(1)
            expect(error_card.locator("select, button:not(.ov-record-open), a, [data-ov-field]")).to_have_count(0)
            error_card.locator(".ov-record-open").click()
            expect(page.locator("#inboxEditText")).to_have_value("Тестовая запись с типом ошибки")
            page.locator("#modal [data-close]").click()
            action_card = page.locator(".ov-now-card .ov-action-card").filter(
                has_text="Проверить проект"
            )
            expect(action_card.locator("select, [data-act='check'], [data-ov-field], button:not(.ov-node-open)")).to_have_count(0)
            action_card.locator(".ov-action-open").click()
            expect(page.locator('#panel input[data-ch="title"]')).to_have_value("Проверить проект")
            page.locator('#panel [data-act="panelClose"]').click()

            habit_row = page.locator(".ov-habit-block .ov-habit-readonly").filter(
                has_text="Читать по 10 минут"
            )
            expect(habit_row).to_be_visible()
            expect(habit_row.locator("select, [data-act='check'], button:not(.ov-habit-readonly)")).to_have_count(0)
            habit_row.click()
            expect(page.locator('#panel input[data-ch="title"]')).to_have_value("Читать по 10 минут")
            page.locator('#panel [data-act="panelClose"]').click()
            expect(page.locator(".ov-life-card")).to_contain_text("Работа")
            expect(page.locator(".ov-state-card")).to_be_visible()

            grid = page.locator(".ov-intentions-grid")
            expect(grid.locator(":scope > .ov-card")).to_have_count(6)
            assert grid.evaluate(
                """el => {
                    const now = el.querySelector(".ov-now-card").getBoundingClientRect();
                    const near = el.querySelector(".ov-upcoming-card").getBoundingClientRect();
                    const goals = el.querySelector(".ov-long-card").getBoundingClientRect();
                    const state = el.querySelector(".ov-state-card").getBoundingClientRect();
                    const bounds = el.getBoundingClientRect();
                    return now.width > near.width
                        && now.height > goals.height
                        && Math.abs(state.bottom - bounds.bottom) < 3;
                }"""
            ), "Desktop card hierarchy or grid alignment is incorrect"

            # Three common desktop sizes: the full dashboard should fit without
            # page-level scrolling, with the capture row above the intentions grid.
            for width, height in [(1440, 900), (1366, 768), (1600, 790)]:
                page.set_viewport_size({"width": width, "height": height})
                assert page.locator("#view").evaluate(
                    "el => el.scrollHeight <= el.clientHeight + 2"
                ), (width, height, "unexpected page-level vertical scrolling")
                assert capture.evaluate(
                    """el => {
                        const row = el.getBoundingClientRect();
                        const grid = document.querySelector(".ov-intentions-grid").getBoundingClientRect();
                        return row.bottom <= grid.top + 3;
                    }"""
                ), (width, height, "capture row must precede the cards")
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

            # Tablet and mobile layouts: no horizontal overflow and no nested
            # card-list scroll areas; content should flow vertically.
            for width in (800, 390):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.locator(".ov-dashboard").evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 2"
                ), (width, "dashboard horizontal overflow")
                assert grid.evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 2"
                ), (width, "intentions grid horizontal overflow")
                assert page.locator(".ov-capture-row").evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 2"
                ), (width, "capture row horizontal overflow")
                assert page.locator(".ov-card-list").first.evaluate(
                    "el => getComputedStyle(el).overflowY === 'visible'"
                ), (width, "card list should not create a nested vertical scroller")
                assert page.locator(".ov-intentions-grid > .ov-card").evaluate_all(
                    "els => els.every(el => getComputedStyle(el).overflowY === 'visible')"
                ), (width, "intentions cards should not create nested vertical scrollers")

            assert not errors, errors
            browser.close()

        print("Overview layout acceptance passed")
    finally:
        server.terminate()
        server.wait(timeout=15)
