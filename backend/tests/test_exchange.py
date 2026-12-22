from __future__ import annotations

import sys
from pathlib import Path

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from lifegraph.app import create_app  # noqa: E402
from lifegraph.config import Config  # noqa: E402


def make_client(tmp_path):
    cfg = Config(tmp_path / "data")
    app = create_app(cfg, static_dir=tmp_path / "no-frontend")
    return TestClient(app)


def add_goal(client, ident="goal-1", title="Переносимая цель"):
    response = client.post(
        "/api/sync",
        json={
            "nodes": {
                "upsert": [{
                    "id": ident,
                    "type": "goal",
                    "title": title,
                    "status": "active",
                    "importance": 3,
                }]
            }
        },
    )
    assert response.status_code == 200, response.text


def test_versioned_export_contains_separate_core_and_module_contracts(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        response = client.get("/api/export")
        assert response.status_code == 200
        assert "attachment" in response.headers["content-disposition"]

        document = response.json()
        assert document["format"] == "lifegraph"
        assert document["formatVersion"] == 1
        assert document["manifest"]["coreFormatVersion"] == 3
        assert document["manifest"]["modules"] == ["finance"]
        assert document["data"]["core"]["nodes"][0]["id"] == "goal-1"
        assert document["data"]["modules"]["finance"]["format"] == "lifegraph-finance"


def test_versioned_json_roundtrip_restores_data(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        document = client.get("/api/export").json()

        client.post(
            "/api/sync",
            json={"nodes": {"upsert": [{
                "id": "goal-2",
                "type": "goal",
                "title": "Временная запись",
                "status": "active",
                "importance": 2,
            }]}},
        )
        restored = client.post("/api/import", json=document)
        assert restored.status_code == 200, restored.text
        ids = {node["id"] for node in client.get("/api/state").json()["nodes"]}
        assert ids == {"goal-1"}


def test_legacy_flat_json_export_remains_importable(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        document = client.get("/api/export").json()
        legacy = {
            **document["data"]["core"],
            "format": "lifegraph",
            "schemaVersion": 2,
            "exported": document["exportedAt"],
            "finance": document["data"]["modules"]["finance"],
        }

        restored = client.post("/api/import", json=legacy)
        assert restored.status_code == 200, restored.text
        assert client.get("/api/state").json()["nodes"][0]["id"] == "goal-1"


def test_unsupported_format_version_is_rejected_without_changing_data(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        document = client.get("/api/export").json()
        document["formatVersion"] = 99

        response = client.post("/api/import", json=document)
        assert response.status_code == 400
        assert "не поддерживается" in response.json()["error"]
        assert {n["id"] for n in client.get("/api/state").json()["nodes"]} == {"goal-1"}


def test_module_manifest_mismatch_is_rejected_before_restore(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        document = client.get("/api/export").json()
        document["manifest"]["modules"] = []

        response = client.post("/api/import", json=document)
        assert response.status_code == 400
        assert "не совпадает" in response.json()["error"]
        assert {n["id"] for n in client.get("/api/state").json()["nodes"]} == {"goal-1"}


def test_legacy_graph_only_json_preserves_finance_module(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        document = client.get("/api/export").json()
        legacy = {
            **document["data"]["core"],
            "format": "lifegraph",
            "schemaVersion": 1,
        }
        response = client.post("/api/import", json=legacy)
        assert response.status_code == 200, response.text
        assert client.get("/api/state").json()["nodes"][0]["id"] == "goal-1"


def test_invalid_core_shape_is_rejected_before_backup_or_replacement(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        document = client.get("/api/export").json()
        document["data"]["core"]["thoughtLinks"] = {}

        response = client.post("/api/import", json=document)
        assert response.status_code == 400
        assert "thoughtLinks" in response.json()["error"]
        assert {n["id"] for n in client.get("/api/state").json()["nodes"]} == {"goal-1"}

        info = client.get("/api/info").json()
        assert not any("before-import" in item["name"] for item in info["backups"])


def test_versioned_export_keeps_all_core_collections_in_the_core_contract(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        core = client.get("/api/export").json()["data"]["core"]
        expected = {
            "nodes", "edges", "checks", "metricValues", "journal",
            "discoveries", "inbox", "thoughtBranches", "thoughtEvents",
            "thoughtLinks", "thoughtFields", "reviews", "log", "settings",
        }
        assert expected <= set(core)


def test_unknown_versioned_core_field_is_rejected_instead_of_dropped(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        document = client.get("/api/export").json()
        document["data"]["core"]["futureCollection"] = [{"id": "future-1"}]

        response = client.post("/api/import", json=document)
        assert response.status_code == 400
        assert "futureCollection" in response.json()["error"]
        assert {n["id"] for n in client.get("/api/state").json()["nodes"]} == {"goal-1"}

        info = client.get("/api/info").json()
        assert not any("before-import" in item["name"] for item in info["backups"])



def test_core_v1_exchange_document_remains_importable(tmp_path):
    with make_client(tmp_path) as client:
        add_goal(client)
        document = client.get("/api/export").json()
        document["manifest"]["coreFormatVersion"] = 1
        document["data"]["core"].pop("thoughtFields", None)
        document["data"]["core"].pop("thoughtFieldMemberships", None)
        for item in document["data"]["core"].get("inbox", []):
            item.pop("thoughtFieldId", None)

        restored = client.post("/api/import", json=document)
        assert restored.status_code == 200, restored.text
        assert {node["id"] for node in client.get("/api/state").json()["nodes"]} == {"goal-1"}
