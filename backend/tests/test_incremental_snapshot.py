from __future__ import annotations

import sqlite3

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_journal as journal
from lifegraph import incremental_schema as schema
from lifegraph import incremental_snapshot as snapshot


def ready_db(tmp_path):
    cfg = Config(tmp_path / "source-data")
    db.migrate(cfg)
    with db.session(cfg) as conn:
        journal.install_tracking(conn)
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('shared-node','goal','Shared')"
        )
        conn.execute(
            "INSERT INTO ai_messages(t,conv,role,mode,content) "
            "VALUES(1,'main','user','assistant','private conversation')"
        )
        conn.execute(
            "INSERT INTO kb_docs(t,title,file,chars,chunks) "
            "VALUES(1,'Private book','book.pdf',100,1)"
        )
        conn.execute(
            "INSERT INTO kb_chunks(doc_id,idx,locator,text) "
            "VALUES(1,0,'p. 1','private source text')"
        )
    return cfg


def test_checkpoint_contains_shared_rows_but_no_personal_or_sync_data(tmp_path):
    cfg = ready_db(tmp_path)
    destination = tmp_path / "cloud-copy" / "lifegraph.lgrsync.db"

    info = snapshot.build_shared_snapshot(cfg.db_path, destination)

    conn = sqlite3.connect(destination)
    try:
        tables = schema.user_tables(conn)
        assert tables == set(schema.SHARED_TABLES)
        assert conn.execute("SELECT title FROM nodes WHERE id='shared-node'").fetchone()[0] == "Shared"
        assert "ai_messages" not in tables
        assert "kb_docs" not in tables
        assert "sync_v2_meta" not in tables
    finally:
        conn.close()

    assert info.row_counts["nodes"] == 1
    assert info.shared_fingerprint
    assert info.file_size == destination.stat().st_size


def test_snapshot_creation_does_not_change_source_personal_data_or_journal(tmp_path):
    cfg = ready_db(tmp_path)
    with db.reader(cfg) as conn:
        before_private = conn.execute("SELECT content FROM ai_messages").fetchone()[0]
        before_pending = len(journal.pending_transactions(conn))
        before_tables = schema.user_tables(conn)

    snapshot.build_shared_snapshot(cfg.db_path, tmp_path / "snapshot.db")

    with db.reader(cfg) as conn:
        after_private = conn.execute("SELECT content FROM ai_messages").fetchone()[0]
        after_pending = len(journal.pending_transactions(conn))
        after_tables = schema.user_tables(conn)

    assert after_private == before_private
    assert after_pending == before_pending
    assert after_tables == before_tables


def test_snapshot_rejects_unclassified_table_and_preserves_source(tmp_path):
    cfg = ready_db(tmp_path)
    with db.session(cfg) as conn:
        conn.execute("CREATE TABLE unknown_data(id TEXT PRIMARY KEY)")
    destination = tmp_path / "snapshot.db"

    with pytest.raises(schema.SchemaClassificationError, match="не классифицированы"):
        snapshot.build_shared_snapshot(cfg.db_path, destination)

    assert not destination.exists()
    with db.reader(cfg) as conn:
        assert conn.execute("SELECT COUNT(*) FROM unknown_data").fetchone()[0] == 0


def test_existing_destination_is_never_overwritten(tmp_path):
    cfg = ready_db(tmp_path)
    destination = tmp_path / "snapshot.db"
    destination.write_bytes(b"keep")

    with pytest.raises(snapshot.SnapshotError, match="уже существует"):
        snapshot.build_shared_snapshot(cfg.db_path, destination)

    assert destination.read_bytes() == b"keep"


def test_snapshot_inspection_rejects_local_only_tables(tmp_path):
    cfg = ready_db(tmp_path)
    bad = tmp_path / "bad.db"
    source = sqlite3.connect(cfg.db_path)
    target = sqlite3.connect(bad)
    try:
        source.backup(target)
        target.commit()
    finally:
        source.close()
        target.close()

    with pytest.raises(snapshot.SnapshotError, match="локальные таблицы"):
        snapshot.inspect_shared_snapshot(bad)


def test_replace_shared_rows_copies_shared_autoincrement_sequence_exactly(tmp_path, monkeypatch):
    cfg = ready_db(tmp_path)
    monkeypatch.setattr(
        schema,
        "SHARED_TABLES",
        schema.SHARED_TABLES | {"seq_probe"},
    )
    source = sqlite3.connect(cfg.db_path)
    source.row_factory = sqlite3.Row
    destination_path = tmp_path / "destination.db"
    destination = sqlite3.connect(destination_path)
    destination.row_factory = sqlite3.Row
    try:
        source.execute(
            "CREATE TABLE seq_probe(id INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT)"
        )
        destination.execute(
            "CREATE TABLE seq_probe(id INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT)"
        )
        source.execute("INSERT INTO seq_probe(value) VALUES('checkpoint')")
        source.commit()
        destination.execute("INSERT INTO seq_probe(id,value) VALUES(99,'stale')")
        destination.execute("DELETE FROM seq_probe")
        destination.commit()

        snapshot.replace_shared_rows(destination, source)

        source_seq = source.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='seq_probe'"
        ).fetchone()[0]
        destination_seq = destination.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='seq_probe'"
        ).fetchone()[0]
        assert source_seq == 1
        assert destination_seq == source_seq
        assert [
            tuple(row)
            for row in destination.execute("SELECT id,value FROM seq_probe")
        ] == [(1, "checkpoint")]
    finally:
        destination.close()
        source.close()
