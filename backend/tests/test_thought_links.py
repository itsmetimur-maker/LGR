from __future__ import annotations

import sys
from pathlib import Path

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from lifegraph.app import create_app
from lifegraph.config import Config


def make_client(tmp_path):
    cfg = Config(tmp_path / "data")
    app = create_app(cfg, static_dir=tmp_path / "no-frontend")
    return TestClient(app)


def add_thought(client, ident, text):
    item = {"id": ident, "text": text, "t": 1000, "updated": 1000, "type": "thought"}
    response = client.post("/api/sync", json={"inbox": {"upsert": [item]}})
    assert response.status_code == 200, response.text


def relation(ident="link-1", source="thought-a", target="thought-b", kind="associates"):
    return {
        "id": ident, "sourceThoughtId": source, "targetThoughtId": target,
        "kind": kind, "note": "Общая смысловая основа", "created": 2000, "updated": 2000,
    }


def test_links_connect_different_thoughts_and_roundtrip_export_import(tmp_path):
    with make_client(tmp_path) as client:
        add_thought(client, "thought-a", "Обратная связь в инженерных системах")
        add_thought(client, "thought-b", "Изменение убеждений под влиянием опыта")
        response = client.post("/api/sync", json={"thoughtLinks": {"upsert": [relation(kind="explains")]}})
        assert response.status_code == 200, response.text
        state = client.get("/api/state").json()
        assert state["thoughtLinks"] == [relation(kind="explains")]
        exported = client.get("/api/export").json()
        assert exported["data"]["core"]["thoughtLinks"] == state["thoughtLinks"]
        restored = client.post("/api/import", json=exported)
        assert restored.status_code == 200, restored.text
        assert client.get("/api/state").json()["thoughtLinks"] == state["thoughtLinks"]


def test_links_reject_self_links_unknown_thoughts_and_invalid_kinds(tmp_path):
    with make_client(tmp_path) as client:
        add_thought(client, "thought-a", "Первая мысль")
        add_thought(client, "thought-b", "Вторая мысль")
        self_link = relation(source="thought-a", target="thought-a")
        assert client.post("/api/sync", json={"thoughtLinks": {"upsert": [self_link]}}).status_code == 400
        unknown = relation(source="thought-a", target="missing")
        assert client.post("/api/sync", json={"thoughtLinks": {"upsert": [unknown]}}).status_code == 400
        invalid = relation(source="thought-a", target="thought-b", kind="guesses")
        assert client.post("/api/sync", json={"thoughtLinks": {"upsert": [invalid]}}).status_code == 400
        assert client.get("/api/state").json()["thoughtLinks"] == []


def test_deleting_a_thought_removes_its_links(tmp_path):
    with make_client(tmp_path) as client:
        add_thought(client, "thought-a", "Первая мысль")
        add_thought(client, "thought-b", "Вторая мысль")
        assert client.post("/api/sync", json={"thoughtLinks": {"upsert": [relation()]}}).status_code == 200
        response = client.post("/api/sync", json={"inbox": {"delete": ["thought-a"]}})
        assert response.status_code == 200, response.text
        assert client.get("/api/state").json()["thoughtLinks"] == []
