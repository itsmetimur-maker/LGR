"""Focused browser test for the assistant's explicit interrupt control."""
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
URL = "http://127.0.0.1:8898/"


def api(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(URL + "api/" + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.load(response)


with tempfile.TemporaryDirectory() as work:
    server = subprocess.Popen(
        [sys.executable, str(ROOT / "backend/run.py"), "--data", work, "--port", "8898", "--no-browser"],
        cwd=ROOT,
    )
    try:
        for _ in range(80):
            if server.poll() is not None:
                raise RuntimeError("LifeGraph server exited")
            try:
                api("health")
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("LifeGraph server did not start")

        api("sync", {"nodes": {"upsert": [
            {"id": "sphere", "type": "sphere", "title": "Работа"},
            {"id": "goal", "type": "goal", "title": "Проверка проекта", "status": "active"},
        ]}, "edges": {"upsert": [
            {"id": "edge", "source": "goal", "target": "sphere", "type": "part", "weight": 1}
        ]}})

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(URL)
            expect(page.locator(".ov-dashboard")).to_be_visible(timeout=15000)
            page.wait_for_function("() => !AI.checking", timeout=10000)

            page.evaluate("""() => {
                AI.status = {...(AI.status || {}), enabled: true, model: "test-model"};
                AI.chatBusy = true;
                AI.renderBar();
            }""")
            button = page.locator("#chatAiCancel")
            expect(button).to_be_visible()
            expect(button).to_have_text("Прервать")

            def cancel_route(route):
                assert route.request.method == "POST"
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"cancelled": True}))

            page.route("**/api/ai/cancel", cancel_route)
            with page.expect_response("**/api/ai/cancel") as response_info:
                button.click()
            assert response_info.value.status == 200
            expect(button).to_be_disabled()

            page.evaluate("""() => {
                AI.chatBusy = false;
                AI.cancelRequested = false;
                AI.renderBar();
            }""")
            expect(button).to_be_hidden()
            assert not errors, "Browser errors: " + "; ".join(errors)
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
