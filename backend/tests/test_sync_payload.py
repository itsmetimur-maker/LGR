from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from lifegraph import db, cloud_sync as sync
from lifegraph.config import Config
from lifegraph.sync_payload import (
    LOCAL_ONLY_TABLES,
    database_equal,
    database_equal_connection,
    restore_preserving_local_tables,
    shared_fingerprint,
    shared_snapshot,
    _upgrade_schema,
)


def add_node(cfg: Config, ident: str, title: str) -> None:
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id, type, title) VALUES (?, 'goal', ?)",
            (ident, title),
        )


def add_local_book(cfg: Config, title: str = "LOCAL_BOOK_SECRET_TITLE") -> str:
    with db.session(cfg) as conn:
        cur = conn.execute(
            "INSERT INTO kb_docs(t, title, file, chars, chunks) VALUES (1, ?, ?, 48, 1)",
            (title, title + ".pdf"),
        )
        doc_id = cur.lastrowid
        conn.execute(
            "INSERT INTO kb_source_metadata(doc_id, source_type, author) VALUES (?, 'book', 'Local Author')",
            (doc_id,),
        )
        cur = conn.execute(
            "INSERT INTO kb_chunks(doc_id, idx, locator, text) VALUES (?, 1, 'стр. 1', ?)",
            (doc_id, "LOCAL_BOOK_SECRET_TEXT that must stay on this computer."),
        )
        chunk_id = cur.lastrowid
        conn.execute(
            "INSERT INTO ai_embeddings(kind, ref, model, hash, vec) VALUES ('kb', ?, 'test-model', 'test-hash', ?)",
            (str(chunk_id), b"local-vector-secret"),
        )
        conn.execute(
            "INSERT INTO ai_suggestions(t, key, title, reason, source, src, commands) "
            "VALUES (1, 'secret-key', 'Book-derived suggestion', 'LOCAL_SUGGESTION_REASON', "
            "'library', ?, '[]')",
            ('{"excerpt":"LOCAL_SOURCE_EXCERPT_123","title":"LOCAL_BOOK_SECRET_TITLE"}',),
        )
        conn.execute(
            "INSERT INTO ai_messages(t, conv, role, mode, content, meta) "
            "VALUES (1, 'main', 'assistant', 'assistant', ?, '{}')",
            ("LOCAL_AI_CHAT_EXCERPT_456",),
        )
        conn.execute(
            "INSERT INTO ai_summaries(key, t, source, text) VALUES "
            "('book-summary', 1, 'book.pdf', 'LOCAL_AI_SUMMARY_678')"
        )
        conn.execute(
            "INSERT INTO ai_queue(t, mode, text, params, status, result) VALUES "
            "(1, 'assistant', 'LOCAL_AI_QUEUE_SOURCE_789', '{}', 'pending', '')"
        ) 
        conn.execute(
            "INSERT INTO change_log(t,label,ids,origin) VALUES "
            "(1, 'LOCAL_DEVICE_AUDIT_ENTRY', '[]', 'user')"
        )
    return title



