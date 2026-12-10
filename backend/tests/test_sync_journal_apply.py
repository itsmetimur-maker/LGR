from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import db
from lifegraph.config import Config
from lifegraph.sync_journal import (
    apply_batch, mark_published, pending_batch, prune_compacted, event_cursor,
)


def export_batch(cfg: Config) -> dict:
    with db.session(cfg) as conn:
        batch = pending_batch(conn)
        mark_published(conn, batch)
        return batch


def test_row_events_replay_idempotently_and_preserve_delete(tmp_path):
    home = Config(tmp_path / "home")
    work = Config(tmp_path / "work")
    db.migrate(home)
    db.migrate(work)

    with db.session(home) as conn:
        conn.execute(
            "INSERT INTO nodes(id, type, title) VALUES ('n1', 'goal', 'First')"
        )
        conn.execute("UPDATE nodes SET title='Second' WHERE id='n1'")

    batch = export_batch(home)
    assert len(batch["events"]) == 2

    with db.session(work) as conn:
        assert apply_batch(conn, batch["actor"], batch["events"]) == 2
    with db.reader(work) as conn:
        assert conn.execute("SELECT title FROM nodes WHERE id='n1'").fetchone()[0] == "Second"
        assert conn.execute("SELECT COUNT(*) FROM sync_events").fetchone()[0] == 0

    with db.session(work) as conn:
        assert apply_batch(conn, batch["actor"], batch["events"]) == 0

    with db.session(home) as conn:
        conn.execute("DELETE FROM nodes WHERE id='n1'")
    deletion = export_batch(home)
    assert len(deletion["events"]) == 1
    assert deletion["events"][0]["after"] is None

    with db.session(work) as conn:
        assert apply_batch(conn, deletion["actor"], deletion["events"]) == 1
    with db.reader(work) as conn:
        assert conn.execute("SELECT 1 FROM nodes WHERE id='n1'").fetchone() is None


def test_divergent_edit_is_rejected_without_overwriting_local_value(tmp_path):
    home = Config(tmp_path / "home")
    work = Config(tmp_path / "work")
    db.migrate(home)
    db.migrate(work)

    for cfg in (home, work):
        with db.session(cfg) as conn:
            conn.execute(
                "INSERT INTO nodes(id, type, title) VALUES ('n1', 'goal', 'Base')"
            )

    with db.session(home) as conn:
        conn.execute("UPDATE nodes SET title='Home edit' WHERE id='n1'")
    batch = export_batch(home)

    with db.session(work) as conn:
        conn.execute("UPDATE nodes SET title='Work edit' WHERE id='n1'")

    with pytest.raises(RuntimeError, match="Row conflict"):
        with db.session(work) as conn:
            apply_batch(conn, batch["actor"], batch["events"])

    with db.reader(work) as conn:
        assert conn.execute("SELECT title FROM nodes WHERE id='n1'").fetchone()[0] == "Work edit"
        assert conn.execute(
            "SELECT COUNT(*) FROM sync_applied WHERE actor=?", (batch["actor"],)
        ).fetchone()[0] == 0


def test_compaction_prunes_only_acknowledged_local_and_remote_receipts(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    with db.session(cfg) as conn:
        actor = conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='device_id'"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO sync_events(table_name,pk_json,before_json,after_json,created) "
            "VALUES ('nodes','{}',NULL,'{}',1)"
        )
        conn.execute(
            "INSERT INTO sync_events(table_name,pk_json,before_json,after_json,created) "
            "VALUES ('nodes','{}',NULL,'{}',2)"
        )
        conn.execute(
            "INSERT INTO sync_applied(actor,seq,event_hash) VALUES ('remote',1,'h1')"
        )
        conn.execute(
            "INSERT INTO sync_applied(actor,seq,event_hash) VALUES ('remote',2,'h2')"
        )
        conn.execute(
            "INSERT INTO sync_applied(actor,seq,event_hash) VALUES (?,1,'local-h1')",
            (actor,),
        )
        deleted_events, deleted_applied = prune_compacted(
            conn, {actor: 1, "remote": 1}
        )
        assert deleted_events == 1
        assert deleted_applied == 2
        assert [row[0] for row in conn.execute(
            "SELECT seq FROM sync_events ORDER BY seq"
        ).fetchall()] == [2]
        assert [tuple(row) for row in conn.execute(
            "SELECT actor,seq FROM sync_applied ORDER BY actor,seq"
        ).fetchall()] == [("remote", 2)]
        assert conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='last_exported_seq'"
        ).fetchone()[0] == "1"

        deleted_events, deleted_applied = prune_compacted(
            conn, {actor: 2, "remote": 2}
        )
        assert deleted_events == 1
        assert deleted_applied == 1
        assert conn.execute("SELECT COUNT(*) FROM sync_events").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sync_applied").fetchone()[0] == 0
        assert event_cursor(conn) == 2


