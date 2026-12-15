"""Browser acceptance for the full-width thought branch graph and merge workflow."""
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
URL = "http://127.0.0.1:8896/"


def api(path, body=None):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    request = urllib.request.Request(
        URL + "api/" + path,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


with tempfile.TemporaryDirectory() as work:
    server = subprocess.Popen(
        [sys.executable, str(ROOT / "backend/run.py"), "--data", work, "--port", "8896", "--no-browser"],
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

        now = int(time.time() * 1000)
        api("sync", {"inbox": {"upsert": [{
            "id": "thought-branch-browser",
            "text": "Проверить, как управление переключением влияет на концентрацию",
            "type": "thought",
            "t": now,
            "updated": now,
        }]}})

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(URL)
            expect(page.locator(".ov-dashboard")).to_be_visible(timeout=15000)
            page.evaluate("App.setView('reflection')")
            expect(page.locator("#td-start")).to_be_visible(timeout=10000)
            expect(page.locator("#td-thought-select")).to_be_visible()
            page.locator("#td-start").click()

            # Desired outcome is optional, stored per thought, and retained while disabled.
            expect(page.locator(".td-goal-panel")).to_be_visible()
            page.locator("#td-goal-toggle").click()
            goal_text = "Установить причины повторяемости дефектов и разработать механизм предупреждения."
            page.locator("#td-goal-text").fill(goal_text)
            page.locator("#td-goal-save").click()
            assert page.evaluate("() => D.s.settings?.thoughtGoals?.['thought-branch-browser']?.text") == goal_text
            page.locator("#td-goal-toggle").click()
            expect(page.locator("#td-goal-text")).to_have_count(0)
            expect(page.locator(".td-goal-saved-text")).to_contain_text(goal_text)
            page.locator("#td-goal-toggle").click()
            expect(page.locator("#td-goal-text")).to_have_value(goal_text)
            page.locator('[data-td-tab="reflection"]').click()
            expect(page.locator(".td-goal-panel")).to_be_visible()
            page.locator('[data-td-tab="development"]').click()

            graph = page.locator(".td-graph-scroll")
            expect(graph).to_be_visible()
            assert graph.evaluate("(el) => el.getBoundingClientRect().height") >= 560
            assert int(page.locator(".td-graph-svg").get_attribute("width")) >= 1160
            assert all(len(text) <= 18 for text in page.locator(".td-node-title").all_text_contents())
            assert all(len(text) <= 18 for text in page.locator(".td-lane-label text:first-of-type").all_text_contents())
            expect(page.locator(".td-node-title").first).to_contain_text("Исходная мысль")
            expect(page.locator(".td-node-type-origin")).to_have_count(1)
            origin_fill = page.locator(".td-node-type-origin rect").evaluate(
                "(el) => getComputedStyle(el).fill"
            )
            origin_style = page.locator(".td-node-type-origin rect").get_attribute("style")
            assert "FILL:#EAF1FB" in origin_style.upper(), origin_style
            expect(page.locator(".td-node-type-origin .td-node-icon")).to_have_attribute("data-icon", "discovery")

            # The tree representation keeps the same semantic icon and palette.
            page.locator('[data-td-mode="tree"]').click()
            expect(page.locator(".td-tree-kind-origin .td-tree-kind-icon")).to_have_attribute("data-icon", "discovery")
            tree_style = page.locator(".td-tree-kind-origin").get_attribute("style")
            assert "BACKGROUND:#EAF1FB" in tree_style.upper(), tree_style
            page.locator('[data-td-mode="graph"]').click()

            page.locator("#td-event-kind").select_option("conclusion")
            page.locator("#td-event-title").fill("Нужен критерий переключения")
            page.locator("#td-event-text").fill(
                "Похоже, я теряю концентрацию не только из-за отвлечений, "
                "но и из-за отсутствия понятной точки завершения этапа."
            )
            page.locator("#td-event-form button[type=submit]").click()
            expect(page.locator(".td-node-title").filter(has_text="Нужен критерий")).to_be_visible()
            expect(page.locator(".td-node-type-conclusion")).to_have_count(1)
            expect(page.locator(".td-node-type-conclusion .td-node-icon")).to_have_attribute("data-icon", "goal")

            page.locator("#td-branch-title").fill("Альтернативное объяснение")
            page.locator("#td-fork").click()
            expect(page.locator(".td-lane-label")).to_have_count(2)

            # Selecting a branch opens its complete readable lineage, including the fork point.
            reader = page.locator(".td-branch-reader")
            page.locator(".td-lane-label").filter(has_text="Альтернативное объяснение").click()
            expect(reader).to_contain_text("Содержание выбранной ветки")
            expect(reader).to_contain_text("Нужен критерий переключения")
            expect(reader).to_contain_text("Похоже, я теряю концентрацию")
            expect(reader).to_contain_text("Унаследовано")

            # A single click selects the branch; a double click opens its complete history.
            page.locator(".td-lane-label").filter(has_text="Альтернативное объяснение").dblclick()
            expect(page.locator(".td-branch-reader-modal")).to_be_visible()
            expect(page.locator(".td-branch-reader-modal")).to_contain_text("Похоже, я теряю концентрацию")
            page.locator("#td-reader-close").click()

            # Branch title and description are editable without changing its fork point.
            page.locator("#td-branch-manage").click()
            page.locator("#td-branch-edit").click()
            page.locator("#td-edit-branch-title").fill("Альтернативная гипотеза")
            page.locator("#td-edit-branch-description").fill("Проверить другое объяснение наблюдаемого эффекта.")
            page.locator("#td-edit-branch-form button[type=submit]").click()
            expect(page.locator(".td-lane-label")).to_contain_text("Альтернативная гипотеза")
            assert page.evaluate("""() => {
                const b = D.s.thoughtBranches.find(x => x.title === "Альтернативная гипотеза");
                return b?.description === "Проверить другое объяснение наблюдаемого эффекта." && !!b?.forkEventId;
            }""")

            page.locator("#td-event-kind").select_option("result")
            page.locator("#td-event-title").fill("Проверка среды")
            page.locator("#td-event-text").fill("После отключения уведомлений переключений стало меньше.")
            page.locator("#td-event-form button[type=submit]").click()
            expect(page.locator(".td-node-type-result")).to_have_count(1)
            expect(page.locator(".td-node-type-result .td-node-icon")).to_have_attribute("data-icon", "action")
            expect(reader).to_contain_text("Проверка среды")
            expect(reader).to_contain_text("После отключения уведомлений переключений стало меньше.")

            # Double-clicking a node opens its text; editing changes only that node.
            page.locator(".td-node-result").dblclick()
            expect(page.locator("#td-event-edit")).to_be_visible()
            page.locator("#td-event-edit").click()
            page.locator("#td-edit-event-title").fill("Проверка среды — уточнено")
            page.locator("#td-edit-event-text").fill("После отключения уведомлений переключений стало меньше; результат повторён.")
            page.locator("#td-edit-event-form button[type=submit]").click()
            expect(page.locator(".td-node-title").filter(has_text="Проверка среды")).to_be_visible()
            assert page.evaluate("""() => {
                const e = D.s.thoughtEvents.find(x => x.title === "Проверка среды — уточнено");
                return e?.text.includes("результат повторён") && !!e?.parentEventId;
            }""")

            # The same branch content remains readable when navigating from the tree.
            page.locator('[data-td-mode="tree"]').click()
            page.locator('.td-tree-branch-title').filter(has_text="Альтернативное объяснение").click()
            expect(reader).to_contain_text("Проверка среды")
            page.locator('[data-td-mode="graph"]').click()

            # Switching back to the root shows only its own timeline, not child-only events.
            page.locator(".td-lane-label").filter(has_text="Основная линия").click()
            expect(reader).not_to_contain_text("После отключения уведомлений переключений стало меньше.")
            page.locator("#td-merge-source").select_option(label="Альтернативное объяснение")
            page.locator("#td-merge-title").fill("Общий вывод")
            page.locator("#td-merge-text").fill(
                "Внешние отвлечения и неопределённые границы этапов влияют совместно."
            )
            page.locator("#td-merge-form button[type=submit]").click()
            expect(page.locator(".td-node-title").filter(has_text="Общий вывод")).to_be_visible()
            expect(page.locator(".td-node-type-merge")).to_have_count(1)
            expect(page.locator(".td-node-type-merge .td-node-icon")).to_have_attribute("data-icon", "graph")
            fills = page.locator(".td-node rect").evaluate_all(
                "(els) => [...new Set(els.map(el => getComputedStyle(el).fill))]"
            )
            assert len(fills) >= 4, f"Expected distinct event-kind colors, got: {fills}"
            conclusion_fill = page.locator(".td-node-type-conclusion rect").evaluate(
                "(el) => getComputedStyle(el).fill"
            )
            assert origin_fill != conclusion_fill, "Origin and conclusion nodes must use different colors"

            page.wait_for_function(
                "() => D.s.thoughtEvents.some(e => e.kind === 'merge') && Server.status === 'ok'",
                timeout=10000,
            )
            state = api("state")
            assert len(state["thoughtBranches"]) == 2
            merge = next(x for x in state["thoughtEvents"] if x["kind"] == "merge")
            assert merge["sourceBranchId"] == next(
                x["id"] for x in state["thoughtBranches"] if x["title"] == "Альтернативное объяснение"
            )
            assert merge["sourceEventId"] in {x["id"] for x in state["thoughtEvents"]}

            # Deleting a parent hides that branch and all descendants without deleting history.
            page.evaluate("""() => {
                const root = D.s.thoughtBranches.find(x => x.title === "Основная линия");
                if (!root) throw new Error("Root branch was not found");
                Store.change("Тестовое удаление основной ветки", s => {
                    const target = s.thoughtBranches.find(x => x.id === root.id);
                    target.status = "deleted";
                }, {kind: "thoughtDevelopment"});
                App.renderView();
            }""")
            expect(page.locator(".td-lane-label")).to_have_count(0)
            expect(page.locator(".td-no-visible-branches")).to_be_visible()
            expect(page.locator(".td-deleted-branches")).to_be_visible()
            deleted_row = page.locator(".td-deleted-branch-row").filter(has_text="Основная линия")
            expect(deleted_row.locator("[data-td-restore]")).to_be_visible()
            deleted_row.locator("[data-td-restore]").click()
            expect(page.locator(".td-lane-label")).to_have_count(2)
            expect(page.locator(".td-deleted-branches")).to_have_count(0)
            assert page.evaluate("""() => {
                const branches = D.s.thoughtBranches;
                const root = branches.find(x => x.title === "Основная линия");
                const child = branches.find(x => x.title === "Альтернативное объяснение");
                return root?.status === "active" && child?.status === "active";
            }""")
            assert not page_errors, page_errors
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
