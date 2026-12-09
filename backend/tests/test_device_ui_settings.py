from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient

from lifegraph import db, device
from lifegraph.app import create_app
from lifegraph.config import Config


def test_overview_layout_is_stored_in_device_json_not_database(tmp_path):
    cfg = Config(tmp_path / "data")
    layout = ["inbox", "goals", "quick-action", "quick-entry"]

    saved = device.ui_save(cfg, {"overviewLayout": layout})

    assert saved == {"overviewLayout": layout}
    raw = json.loads((cfg.data_dir / "device.json").read_text(encoding="utf-8"))
    assert raw["ui"]["overviewLayout"] == layout
    assert device.ui_load(cfg) == saved
    assert not cfg.db_path.exists()


def test_schema_019_moves_legacy_layout_to_device_settings_without_journaling(tmp_path):
    cfg = Config(tmp_path / "data")
    db.migrate(cfg)
    legacy_layout = ["quick-action", "goals", "quick-entry", "inbox"]

    with db.session(cfg) as conn:
        conn.execute(
            "UPDATE sync_local_meta SET value='1' WHERE key='suppress_events'"
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('app',?)",
            (json.dumps({"theme": "dark", "overviewLayout": legacy_layout}, ensure_ascii=False),),
        )
        conn.execute("PRAGMA user_version=18")
        conn.execute(
            "UPDATE sync_local_meta SET value='0' WHERE key='suppress_events'"
        )

    applied = db.migrate(cfg)

    assert "019_device_local_overview_layout.sql" in applied
    assert device.ui_load(cfg)["overviewLayout"] == legacy_layout
    with db.reader(cfg) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()
        assert "overviewLayout" not in json.loads(row[0])
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 19
        assert conn.execute("SELECT COUNT(*) FROM sync_events").fetchone()[0] == 0
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"


def test_device_ui_save_normalizes_unknown_and_duplicate_block_ids(tmp_path):
    cfg = Config(tmp_path / "data")

    saved = device.ui_save(
        cfg,
        {"overviewLayout": ["inbox", "inbox", "unknown", "quick-entry"]},
    )

    assert saved["overviewLayout"] == [
        "inbox", "quick-entry", "quick-action", "goals"
    ]


def test_device_ui_api_does_not_write_overview_layout_to_model_state(tmp_path):
    cfg = Config(tmp_path / "data")
    static_dir = tmp_path / "frontend"
    static_dir.mkdir()
    app = create_app(cfg, static_dir=static_dir)

    with TestClient(app) as client:
        initial = client.get("/api/device/ui")
        assert initial.status_code == 200
        assert initial.json()["overviewLayout"] == [
            "quick-action", "goals", "quick-entry", "inbox"
        ]

        selected = ["inbox", "quick-action", "goals", "quick-entry"]
        saved = client.put("/api/device/ui", json={"overviewLayout": selected})
        assert saved.status_code == 200
        assert saved.json()["overviewLayout"] == selected
        assert client.get("/api/device/ui").json()["overviewLayout"] == selected

        # Even if an old browser sends the former model property, the API
        # deliberately drops it instead of writing it into settings.app.
        client.post("/api/sync", json={
            "settings": {
                "theme": "dark",
                "overviewLayout": ["quick-entry", "goals", "inbox", "quick-action"],
            }
        })
        state = client.get("/api/state").json()
        assert "overviewLayout" not in state["settings"]

    with db.reader(cfg) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()
        assert row is None or "overviewLayout" not in json.loads(row[0])
    assert device.ui_load(cfg)["overviewLayout"] == selected
