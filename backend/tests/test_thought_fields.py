from __future__ import annotations

import sys
from pathlib import Path

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from lifegraph.app import create_app
from lifegraph.config import Config
from lifegraph import db, sync_journal


def make_client(tmp_path):
    cfg = Config(tmp_path / "data")
    app = create_app(cfg, static_dir=tmp_path / "no-frontend")
    return TestClient(app)


def field(ident="field-a", title="Системное мышление", created=2000):
    return {"id": ident, "title": title, "created": created, "updated": created}


def thought(ident="thought-a", text="Наблюдение о системе", field_id=None):
    item = {
        "id": ident, "text": text, "t": 1000, "updated": 1000, "type": "thought"
    }
    if field_id is not None:
        item["thoughtFieldId"] = field_id
    return item


def link():
    return {
        "id": "link-a", "sourceThoughtId": "thought-a",
        "targetThoughtId": "thought-b", "kind": "associates",
        "note": "", "created": 3000, "updated": 3000,
    }


def test_thoughts_can_be_assigned_reassigned_and_returned_to_general_pool(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post("/api/sync", json={
            "thoughtFields": {"upsert": [field(), field("field-b", "Инженерия", 2100)]},
            "inbox": {"upsert": [thought(field_id="field-a"), thought("thought-b", "Вторая мысль")]},
        })
        assert response.status_code == 200, response.text

        state = client.get("/api/state").json()
        assert state["thoughtFields"] == [field(), field("field-b", "Инженерия", 2100)]
        records = {item["id"]: item for item in state["inbox"]}
        assert records["thought-a"]["thoughtFieldId"] == "field-a"
        assert "thoughtFieldId" not in records["thought-b"]

        moved = {**records["thought-a"], "thoughtFieldId": "field-b", "updated": 2500}
        response = client.post("/api/sync", json={"inbox": {"upsert": [moved]}})
        assert response.status_code == 200, response.text
        state = client.get("/api/state").json()
        records = {item["id"]: item for item in state["inbox"]}
        assert records["thought-a"]["thoughtFieldId"] == "field-b"

        returned = {**records["thought-a"], "thoughtFieldId": None, "updated": 2600}
        response = client.post("/api/sync", json={"inbox": {"upsert": [returned]}})
        assert response.status_code == 200, response.text
        state = client.get("/api/state").json()
        records = {item["id"]: item for item in state["inbox"]}
        assert "thoughtFieldId" not in records["thought-a"]
        assert records["thought-a"]["text"] == "Наблюдение о системе"


def test_deleting_a_field_returns_thoughts_without_deleting_them_or_their_links(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post("/api/sync", json={
            "thoughtFields": {"upsert": [field()]},
            "inbox": {"upsert": [
                thought(field_id="field-a"),
                thought("thought-b", "Связанная мысль", "field-a"),
            ]},
        })
        assert response.status_code == 200, response.text
        response = client.post("/api/sync", json={"thoughtLinks": {"upsert": [link()]}})
        assert response.status_code == 200, response.text

        response = client.post("/api/sync", json={"thoughtFields": {"delete": ["field-a"]}})
        assert response.status_code == 200, response.text
        state = client.get("/api/state").json()
        assert state["thoughtFields"] == []
        assert {item["id"] for item in state["inbox"]} == {"thought-a", "thought-b"}
        assert all("thoughtFieldId" not in item for item in state["inbox"])
        assert state["thoughtLinks"] == [link()]


def test_unknown_field_membership_is_rejected_without_changing_records(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post("/api/sync", json={
            "inbox": {"upsert": [thought()]}
        }).status_code == 200
        response = client.post("/api/sync", json={
            "inbox": {"upsert": [{**thought(), "thoughtFieldId": "missing-field"}]}
        })
        assert response.status_code == 400
        state = client.get("/api/state").json()
        assert state["inbox"][0]["id"] == "thought-a"
        assert "thoughtFieldId" not in state["inbox"][0]


def test_thought_fields_export_import_roundtrip(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post("/api/sync", json={
            "thoughtFields": {"upsert": [field()]},
            "inbox": {"upsert": [thought(field_id="field-a")]},
        })
        assert response.status_code == 200, response.text

        document = client.get("/api/export").json()
        assert document["manifest"]["coreFormatVersion"] == 2
        core = document["data"]["core"]
        assert core["thoughtFields"] == [field()]
        assert core["inbox"][0]["thoughtFieldId"] == "field-a"

        restored = client.post("/api/import", json=document)
        assert restored.status_code == 200, restored.text
        state = client.get("/api/state").json()
        assert state["thoughtFields"] == [field()]
        assert state["inbox"][0]["thoughtFieldId"] == "field-a"


def test_invalid_thought_field_shape_is_rejected_before_backup(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post("/api/sync", json={
            "inbox": {"upsert": [thought()]}
        }).status_code == 200
        document = client.get("/api/export").json()
        document["data"]["core"]["thoughtFields"] = [{"id": "field-a", "title": ""}]

        response = client.post("/api/import", json=document)
        assert response.status_code == 400
        assert "Некорректное поле мыслей" in response.json()["error"]
        info = client.get("/api/info").json()
        assert not any("before-import" in item["name"] for item in info["backups"])



def test_thought_fields_and_membership_are_recorded_by_r2_change_journal(tmp_path):
    cfg = Config(tmp_path / "r2-data")
    db.migrate(cfg)

    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO thought_fields(id,title,created,updated) VALUES(?,?,?,?)",
            ("field-r2", "Поле для R2", 4000, 4000),
        )
        conn.execute(
            "INSERT INTO inbox(id,text,t,updated,type,thought_field_id) "
            "VALUES(?,?,?,?,?,?)",
            ("thought-r2", "Мысль для R2", 5000, 5000, "thought", "field-r2"),
        )

    with db.reader(cfg) as conn:
        batch = sync_journal.pending_batch(conn)

    assert {event["table"] for event in batch["events"]} >= {"thought_fields", "inbox"}
    inbox_insert = next(
        event for event in batch["events"]
        if event["table"] == "inbox" and event["after"]["id"] == "thought-r2"
    )
    assert inbox_insert["after"]["thought_field_id"] == "field-r2"

    with db.session(cfg) as conn:
        conn.execute(
            "UPDATE inbox SET thought_field_id=NULL, updated=? WHERE id=?",
            (6000, "thought-r2"),
        )

    with db.reader(cfg) as conn:
        updated_batch = sync_journal.pending_batch(conn)

    membership_update = next(
        event for event in updated_batch["events"]
        if event["table"] == "inbox"
        and event["after"] is not None
        and event["after"]["id"] == "thought-r2"
        and event["after"]["updated"] == 6000
    )
    assert membership_update["after"]["thought_field_id"] is None
