from __future__ import annotations

import sqlite3

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_journal as journal


def ready_db(tmp_path):
    cfg = Config(tmp_path)
    db.migrate(cfg)
    with db.session(cfg) as conn:
        journal.install_tracking(conn)
    return cfg


def insert_node(conn, node_id="node-a", title="Node A"):
    conn.execute(
        "INSERT INTO nodes(id,type,title) VALUES(?,?,?)",
        (node_id, "goal", title),
    )


def test_one_database_transaction_is_recorded_as_one_atomic_batch(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn)
        conn.execute("UPDATE nodes SET title=? WHERE id=?", ("Changed", "node-a"))
        conn.execute("DELETE FROM nodes WHERE id=?", ("node-a",))

    with db.reader(cfg) as conn:
        pending = journal.pending_transactions(conn)
        assert len(pending) == 1
        batch = pending[0]

    assert batch["type"] == "EVENT_BATCH"
    assert batch["sequence"] == 1
    assert len(batch["changes"]) == 3
    assert [change["operation"] for change in batch["changes"]] == ["insert", "update", "delete"]
    assert batch["changes"][0]["after"]["title"] == "Node A"
    assert batch["changes"][1]["before"]["title"] == "Node A"
    assert batch["changes"][1]["after"]["title"] == "Changed"
    assert batch["changes"][2]["before"]["title"] == "Changed"


def test_local_ai_writes_do_not_create_shared_events_or_sequence_gaps(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO ai_messages(t,conv,role,mode,content) VALUES(1,'main','user','assistant','private')"
        )
    with db.reader(cfg) as conn:
        assert journal.pending_transactions(conn) == []
        assert conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='next_sequence'"
        ).fetchone()[0] == "1"


def test_identical_update_is_not_recorded(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn)
    with db.session(cfg) as conn:
        conn.execute("UPDATE nodes SET title=title WHERE id='node-a'")
    with db.reader(cfg) as conn:
        pending = journal.pending_transactions(conn)
    assert len(pending) == 1
    assert len(pending[0]["changes"]) == 1


def test_suppressed_remote_apply_does_not_rejournal_rows(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        txid = journal.begin_transaction(conn)
        with journal.suppress_events(conn):
            insert_node(conn, "remote-node", "Remote")
        assert journal.finish_transaction(conn, txid) is None
    with db.reader(cfg) as conn:
        assert journal.pending_transactions(conn) == []


def test_direct_shared_write_without_transaction_context_is_rejected(tmp_path):
    cfg = ready_db(tmp_path)
    conn = db.connect(cfg)
    try:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="transaction context missing"):
            insert_node(conn, "unsafe", "Unsafe")
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def test_export_receipt_marks_only_selected_transactions(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn, "one", "One")
    with db.session(cfg) as conn:
        insert_node(conn, "two", "Two")

    with db.session(cfg) as conn:
        pending = journal.pending_transactions(conn, limit=1)
        journal.mark_exported(conn, [pending[0]["transaction_id"]])

    with db.reader(cfg) as conn:
        remaining = journal.pending_transactions(conn)
    assert len(remaining) == 1
    assert remaining[0]["sequence"] == 2

def test_migrate_reinstalls_tracking_triggers_without_creating_sync_events(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn, "before-migrate", "Before")

    applied = db.migrate(cfg)

    with db.session(cfg) as conn:
        insert_node(conn, "after-migrate", "After")
    with db.reader(cfg) as conn:
        pending = journal.pending_transactions(conn)

    assert applied == []
    assert [batch["sequence"] for batch in pending] == [1, 2]
    assert all(len(batch["changes"]) == 1 for batch in pending)

def test_upgrade_removes_legacy_sync_triggers_but_preserves_legacy_tables(tmp_path, monkeypatch):
    cfg = Config(tmp_path)
    migrations = db.available_migrations()
    monkeypatch.setattr(db, "available_migrations", lambda: [(n, p) for n, p in migrations if n < 17])
    db.migrate(cfg)

    with db.session(cfg) as conn:
        conn.execute("CREATE TABLE sync_local_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("CREATE TABLE sync_events (id INTEGER PRIMARY KEY, payload TEXT)")
        conn.execute("CREATE TABLE sync_applied (id TEXT PRIMARY KEY)")
    conn = db.connect(cfg)
    try:
        conn.execute("PRAGMA user_version=16")
        conn.execute(
            "CREATE TRIGGER lgr_sync_legacy AFTER INSERT ON nodes "
            "BEGIN INSERT INTO sync_events(id,payload) VALUES(1,'legacy'); END"
        )
    finally:
        conn.close()

    monkeypatch.setattr(db, "available_migrations", lambda: migrations)
    applied = db.migrate(cfg)

    with db.reader(cfg) as conn:
        names = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        trigger = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='lgr_sync_legacy'"
        ).fetchone()
        version = db.schema_version(conn)

    assert applied == ["017_incremental_sync_v2.sql"]
    assert {"sync_local_meta", "sync_events", "sync_applied"} <= names
    assert trigger is None
    assert version == 17

def test_primary_key_update_is_journaled_using_the_old_lookup_key(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn, "old-id", "Original")
    with db.session(cfg) as conn:
        conn.execute("UPDATE nodes SET id='new-id' WHERE id='old-id'")

    with db.reader(cfg) as conn:
        pending = journal.pending_transactions(conn)

    change = pending[1]["changes"][0]
    assert change["operation"] == "update"
    assert change["pk"] == {"id": "old-id"}
    assert change["before"]["id"] == "old-id"
    assert change["after"]["id"] == "new-id"

def test_missing_device_identity_with_history_is_not_regenerated(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn)
    with db.session(cfg) as conn:
        conn.execute("DELETE FROM sync_v2_meta WHERE key='device_id'")

    conn = db.connect(cfg)
    try:
        with pytest.raises(journal.JournalError, match="идентичность"):
            journal.install_tracking(conn)
    finally:
        conn.close()


def test_rewound_sequence_counter_is_rejected(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn)
    with db.session(cfg) as conn:
        conn.execute("UPDATE sync_v2_meta SET value='1' WHERE key='next_sequence'")

    conn = db.connect(cfg)
    try:
        with pytest.raises(journal.JournalError, match="отстал"):
            journal.install_tracking(conn)
    finally:
        conn.close()

def test_migrate_fails_closed_if_tracking_flag_is_missing_with_history(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn)
        conn.execute("DELETE FROM sync_v2_meta WHERE key='tracking_enabled'")

    with pytest.raises(RuntimeError, match="Повреждён флаг"):
        db.migrate(cfg)


def test_migrate_fails_closed_if_tracking_is_disabled_after_history_exists(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        insert_node(conn)
        conn.execute("UPDATE sync_v2_meta SET value='0' WHERE key='tracking_enabled'")

    with pytest.raises(RuntimeError, match="историю"):
        db.migrate(cfg)
