from __future__ import annotations

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_schema as schema


def migrated_db(tmp_path):
    cfg = Config(tmp_path)
    db.migrate(cfg)
    return cfg


def test_current_schema_is_fully_classified_and_shared_tables_have_keys(tmp_path):
    cfg = migrated_db(tmp_path)
    with db.reader(cfg) as conn:
        shared = schema.assert_schema_classified(conn)

    assert set(shared) == schema.SHARED_TABLES
    assert "ai_embeddings" in schema.LOCAL_ONLY_TABLES
    assert "change_log" in schema.LOCAL_ONLY_TABLES
    assert "finance_operations" in shared
    assert "kb_docs" not in shared


def test_unknown_table_blocks_sync_until_explicitly_classified(tmp_path):
    cfg = migrated_db(tmp_path)
    with db.session(cfg) as conn:
        conn.execute("CREATE TABLE future_feature (id TEXT PRIMARY KEY, value TEXT)")
        with pytest.raises(schema.SchemaClassificationError, match="не классифицированы"):
            schema.assert_schema_classified(conn)


def test_blob_column_in_shared_table_blocks_sync(tmp_path):
    cfg = migrated_db(tmp_path)
    with db.session(cfg) as conn:
        conn.execute("ALTER TABLE nodes ADD COLUMN unsafe_payload BLOB")
        with pytest.raises(schema.SchemaClassificationError, match="BLOB"):
            schema.assert_schema_classified(conn)


def test_shared_schema_fingerprint_is_stable_and_changes_with_ddl(tmp_path):
    cfg = migrated_db(tmp_path)
    with db.reader(cfg) as conn:
        first = schema.schema_fingerprint(conn)
        second = schema.schema_fingerprint(conn)
    assert first == second

    with db.session(cfg) as conn:
        conn.execute("CREATE INDEX test_sync_v2_nodes_title ON nodes(title)")
    with db.reader(cfg) as conn:
        changed = schema.schema_fingerprint(conn)

    assert changed != first

def test_legacy_incremental_journal_tables_are_local_only(tmp_path):
    cfg = migrated_db(tmp_path)
    with db.session(cfg) as conn:
        conn.execute("CREATE TABLE sync_local_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("CREATE TABLE sync_events (id INTEGER PRIMARY KEY, payload TEXT)")
        conn.execute("CREATE TABLE sync_applied (id TEXT PRIMARY KEY)")
    with db.reader(cfg) as conn:
        shared = set(schema.assert_schema_classified(conn))
    assert shared == schema.SHARED_TABLES
    assert {"sync_local_meta", "sync_events", "sync_applied"} <= schema.LOCAL_ONLY_TABLES
