from __future__ import annotations

from copy import deepcopy
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from lifegraph.app import create_app
from lifegraph.config import Config


@pytest.fixture()
def client(tmp_path):
    cfg = Config(tmp_path / "data")
    app = create_app(cfg, static_dir=tmp_path / "no-frontend")
    with TestClient(app) as test_client:
        yield test_client


def add_thought(client, thought_id="thought-1"):
    item = {
        "id": thought_id,
        "text": "Наблюдение, из которого развивается идея",
        "t": 1000,
        "updated": 1000,
        "type": "thought",
    }
    response = client.post("/api/sync", json={"inbox": {"upsert": [item]}})
    assert response.status_code == 200, response.text


def branch(ident, thought_id, *, parent=None, fork=None, created=1000, title="Основная линия"):
    return {
        "id": ident,
        "thoughtId": thought_id,
        "parentBranchId": parent,
        "forkEventId": fork,
        "title": title,
        "status": "active",
        "created": created,
        "updated": created,
    }


def event(ident, thought_id, branch_id, kind, title, text, *, parent=None, created=1000,
          source_branch=None, source_event=None):
    return {
        "id": ident,
        "thoughtId": thought_id,
        "branchId": branch_id,
        "parentEventId": parent,
        "kind": kind,
        "title": title,
        "text": text,
        "author": "user",
        "sourceBranchId": source_branch,
        "sourceEventId": source_event,
        "created": created,
        "updated": created,
    }


def saved(client):
    state = client.get("/api/state").json()
    return state["thoughtBranches"], state["thoughtEvents"]


def test_single_parent_fork_and_merge_roundtrip(client):
    add_thought(client)
    root = branch("root", "thought-1")
    origin = event("origin", "thought-1", "root", "origin",
                   "Исходное наблюдение", "Текст исходной мысли")
    assert client.post("/api/sync", json={
        "thoughtBranches": {"upsert": [root]},
        "thoughtEvents": {"upsert": [origin]},
    }).status_code == 200

    conclusion = event("conclusion", "thought-1", "root", "conclusion",
                       "Нужен критерий", "Вывод о критерии переключения",
                       parent="origin", created=2000)
    assert client.post("/api/sync", json={
        "thoughtEvents": {"upsert": [conclusion]},
    }).status_code == 200

    child = branch("alternative", "thought-1", parent="root", fork="conclusion",
                   created=3000, title="Альтернативное объяснение")
    assert client.post("/api/sync", json={
        "thoughtBranches": {"upsert": [child]},
    }).status_code == 200

    child_result = event("alternative-result", "thought-1", "alternative", "result",
                         "Проверка среды", "Результат наблюдения",
                         parent="conclusion", created=4000)
    assert client.post("/api/sync", json={
        "thoughtEvents": {"upsert": [child_result]},
    }).status_code == 200

    deep = branch("deep-branch", "thought-1", parent="alternative",
                  fork="alternative-result", created=4500, title="Углублённая проверка")
    assert client.post("/api/sync", json={"thoughtBranches": {"upsert": [deep]}}).status_code == 200
    deep_result = event("deep-result", "thought-1", "deep-branch", "result",
                        "Уточнённый результат", "Результат более глубокого исследования",
                        parent="alternative-result", created=4600)
    assert client.post("/api/sync", json={"thoughtEvents": {"upsert": [deep_result]}}).status_code == 200

    merge = event("merge-result", "thought-1", "root", "merge",
                  "Общий вывод", "Синтез двух направлений",
                  parent="conclusion", created=5000,
                  source_branch="deep-branch", source_event="deep-result")
    response = client.post("/api/sync", json={"thoughtEvents": {"upsert": [merge]}})
    assert response.status_code == 200, response.text

    follow_up = branch("after-merge", "thought-1", parent="root", fork="merge-result",
                       created=6000, title="Проверка синтеза")
    response = client.post("/api/sync", json={"thoughtBranches": {"upsert": [follow_up]}})
    assert response.status_code == 200, response.text

    branches, events = saved(client)
    assert {x["id"] for x in branches} == {"root", "alternative", "deep-branch", "after-merge"}
    assert next(x for x in branches if x["id"] == "alternative")["forkEventId"] == "conclusion"
    saved_merge = next(x for x in events if x["id"] == "merge-result")
    assert saved_merge["parentEventId"] == "conclusion"
    assert saved_merge["sourceBranchId"] == "deep-branch"
    assert saved_merge["sourceEventId"] == "deep-result"

    exported = client.get("/api/export").json()
    assert exported["data"]["core"]["thoughtBranches"] == branches
    assert exported["data"]["core"]["thoughtEvents"] == events
    restored = client.post("/api/import", json=exported)
    assert restored.status_code == 200, restored.text
    branches_after, events_after = saved(client)
    assert branches_after == branches
    assert events_after == events


def test_fork_must_reference_eligible_event_in_parent_branch(client):
    add_thought(client)
    root = branch("root", "thought-1")
    origin = event("origin", "thought-1", "root", "origin",
                   "Исходная мысль", "Начальный текст")
    question = event("question", "thought-1", "root", "question",
                     "Что проверить?", "Вопрос", parent="origin", created=2000)
    assert client.post("/api/sync", json={
        "thoughtBranches": {"upsert": [root]},
        "thoughtEvents": {"upsert": [origin, question]},
    }).status_code == 200

    invalid = branch("bad-fork", "thought-1", parent="root", fork="question",
                     created=3000, title="Нельзя ответвить")
    response = client.post("/api/sync", json={"thoughtBranches": {"upsert": [invalid]}})
    assert response.status_code == 400
    assert "Ответвление разрешено" in response.json()["error"]
    assert {x["id"] for x in saved(client)[0]} == {"root"}


