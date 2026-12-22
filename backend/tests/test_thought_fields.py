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


def thought(ident="thought-a", text="Наблюдение о системе"):
    return {
        "id": ident, "text": text, "t": 1000, "updated": 1000, "type": "thought"
    }


def membership(thought_id="thought-a", field_id="field-a"):
    return {"thoughtId": thought_id, "fieldId": field_id}


def link():
    return {
        "id": "link-a", "sourceThoughtId": "thought-a",
        "targetThoughtId": "thought-b", "kind": "associates",
        "note": "", "created": 3000, "updated": 3000,
    }


def pair_set(state):
    return {
        (item["thoughtId"], item["fieldId"])
        for item in state["thoughtFieldMemberships"]
    }


def test_one_thought_can_belong_to_multiple_fields_and_remove_only_one_link(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post("/api/sync", json={
            "thoughtFields": {"upsert": [
                field(), field("field-b", "Инженерия", 2100),
                field("field-c", "Развитие предприятия", 2200),
            ]},
            "inbox": {"upsert": [thought()]},
            "thoughtFieldMemberships": {"upsert": [
                membership("thought-a", "field-a"),
                membership("thought-a", "field-b"),
            ]},
        })
        assert response.status_code == 200, response.text

        state = client.get("/api/state").json()
        records = {item["id"]: item for item in state["inbox"]}
        assert records["thought-a"]["text"] == "Наблюдение о системе"
        assert "thoughtFieldId" not in records["thought-a"]
        assert pair_set(state) == {
            ("thought-a", "field-a"),
            ("thought-a", "field-b"),
        }

        response = client.post("/api/sync", json={
            "thoughtFieldMemberships": {
                "delete": [membership("thought-a", "field-a")],
                "upsert": [membership("thought-a", "field-c")],
            }
        })
        assert response.status_code == 200, response.text
        state = client.get("/api/state").json()
        assert pair_set(state) == {
            ("thought-a", "field-b"),
            ("thought-a", "field-c"),
        }
        assert len(state["inbox"]) == 1
        assert state["inbox"][0]["text"] == "Наблюдение о системе"


def test_deleting_a_field_removes_only_its_memberships_and_keeps_thoughts_and_links(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post("/api/sync", json={
            "thoughtFields": {"upsert": [
                field(), field("field-b", "Инженерия", 2100),
            ]},
            "inbox": {"upsert": [
                thought(), thought("thought-b", "Связанная мысль"),
            ]},
            "thoughtFieldMemberships": {"upsert": [
                membership("thought-a", "field-a"),
                membership("thought-a", "field-b"),
                membership("thought-b", "field-a"),
            ]},
        })
        assert response.status_code == 200, response.text
        response = client.post("/api/sync", json={"thoughtLinks": {"upsert": [link()]}})
        assert response.status_code == 200, response.text

        response = client.post("/api/sync", json={
            "thoughtFields": {"delete": ["field-a"]}
        })
        assert response.status_code == 200, response.text
        state = client.get("/api/state").json()
        assert state["thoughtFields"] == [field("field-b", "Инженерия", 2100)]
        assert pair_set(state) == {("thought-a", "field-b")}
        assert {item["id"] for item in state["inbox"]} == {"thought-a", "thought-b"}
        assert state["thoughtLinks"] == [link()]


def test_unknown_thought_or_field_membership_is_rejected_atomically(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post("/api/sync", json={
            "thoughtFields": {"upsert": [field()]},
            "inbox": {"upsert": [thought()]},
        })
        assert response.status_code == 200, response.text

        response = client.post("/api/sync", json={
            "thoughtFieldMemberships": {"upsert": [
                membership("thought-a", "missing-field")
            ]}
        })
        assert response.status_code == 400
        assert pair_set(client.get("/api/state").json()) == set()

        response = client.post("/api/sync", json={
            "thoughtFieldMemberships": {"upsert": [
                membership("missing-thought", "field-a")
            ]}
        })
        assert response.status_code == 400
        assert pair_set(client.get("/api/state").json()) == set()


def test_thought_fields_many_to_many_export_import_roundtrip_v3(tmp_path):
    with make_client(tmp_path / "source") as source, make_client(tmp_path / "destination") as destination:
        response = source.post("/api/sync", json={
            "thoughtFields": {"upsert": [
                field(), field("field-b", "Инженерия", 2100),
            ]},
            "inbox": {"upsert": [thought()]},
            "thoughtFieldMemberships": {"upsert": [
                membership("thought-a", "field-a"),
                membership("thought-a", "field-b"),
            ]},
        })
        assert response.status_code == 200, response.text

        document = source.get("/api/export").json()
        assert document["manifest"]["coreFormatVersion"] == 3
        core = document["data"]["core"]
        assert core["thoughtFields"] == [field(), field("field-b", "Инженерия", 2100)]
        assert set((item["thoughtId"], item["fieldId"])
                   for item in core["thoughtFieldMemberships"]) == {
                       ("thought-a", "field-a"), ("thought-a", "field-b")
                   }
        assert "thoughtFieldId" not in core["inbox"][0]

        restored = destination.post("/api/import", json=document)
        assert restored.status_code == 200, restored.text
        state = destination.get("/api/state").json()
        assert pair_set(state) == {
            ("thought-a", "field-a"), ("thought-a", "field-b")
        }
        assert state["inbox"][0]["text"] == "Наблюдение о системе"


def test_core_v2_single_field_export_is_upgraded_to_many_to_many_on_import(tmp_path):
    with make_client(tmp_path / "source") as source, make_client(tmp_path / "destination") as destination:
        response = source.post("/api/sync", json={
            "thoughtFields": {"upsert": [
                field(), field("field-b", "Инженерия", 2100),
            ]},
            "inbox": {"upsert": [thought()]},
            "thoughtFieldMemberships": {"upsert": [
                membership("thought-a", "field-a"),
                membership("thought-a", "field-b"),
            ]},
        })
        assert response.status_code == 200, response.text

        document = source.get("/api/export").json()
        core = document["data"]["core"]
        document["manifest"]["coreFormatVersion"] = 2
        core.pop("thoughtFieldMemberships")
        core["inbox"][0]["thoughtFieldId"] = "field-a"

        restored = destination.post("/api/import", json=document)
        assert restored.status_code == 200, restored.text
        state = destination.get("/api/state").json()
        assert pair_set(state) == {("thought-a", "field-a")}
        assert "thoughtFieldId" not in state["inbox"][0]


def test_invalid_membership_is_rejected_before_import_backup(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post("/api/sync", json={
            "thoughtFields": {"upsert": [field()]},
            "inbox": {"upsert": [thought()]},
            "thoughtFieldMemberships": {"upsert": [membership()]},
        })
        assert response.status_code == 200, response.text

        document = client.get("/api/export").json()
        document["data"]["core"]["thoughtFieldMemberships"] = [
            membership("missing-thought", "field-a")
        ]
        response = client.post("/api/import", json=document)
        assert response.status_code == 400
        info = client.get("/api/info").json()
        assert not any("before-import" in item["name"] for item in info["backups"])


def test_migration_024_backfills_legacy_single_field_assignments(tmp_path):
    cfg = Config(tmp_path / "legacy-data")
    cfg.ensure()
    conn = db.connect(cfg)
    try:
        migrations = db.available_migrations()
        for number, path in migrations:
            if number >= 24:
                break
            db.apply_migration(conn, number, path)

        assert db.schema_version(conn) == 23
        conn.execute(
            "INSERT INTO thought_fields(id,title,created,updated) VALUES(?,?,?,?)",
            ("field-legacy", "Старое поле", 2000, 2000),
        )
        conn.execute(
            "INSERT INTO inbox(id,text,t,updated,type,thought_field_id) VALUES(?,?,?,?,?,?)",
            ("thought-legacy", "Старая мысль", 1000, 1000, "thought", "field-legacy"),
        )

        migration = next(path for number, path in migrations if number == 24)
        db.apply_migration(conn, 24, migration)
        row = conn.execute(
            "SELECT thought_field_id FROM inbox WHERE id='thought-legacy'"
        ).fetchone()
        assert row[0] is None
        links = conn.execute(
            "SELECT thought_id,field_id FROM thought_field_memberships"
        ).fetchall()
        assert [(row[0], row[1]) for row in links] == [
            ("thought-legacy", "field-legacy")
        ]
        assert db.schema_version(conn) == 24
    finally:
        conn.close()


def test_r2_change_journal_tracks_membership_composite_key_rows(tmp_path):
    cfg = Config(tmp_path / "r2-data")
    db.migrate(cfg)

    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO thought_fields(id,title,created,updated) VALUES(?,?,?,?)",
            ("field-r2-a", "Поле R2 A", 4000, 4000),
        )
        conn.execute(
            "INSERT INTO thought_fields(id,title,created,updated) VALUES(?,?,?,?)",
            ("field-r2-b", "Поле R2 B", 4100, 4100),
        )
        conn.execute(
            "INSERT INTO inbox(id,text,t,updated,type,thought_field_id) VALUES(?,?,?,?,?,NULL)",
            ("thought-r2", "Мысль для R2", 5000, 5000, "thought"),
        )
        conn.executemany(
            "INSERT INTO thought_field_memberships(thought_id,field_id) VALUES(?,?)",
            [("thought-r2", "field-r2-a"), ("thought-r2", "field-r2-b")],
        )

    with db.reader(cfg) as conn:
        batch = sync_journal.pending_batch(conn)
    membership_inserts = [
        event for event in batch["events"]
        if event["table"] == "thought_field_memberships"
        and event["after"] is not None
    ]
    assert len(membership_inserts) == 2
    assert {event["after"]["field_id"] for event in membership_inserts} == {
        "field-r2-a", "field-r2-b"
    }

    with db.session(cfg) as conn:
        conn.execute(
            "DELETE FROM thought_field_memberships WHERE thought_id=? AND field_id=?",
            ("thought-r2", "field-r2-a"),
        )

    with db.reader(cfg) as conn:
        updated_batch = sync_journal.pending_batch(conn)
    deletion = next(
        event for event in updated_batch["events"]
        if event["table"] == "thought_field_memberships"
        and event["after"] is None
        and event["before"]["thought_id"] == "thought-r2"
        and event["before"]["field_id"] == "field-r2-a"
    )
    assert deletion["before"]["field_id"] == "field-r2-a"

def test_migration_024_backfill_is_published_to_r2_journal(tmp_path):
    cfg = Config(tmp_path / "legacy-r2-data")
    cfg.ensure()
    conn = db.connect(cfg)
    try:
        for number, migration in db.available_migrations():
            if number >= 24:
                break
            db.apply_migration(conn, number, migration)

        assert db.schema_version(conn) == 23
        conn.execute(
            "INSERT INTO thought_fields(id,title,created,updated) VALUES(?,?,?,?)",
            ("field-r2-legacy", "Старое ПМ", 2000, 2000),
        )
        conn.execute(
            "INSERT INTO inbox(id,text,t,updated,type,thought_field_id) VALUES(?,?,?,?,?,?)",
            ("thought-r2-legacy", "Старая мысль", 1000, 1000, "thought", "field-r2-legacy"),
        )
        sync_journal.ensure_tracking(conn)
    finally:
        conn.close()

    applied = db.migrate(cfg)
    assert "024_thought_field_memberships.sql" in applied

    with db.reader(cfg) as conn:
        batch = sync_journal.pending_batch(conn)

    membership_event = next(
        event for event in batch["events"]
        if event["table"] == "thought_field_memberships"
        and event["after"] is not None
        and event["after"]["thought_id"] == "thought-r2-legacy"
    )
    inbox_event = next(
        event for event in batch["events"]
        if event["table"] == "inbox"
        and event["after"] is not None
        and event["after"]["id"] == "thought-r2-legacy"
    )
    assert membership_event["after"]["field_id"] == "field-r2-legacy"
    assert inbox_event["after"]["thought_field_id"] is None