def _settings_pair(tmp_path):
    import json

    home = Config(tmp_path / "settings-home")
    work = Config(tmp_path / "settings-work")
    db.migrate(home)
    db.migrate(work)
    base = {
        "theme": "light",
        "uiFont": "system",
        "graphLayouts": {"sphere": {"map": {"x": 1, "y": 2}}},
        "overviewItems": {},
    }
    encoded = json.dumps(base, ensure_ascii=False)
    for cfg in (home, work):
        with db.session(cfg) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings(key,value) VALUES ('app',?)",
                (encoded,),
            )
            conn.execute("DELETE FROM sync_events")
            conn.execute("DELETE FROM sqlite_sequence WHERE name='sync_events'")
            conn.execute(
                "UPDATE sync_local_meta SET value='0' WHERE key='last_exported_seq'"
            )
    return home, work, base


def _replace_app_settings(cfg, value):
    import json

    with db.session(cfg) as conn:
        conn.execute("DELETE FROM settings WHERE key='app'")
        conn.execute(
            "INSERT INTO settings(key,value) VALUES ('app',?)",
            (json.dumps(value, ensure_ascii=False),),
        )


def test_settings_app_delete_insert_replay_merges_independent_nested_properties(tmp_path):
    home, work, base = _settings_pair(tmp_path)
    home_value = {
        **base,
        "uiFont": "serif",
        "graphLayouts": {"sphere": {"map": {"x": 10, "y": 2}}},
    }
    work_value = {
        **base,
        "theme": "dark",
        "graphLayouts": {"sphere": {"map": {"x": 1, "y": 20}}},
    }
    _replace_app_settings(home, home_value)
    batch = export_batch(home)
    assert len(batch["events"]) == 2
    assert batch["events"][0]["after"] is None
    assert batch["events"][1]["before"] is None
    _replace_app_settings(work, work_value)

    with db.session(work) as conn:
        assert apply_batch(conn, batch["actor"], batch["events"]) == 2
    with db.reader(work) as conn:
        import json
        merged = json.loads(
            conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0]
        )
        assert merged["theme"] == "dark"
        assert merged["uiFont"] == "serif"
        assert merged["graphLayouts"]["sphere"]["map"] == {"x": 10, "y": 20}

    with db.session(work) as conn:
        assert apply_batch(conn, batch["actor"], batch["events"]) == 0


def test_settings_app_delete_insert_replay_rejects_same_property_conflict(tmp_path):
    home, work, base = _settings_pair(tmp_path)
    home_value = {**base, "theme": "dark"}
    work_value = {**base, "theme": "system"}
    _replace_app_settings(home, home_value)
    batch = export_batch(home)
    _replace_app_settings(work, work_value)

    with pytest.raises(RuntimeError, match="Row conflict"):
        with db.session(work) as conn:
            apply_batch(conn, batch["actor"], batch["events"])

    with db.reader(work) as conn:
        import json
        current = json.loads(
            conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0]
        )
        assert current["theme"] == "system"
        assert conn.execute(
            "SELECT COUNT(*) FROM sync_applied WHERE actor=?", (batch["actor"],)
        ).fetchone()[0] == 0