def test_branch_origin_and_event_history_are_immutable(client):
    add_thought(client)
    root = branch("root", "thought-1")
    origin = event("origin", "thought-1", "root", "origin",
                   "Исходная мысль", "Начальный текст")
    assert client.post("/api/sync", json={
        "thoughtBranches": {"upsert": [root]},
        "thoughtEvents": {"upsert": [origin]},
    }).status_code == 200

    changed = deepcopy(origin)
    changed["text"] = "Попытка переписать исходную запись"
    response = client.post("/api/sync", json={"thoughtEvents": {"upsert": [changed]}})
    assert response.status_code == 400
    assert next(x for x in saved(client)[1] if x["id"] == "origin")["text"] == "Начальный текст"

    child = branch("child", "thought-1", parent="root", fork="origin",
                   created=2000, title="Неверная дочерняя ветка")
    response = client.post("/api/sync", json={"thoughtBranches": {"upsert": [child]}})
    assert response.status_code == 400


def test_events_cannot_be_added_to_paused_or_archived_branches(client):
    add_thought(client)
    root = branch("root", "thought-1")
    origin = event("origin", "thought-1", "root", "origin",
                   "Исходная мысль", "Начальный текст")
    conclusion = event("conclusion", "thought-1", "root", "conclusion",
                       "Промежуточный вывод", "Вывод перед паузой",
                       parent="origin", created=1500)
    assert client.post("/api/sync", json={
        "thoughtBranches": {"upsert": [root]},
        "thoughtEvents": {"upsert": [origin, conclusion]},
    }).status_code == 200
    paused = {**root, "status": "paused", "updated": 2000}
    assert client.post("/api/sync", json={"thoughtBranches": {"upsert": [paused]}}).status_code == 200
    blocked_branch = branch("blocked-branch", "thought-1", parent="root",
                            fork="conclusion", created=2500, title="Запрещённая ветка")
    response = client.post("/api/sync", json={"thoughtBranches": {"upsert": [blocked_branch]}})
    assert response.status_code == 400
    assert "активной родительской ветки" in response.json()["error"]
    next_event = event("blocked", "thought-1", "root", "reflection",
                       "Продолжение", "Не должно сохраниться", parent="conclusion", created=3000)
    response = client.post("/api/sync", json={"thoughtEvents": {"upsert": [next_event]}})
    assert response.status_code == 400
    assert all(x["id"] != "blocked" for x in saved(client)[1])

    exported = client.get("/api/export").json()
    restored = client.post("/api/import", json=exported)
    assert restored.status_code == 200, restored.text
    branches, events = saved(client)
    assert branches[0]["status"] == "paused"
    assert {x["id"] for x in events} == {"origin", "conclusion"}


def test_sync_applies_same_timestamp_events_in_parent_order(client):
    add_thought(client)
    root = branch("root", "thought-1")
    origin = event("origin", "thought-1", "root", "origin",
                   "Исходная мысль", "Начальный текст")
    assert client.post("/api/sync", json={
        "thoughtBranches": {"upsert": [root]},
        "thoughtEvents": {"upsert": [origin]},
    }).status_code == 200

    parent = event("z-parent", "thought-1", "root", "hypothesis",
                   "Рабочая гипотеза", "Сначала проверим эту гипотезу",
                   parent="origin", created=2000)
    child = event("a-child", "thought-1", "root", "conclusion",
                  "Промежуточный вывод", "Вывод следует из гипотезы",
                  parent="z-parent", created=2000)
    response = client.post("/api/sync", json={
        "thoughtEvents": {"upsert": [child, parent]},
    })
    assert response.status_code == 200, response.text
    events = {x["id"]: x for x in saved(client)[1]}
    assert events["z-parent"]["parentEventId"] == "origin"
    assert events["a-child"]["parentEventId"] == "z-parent"


def test_fork_and_first_child_event_can_share_one_debounced_sync_batch(client):
    add_thought(client)
    root = branch("root", "thought-1")
    origin = event("origin", "thought-1", "root", "origin",
                   "Исходная мысль", "Начальный текст")
    assert client.post("/api/sync", json={
        "thoughtBranches": {"upsert": [root]},
        "thoughtEvents": {"upsert": [origin]},
    }).status_code == 200

    conclusion = event("conclusion", "thought-1", "root", "conclusion",
                       "Промежуточный вывод", "Появился новый вывод",
                       parent="origin", created=2000)
    child = branch("child", "thought-1", parent="root", fork="conclusion",
                   created=3000, title="Проверка второго объяснения")
    child_event = event("child-event", "thought-1", "child", "hypothesis",
                        "Альтернативная гипотеза", "Проверим другой механизм",
                        parent="conclusion", created=4000)
    response = client.post("/api/sync", json={
        "thoughtBranches": {"upsert": [child]},
        "thoughtEvents": {"upsert": [child_event, conclusion]},
    })
    assert response.status_code == 200, response.text
    branches, events = saved(client)
    assert {x["id"] for x in branches} == {"root", "child"}
    by_id = {x["id"]: x for x in events}
    assert by_id["child-event"]["parentEventId"] == "conclusion"
    assert by_id["child-event"]["branchId"] == "child"
