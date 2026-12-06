from __future__ import annotations

import sqlite3

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_identity as identity
from lifegraph import incremental_journal as journal


def ready_db(path):
    cfg = Config(path)
    db.migrate(cfg)
    with db.session(cfg) as conn:
        journal.install_tracking(conn)
    return cfg


def add_node(cfg):
    with db.session(cfg) as conn:
        conn.execute("INSERT INTO nodes(id,type,title) VALUES('n','goal','Node')")


def test_identity_file_is_created_and_stable(tmp_path):
    cfg = ready_db(tmp_path / "data")
    with db.session(cfg) as conn:
        first = identity.ensure_identity(cfg, conn)
    with db.session(cfg) as conn:
        second = identity.ensure_identity(cfg, conn)

    assert first == second
    assert (cfg.data_dir / ".lifegraph-sync-v2-device-id").read_text().strip() == first
    with db.reader(cfg) as conn:
        assert conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()[0] == first


def test_unpublished_local_transactions_are_reassigned_to_new_identity(tmp_path):
    cfg = ready_db(tmp_path / "data")
    add_node(cfg)
    with db.reader(cfg) as conn:
        old_id = conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()[0]

    with db.session(cfg) as conn:
        new_id = identity.ensure_identity(cfg, conn, "device-new")
        rows = conn.execute(
            "SELECT DISTINCT device_id FROM sync_v2_transactions"
        ).fetchall()

    assert new_id == "device-new"
    assert old_id != new_id
    assert [row[0] for row in rows] == [new_id]
    with db.reader(cfg) as conn:
        pending = journal.pending_transactions(conn)
    assert pending[0]["sequence"] == 1


def test_published_history_cannot_be_reidentified(tmp_path):
    cfg = ready_db(tmp_path / "data")
    add_node(cfg)
    with db.session(cfg) as conn:
        conn.execute("UPDATE sync_v2_transactions SET exported=1")
        with pytest.raises(identity.IdentityError, match="Отсутствует файл идентичности"):
            identity.ensure_identity(cfg, conn)


def test_database_copy_without_identity_file_gets_new_id_if_history_unpublished(tmp_path):
    source = ready_db(tmp_path / "source")
    add_node(source)
    copied = Config(tmp_path / "copied")
    db.migrate(copied)
    with sqlite3.connect(source.db_path) as src, sqlite3.connect(copied.db_path) as dst:
        src.backup(dst)

    with db.session(copied) as conn:
        copied_id = identity.ensure_identity(copied, conn)
    with db.reader(source) as conn:
        source_id = conn.execute(
            "SELECT value FROM sync_v2_meta WHERE key='device_id'"
        ).fetchone()[0]
    assert copied_id != source_id
    assert (copied.data_dir / ".lifegraph-sync-v2-device-id").is_file()


def test_database_copy_with_receipts_cannot_silently_reuse_identity(tmp_path):
    source = ready_db(tmp_path / "source")
    with db.session(source) as conn:
        identity.ensure_identity(source, conn, "device-a")
        conn.execute(
            "INSERT INTO sync_v2_receipts(key,value) VALUES('file_id','cloud-file')"
        )
    copied = Config(tmp_path / "copied")
    db.migrate(copied)
    with sqlite3.connect(source.db_path) as src, sqlite3.connect(copied.db_path) as dst:
        src.backup(dst)

    with db.session(copied) as conn:
        with pytest.raises(identity.IdentityError, match="Отсутствует файл идентичности"):
            identity.ensure_identity(copied, conn)


def test_explicit_id_cannot_override_existing_identity_file(tmp_path):
    cfg = ready_db(tmp_path / "data")
    with db.session(cfg) as conn:
        identity.ensure_identity(cfg, conn, "device-a")
        with pytest.raises(identity.IdentityError, match="не совпадает"):
            identity.ensure_identity(cfg, conn, "device-b")
