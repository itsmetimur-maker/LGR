from __future__ import annotations

import json
import sys

import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import db
from lifegraph.config import Config
from lifegraph.sync_journal import actor_id, ensure_tracking, assert_trackable, pending_batch, apply_batch, _event_hash


def test_row_insert_update_delete_are_journaled_with_before_after_images(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)

    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id, type, title) VALUES ('n1', 'goal', 'Before')"
        )
        conn.execute("UPDATE nodes SET title='After' WHERE id='n1'")
        conn.execute("DELETE FROM nodes WHERE id='n1'")

    with db.reader(cfg) as conn:
        events = conn.execute(
            "SELECT table_name, pk_json, before_json, after_json "
            "FROM sync_events ORDER BY seq"
        ).fetchall()

    assert len(events) == 3
    assert [row[0] for row in events] == ["nodes", "nodes", "nodes"]
    assert json.loads(events[0][1]) == {"id": "n1"}
    assert events[0][2] is None
    assert json.loads(events[0][3])["title"] == "Before"
    assert json.loads(events[1][2])["title"] == "Before"
    assert json.loads(events[1][3])["title"] == "After"
    assert json.loads(events[2][2])["title"] == "After"
    assert events[2][3] is None


def test_remote_apply_suppression_and_ai_library_are_not_journaled(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)

    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id, type, title) VALUES ('n1', 'goal', 'Before')"
        )
        conn.execute(
            "UPDATE sync_local_meta SET value='1' WHERE key='suppress_events'"
        )
        conn.execute("UPDATE nodes SET title='Remote value' WHERE id='n1'")
        conn.execute(
            "UPDATE sync_local_meta SET value='0' WHERE key='suppress_events'"
        )
        conn.execute(
            "INSERT INTO kb_docs(t, title, file, chars, chunks) VALUES (1, 'Local book', 'book.pdf', 10, 1)"
        )

    with db.reader(cfg) as conn:
        events = conn.execute("SELECT table_name FROM sync_events ORDER BY seq").fetchall()
        assert len(events) == 1
        assert events[0][0] == "nodes"
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "Local book"


def test_device_actor_is_stable_across_startup_migrations(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    with db.reader(cfg) as conn:
        first = actor_id(conn)

    db.migrate(cfg)
    with db.reader(cfg) as conn:
        second = actor_id(conn)
        assert conn.execute("SELECT COUNT(*) FROM sync_events").fetchone()[0] == 0

    assert first
    assert first == second


@pytest.mark.parametrize(
    "ddl, message",
    [
        ("CREATE TABLE shared_binary(id TEXT PRIMARY KEY, payload BLOB)", "BLOB"),
        ("CREATE TABLE shared_keyless(value TEXT)", "первичного ключа"),
    ],
)
def test_untrackable_shared_table_blocks_sync_but_not_local_startup(tmp_path, ddl, message):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)

    with db.session(cfg) as conn:
        conn.execute(ddl)
        ensure_tracking(conn)

    # Existing local work remains available even though the new table cannot
    # safely be serialized into row-change events.
    db.migrate(cfg)
    with db.reader(cfg) as conn:
        untracked = json.loads(
            conn.execute(
                "SELECT value FROM sync_local_meta WHERE key='untracked_shared_tables'"
            ).fetchone()[0]
        )
        assert any(item[0] == ("shared_binary" if "BLOB" in message else "shared_keyless")
                   for item in untracked)
        with pytest.raises(RuntimeError, match=message):
            assert_trackable(conn)


def test_pending_batch_removes_legacy_overview_layout_from_app_setting_events(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('app',?)",
            (json.dumps({
                "theme": "light",
                "overviewLayout": ["quick-action", "goals", "quick-entry", "inbox"],
            }, ensure_ascii=False),),
        )

    with db.reader(cfg) as conn:
        batch = pending_batch(conn)

    assert len(batch["events"]) == 1
    event = batch["events"][0]
    assert event["table"] == "settings"
    assert "overviewLayout" not in json.loads(event["after"]["value"])
    assert event["hash"] == _event_hash({k: v for k, v in event.items() if k != "hash"})
    assert batch["to"] == event["seq"]


def test_apply_batch_ignores_legacy_overview_layout_and_remains_idempotent(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    before_value = json.dumps({"theme": "light"}, ensure_ascii=False, separators=(",", ":"))
    with db.session(cfg) as conn:
        conn.execute(
            "UPDATE sync_local_meta SET value='1' WHERE key='suppress_events'"
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('app',?)",
            (before_value,),
        )
        conn.execute(
            "UPDATE sync_local_meta SET value='0' WHERE key='suppress_events'"
        )

    event = {
        "seq": 1,
        "table": "settings",
        "key": {"key": "app"},
        "before": {
            "key": "app",
            "value": json.dumps({
                "theme": "light",
                "overviewLayout": ["quick-entry", "quick-action", "goals", "inbox"],
            }, ensure_ascii=False),
        },
        "after": {
            "key": "app",
            "value": json.dumps({
                "theme": "dark",
                "overviewLayout": ["inbox", "goals", "quick-action", "quick-entry"],
            }, ensure_ascii=False),
        },
        "created": 1,
    }
    event["hash"] = _event_hash(event)

    with db.session(cfg) as conn:
        assert apply_batch(conn, "remote-device", [event]) == 1
    with db.session(cfg) as conn:
        assert apply_batch(conn, "remote-device", [event]) == 0

    with db.reader(cfg) as conn:
        settings = json.loads(
            conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0]
        )
        assert settings == {"theme": "dark"}
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
