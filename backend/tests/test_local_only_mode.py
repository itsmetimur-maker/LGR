from __future__ import annotations

from lifegraph import db
from lifegraph.config import Config


def test_local_only_startup_removes_old_sync_triggers_but_preserves_their_tables(tmp_path):
    cfg = Config(tmp_path)
    db.migrate(cfg)
    conn = db.connect(cfg)
    try:
        conn.execute("CREATE TABLE sync_local_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("CREATE TABLE sync_events (id INTEGER PRIMARY KEY, payload TEXT)")
        conn.execute("CREATE TABLE sync_applied (id TEXT PRIMARY KEY)")
        conn.execute(
            "CREATE TRIGGER lgr_sync_legacy AFTER INSERT ON nodes "
            "BEGIN INSERT INTO sync_events(id,payload) VALUES(1,'kept'); END"
        )
        conn.execute("INSERT INTO sync_local_meta(key,value) VALUES('preserve','yes')")
    finally:
        conn.close()

    db.migrate(cfg)

    with db.reader(cfg) as conn:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        trigger = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='lgr_sync_legacy'"
        ).fetchone()
        retained = conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='preserve'"
        ).fetchone()[0]

    assert {"sync_local_meta", "sync_events", "sync_applied"} <= tables
    assert trigger is None
    assert retained == "yes"
