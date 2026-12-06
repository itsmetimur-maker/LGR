from __future__ import annotations

from lifegraph import db
from lifegraph.config import Config


def test_row_tracking_covers_shared_finance_but_keeps_ai_library_local(tmp_path):
    cfg = Config(tmp_path)
    db.migrate(cfg)

    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id, type, title) VALUES ('n1', 'goal', 'Tracked graph row')"
        )
        conn.execute(
            "INSERT INTO finance_accounts(id,name,opening,archived,revision) "
            "VALUES ('a1','Tracked finance row',0,0,'r1')"
        )
        conn.execute(
            "INSERT INTO kb_docs(t,title,file,chars,chunks) "
            "VALUES (1,'Private local book','private.pdf',16,1)"
        ); 
        conn.execute(
            "INSERT INTO change_log(t,label,ids,origin) VALUES (1,'Local audit entry','[]','user')"
        )

    with db.reader(cfg) as conn:
        events = conn.execute(
            "SELECT table_name FROM sync_events ORDER BY seq"
        ).fetchall()
        assert {row[0] for row in events} == {"nodes", "finance_accounts"}
        assert conn.execute(
            "SELECT COUNT(*) FROM sync_events WHERE table_name='kb_docs'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT title FROM kb_docs"
        ).fetchone()[0] == "Private local book"
        assert conn.execute(
            "SELECT label FROM change_log"
        ).fetchone()[0] == "Local audit entry"
        assert conn.execute(
            "SELECT COUNT(*) FROM sync_events WHERE table_name='change_log'"
        ).fetchone()[0] == 0

    # A stale trigger left by an older sync implementation is removed,
    # while the current generated triggers remain installed.
    conn = db.connect(cfg)
    try:
        conn.execute(
            "CREATE TRIGGER lgr_sync_legacy AFTER INSERT ON nodes "
            "BEGIN INSERT INTO sync_events(table_name,pk_json,before_json,after_json,created) "
            "VALUES ('legacy','{}',NULL,'{}',1); END"
        )
    finally:
        conn.close()

    db.migrate(cfg)

    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id, type, title) VALUES ('n2', 'goal', 'Second tracked row')"
        )

    with db.reader(cfg) as conn:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='lgr_sync_legacy'"
        ).fetchone() is None
        assert conn.execute(
            "SELECT COUNT(*) FROM sync_events WHERE table_name='legacy'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM sync_events WHERE table_name='nodes'"
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='device_id'"
        ).fetchone()[0]