def test_live_connection_compares_shared_rows_and_ignores_local_only_data(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    add_node(cfg, "shared-node", "Shared goal")
    add_local_book(cfg, "LOCAL_BOOK_STAYS_PRIVATE")

    expected = tmp_path / "expected-shared.db"
    shared_snapshot(cfg.db_path, expected)

    with db.session(cfg) as conn:
        # The local library and event journal differ from the cloud projection,
        # but are deliberately excluded from shared-state equality.
        assert database_equal_connection(conn, expected)
        conn.execute(
            "UPDATE nodes SET title='Unexpected shared change' WHERE id='shared-node'"
        )
        # The comparator sees the uncommitted UPDATE on this same connection.
        assert not database_equal_connection(conn, expected)

def counts(path: Path) -> dict[str, int]:
    with sqlite3.connect(path) as conn:
        return {
            table: conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in LOCAL_ONLY_TABLES
        }


def test_shared_snapshot_excludes_books_chunks_metadata_and_embeddings(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    add_node(cfg, "shared-node", "Shared goal")
    add_local_book(cfg)

    payload = tmp_path / "shared.db"
    shared_hash, _ = shared_snapshot(cfg.db_path, payload)

    expected_counts = {table: 0 for table in LOCAL_ONLY_TABLES}
    expected_counts["sync_local_meta"] = 1  # non-device suppression sentinel only
    assert counts(payload) == expected_counts
    with sqlite3.connect(payload) as conn:
        assert conn.execute(
            "SELECT key, value FROM sync_local_meta"
        ).fetchall() == [("suppress_events", "1")]
    with sqlite3.connect(payload) as conn:
        assert conn.execute("SELECT title FROM nodes WHERE id='shared-node'").fetchone()[0] == "Shared goal"
    raw = payload.read_bytes()
    assert b"LOCAL_BOOK_SECRET_TITLE" not in raw
    assert b"LOCAL_BOOK_SECRET_TEXT" not in raw
    assert b"LOCAL_SOURCE_EXCERPT_123" not in raw
    assert b"LOCAL_SUGGESTION_REASON" not in raw
    assert b"LOCAL_AI_CHAT_EXCERPT_456" not in raw
    assert b"LOCAL_AI_SUMMARY_678" not in raw
    assert b"LOCAL_AI_QUEUE_SOURCE_789" not in raw
    assert b"LOCAL_DEVICE_AUDIT_ENTRY" not in raw
    assert shared_fingerprint(cfg.db_path)[0] == shared_hash


def test_receiving_shared_snapshot_preserves_receiving_devices_ai_library(tmp_path):
    local = Config(tmp_path / "home")
    remote = Config(tmp_path / "work")
    db.migrate(local)
    db.migrate(remote)

    add_node(local, "home-only-node", "Home node")
    add_local_book(local)
    add_node(remote, "work-node", "Work node")

    payload = tmp_path / "remote-shared.db"
    expected_hash, _ = shared_snapshot(remote.db_path, payload)
    restored = tmp_path / "restored.db"

    result_hash, _ = restore_preserving_local_tables(payload, local.db_path, restored)

    assert result_hash == expected_hash
    assert shared_fingerprint(restored)[0] == expected_hash
    with sqlite3.connect(restored) as conn:
        nodes = {row[0] for row in conn.execute("SELECT id FROM nodes")}
        assert nodes == {"work-node"}
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "LOCAL_BOOK_SECRET_TITLE"
        assert conn.execute("SELECT text FROM kb_chunks").fetchone()[0].startswith("LOCAL_BOOK_SECRET_TEXT")
        assert conn.execute("SELECT vec FROM ai_embeddings WHERE kind='kb'").fetchone()[0] == b"local-vector-secret"
        suggestion = conn.execute(
            "SELECT reason, src FROM ai_suggestions WHERE source='library'"
        ).fetchone()
        assert suggestion is not None
        assert suggestion[0] == "LOCAL_SUGGESTION_REASON"
        assert "LOCAL_SOURCE_EXCERPT_123" in suggestion[1]
        assert conn.execute("SELECT content FROM ai_messages").fetchone()[0] == "LOCAL_AI_CHAT_EXCERPT_456"
        assert conn.execute("SELECT text FROM ai_summaries").fetchone()[0] == "LOCAL_AI_SUMMARY_678"
        assert conn.execute("SELECT text FROM ai_queue").fetchone()[0] == "LOCAL_AI_QUEUE_SOURCE_789"
        assert conn.execute("SELECT label FROM change_log").fetchone()[0] == "LOCAL_DEVICE_AUDIT_ENTRY"
        assert conn.execute("PRAGMA foreign_key_check").fetchone() is None


def test_legacy_schema_is_upgraded_before_shared_projection_without_touching_source(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    add_node(cfg, "legacy-node", "Legacy shared row")
    add_local_book(cfg, "LEGACY_PRIVATE_BOOK")

    legacy = tmp_path / "legacy-v15.db"
    db_path = cfg.db_path
    sync.snapshot(db_path, legacy)
    with sqlite3.connect(legacy) as conn:
        for trigger in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'"
        ).fetchall():
            conn.execute('DROP TRIGGER IF EXISTS "' + trigger[0].replace('"', '""') + '"')
        conn.execute("DROP TABLE sync_applied")
        conn.execute("DROP TABLE sync_events")
        conn.execute("DROP TABLE sync_local_meta")
        conn.execute("PRAGMA user_version=15")

    with sqlite3.connect(legacy) as conn:
        before_version = conn.execute("PRAGMA user_version").fetchone()[0]
    projected = tmp_path / "projected.db"
    _fingerprint, schema = shared_snapshot(legacy, projected)
    expected = tmp_path / "expected-current-shared.db"
    shared_snapshot(cfg.db_path, expected)

    assert before_version == 15
    assert schema == 19
    # Schema migrations may rebuild SQLite pages; compare logical shared data,
    # not the physical byte-level snapshot hash.
    assert database_equal(projected, expected)
    with sqlite3.connect(projected) as conn:
        assert conn.execute("SELECT title FROM nodes WHERE id='legacy-node'").fetchone()[0] == "Legacy shared row"
        assert conn.execute("SELECT COUNT(*) FROM kb_docs").fetchone()[0] == 0
        assert conn.execute("SELECT key, value FROM sync_local_meta").fetchall() == [("suppress_events", "1")]
    # The source remains on its original schema and retains its local library.
    with sqlite3.connect(legacy) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 15
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "LEGACY_PRIVATE_BOOK"


def test_restore_preserves_local_sync_event_autoincrement_cursor(tmp_path):
    local = Config(tmp_path / "home")
    remote = Config(tmp_path / "work")
    db.migrate(local)
    db.migrate(remote)

    # Model a device whose acknowledged journal rows were compacted locally.
    with db.session(local) as conn:
        conn.execute(
            "UPDATE sync_local_meta SET value='90' WHERE key='last_exported_seq'"
        )
        conn.execute("DELETE FROM sqlite_sequence WHERE name='sync_events'")
        conn.execute(
            "INSERT INTO sqlite_sequence(name, seq) VALUES ('sync_events', 90)"
        )

    payload = tmp_path / "remote-shared.db"
    shared_snapshot(remote.db_path, payload)
    restored = tmp_path / "restored.db"
    restore_preserving_local_tables(payload, local.db_path, restored)

    with sqlite3.connect(restored) as conn:
        sequence = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='sync_events'"
        ).fetchone()[0]
        cursor = conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='last_exported_seq'"
        ).fetchone()[0]
        assert sequence == 90
        assert cursor == "90"

        conn.execute(
            "INSERT INTO nodes(id, type, title) VALUES ('after-compaction', 'goal', 'New row')"
        )
        conn.commit()

        new_event = conn.execute(
            "SELECT seq FROM sync_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()[0]
        assert new_event == 91
        assert new_event > int(cursor)


def test_database_equal_ignores_row_insertion_order(tmp_path):
    devices = [Config(tmp_path / "first"), Config(tmp_path / "second")]
    for cfg in devices:
        db.migrate(cfg)

    rows = [
        [("2026-12-01", "First entry", 1), ("2026-12-02", "Second entry", 2)],
        [("2026-12-02", "Second entry", 2), ("2026-12-01", "First entry", 1)],
    ]
    for cfg, entries in zip(devices, rows):
        with db.session(cfg) as conn:
            conn.executemany(
                "INSERT INTO journal(date, text, t) VALUES (?, ?, ?)",
                entries,
            )

    first, second = tmp_path / "first-shared.db", tmp_path / "second-shared.db"
    shared_snapshot(devices[0].db_path, first)
    shared_snapshot(devices[1].db_path, second)

    # The legacy dump hash can vary with SQLite's physical row traversal order.
    assert sync.fingerprint(first)[0] != sync.fingerprint(second)[0]
    # The semantic comparison must still recognize the identical shared data.
    assert database_equal(first, second)

    with sqlite3.connect(second) as conn:
        conn.execute(
            "UPDATE journal SET text='Actually changed' WHERE date='2026-12-01'"
        )
    assert not database_equal(first, second)


def test_shared_snapshot_removes_legacy_overview_layout(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute(
            "UPDATE sync_local_meta SET value='1' WHERE key='suppress_events'"
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('app',?)",
            ('{"theme":"dark","overviewLayout":["inbox","goals","quick-action","quick-entry"]}',),
        )
        conn.execute(
            "UPDATE sync_local_meta SET value='0' WHERE key='suppress_events'"
        )

    payload = tmp_path / "shared.db"
    shared_snapshot(cfg.db_path, payload)

    with sqlite3.connect(payload) as conn:
        app_settings = conn.execute(
            "SELECT value FROM settings WHERE key='app'"
        ).fetchone()[0]
    import json
    assert json.loads(app_settings) == {"theme": "dark"}


def test_old_checkpoint_migration_preserves_suppress_events_sentinel(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    checkpoint = tmp_path / "checkpoint-v18.db"
    sync.snapshot(cfg.db_path, checkpoint)
    with sqlite3.connect(checkpoint) as conn:
        conn.execute(
            "UPDATE sync_local_meta SET value='1' WHERE key='suppress_events'"
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('app',?)",
            ('{"theme":"dark","overviewLayout":["quick-action","goals","quick-entry","inbox"]}',),
        )
        conn.execute("PRAGMA user_version=18")
        conn.commit()

    with sqlite3.connect(checkpoint) as conn:
        _upgrade_schema(conn)
        suppression = conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='suppress_events'"
        ).fetchone()[0]
        app_settings = json.loads(
            conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0]
        )
        assert suppression == "1"
        assert "overviewLayout" not in app_settings
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 19
