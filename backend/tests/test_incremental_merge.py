from __future__ import annotations

import sqlite3

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_merge as merge
from lifegraph import incremental_snapshot as snapshot


def make_db(path):
    cfg = Config(path)
    db.migrate(cfg)
    return cfg


def add_node(cfg, node_id, title):
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES(?,?,?)",
            (node_id, "goal", title),
        )


def update_node(cfg, node_id, title):
    with db.session(cfg) as conn:
        conn.execute("UPDATE nodes SET title=? WHERE id=?", (title, node_id))


def delete_node(cfg, node_id):
    with db.session(cfg) as conn:
        conn.execute("DELETE FROM nodes WHERE id=?", (node_id,))


def copy_database(source_path, target_path):
    source = sqlite3.connect(source_path)
    target = sqlite3.connect(target_path)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()
    return target_path


def get_node(path, node_id):
    conn = sqlite3.connect(path)
    try:
        row = conn.execute("SELECT id,title FROM nodes WHERE id=?", (node_id,)).fetchone()
        return row
    finally:
        conn.close()


def test_independent_changes_on_different_rows_are_merged(tmp_path):
    base_cfg = make_db(tmp_path / "base")
    add_node(base_cfg, "base", "Base")
    base_snapshot = tmp_path / "base-shared.db"
    snapshot.build_shared_snapshot(base_cfg.db_path, base_snapshot)

    local_cfg = make_db(tmp_path / "local")
    copy_database(base_cfg.db_path, local_cfg.db_path)
    remote_cfg = make_db(tmp_path / "remote")
    copy_database(base_cfg.db_path, remote_cfg.db_path)

    add_node(local_cfg, "local-only", "Local")
    add_node(remote_cfg, "remote-only", "Remote")
    remote_snapshot = tmp_path / "remote-shared.db"
    snapshot.build_shared_snapshot(remote_cfg.db_path, remote_snapshot)

    output = tmp_path / "merged-shared.db"
    result = merge.merge_shared_databases(
        base_snapshot, local_cfg.db_path, remote_snapshot, output
    )

    assert get_node(output, "local-only") == ("local-only", "Local")
    assert get_node(output, "remote-only") == ("remote-only", "Remote")
    assert result.local_change_count == 1
    assert result.remote_change_count == 1


def test_conflicting_changes_to_same_row_are_not_resolved_automatically(tmp_path):
    base_cfg = make_db(tmp_path / "base")
    add_node(base_cfg, "same", "Base")
    base_snapshot = tmp_path / "base-shared.db"
    snapshot.build_shared_snapshot(base_cfg.db_path, base_snapshot)

    local_cfg = make_db(tmp_path / "local")
    copy_database(base_cfg.db_path, local_cfg.db_path)
    remote_cfg = make_db(tmp_path / "remote")
    copy_database(base_cfg.db_path, remote_cfg.db_path)
    update_node(local_cfg, "same", "Local")
    update_node(remote_cfg, "same", "Remote")
    remote_snapshot = tmp_path / "remote-shared.db"
    snapshot.build_shared_snapshot(remote_cfg.db_path, remote_snapshot)
    output = tmp_path / "merged.db"

    with pytest.raises(merge.MergeConflictError) as caught:
        merge.merge_shared_databases(base_snapshot, local_cfg.db_path, remote_snapshot, output)

    assert caught.value.conflicts[0]["table"] == "nodes"
    assert caught.value.conflicts[0]["base"]["title"] == "Base"
    assert caught.value.conflicts[0]["local"]["title"] == "Local"
    assert caught.value.conflicts[0]["remote"]["title"] == "Remote"
    assert not output.exists()


def test_identical_changes_to_same_row_merge_without_conflict(tmp_path):
    base_cfg = make_db(tmp_path / "base")
    add_node(base_cfg, "same", "Base")
    base_snapshot = tmp_path / "base-shared.db"
    snapshot.build_shared_snapshot(base_cfg.db_path, base_snapshot)

    local_cfg = make_db(tmp_path / "local")
    copy_database(base_cfg.db_path, local_cfg.db_path)
    remote_cfg = make_db(tmp_path / "remote")
    copy_database(base_cfg.db_path, remote_cfg.db_path)
    update_node(local_cfg, "same", "Same result")
    update_node(remote_cfg, "same", "Same result")
    remote_snapshot = tmp_path / "remote-shared.db"
    snapshot.build_shared_snapshot(remote_cfg.db_path, remote_snapshot)

    output = tmp_path / "merged.db"
    merge.merge_shared_databases(base_snapshot, local_cfg.db_path, remote_snapshot, output)
    assert get_node(output, "same") == ("same", "Same result")


def test_delete_vs_update_is_a_conflict(tmp_path):
    base_cfg = make_db(tmp_path / "base")
    add_node(base_cfg, "same", "Base")
    base_snapshot = tmp_path / "base-shared.db"
    snapshot.build_shared_snapshot(base_cfg.db_path, base_snapshot)

    local_cfg = make_db(tmp_path / "local")
    copy_database(base_cfg.db_path, local_cfg.db_path)
    remote_cfg = make_db(tmp_path / "remote")
    copy_database(base_cfg.db_path, remote_cfg.db_path)
    delete_node(local_cfg, "same")
    update_node(remote_cfg, "same", "Remote")
    remote_snapshot = tmp_path / "remote-shared.db"
    snapshot.build_shared_snapshot(remote_cfg.db_path, remote_snapshot)

    with pytest.raises(merge.MergeConflictError):
        merge.merge_shared_databases(
            base_snapshot, local_cfg.db_path, remote_snapshot, tmp_path / "merged.db"
        )


def test_merged_foreign_key_violation_is_not_silently_accepted(tmp_path):
    base_cfg = make_db(tmp_path / "base")
    add_node(base_cfg, "parent", "Parent")
    add_node(base_cfg, "other", "Other")
    base_snapshot = tmp_path / "base-shared.db"
    snapshot.build_shared_snapshot(base_cfg.db_path, base_snapshot)

    local_cfg = make_db(tmp_path / "local")
    copy_database(base_cfg.db_path, local_cfg.db_path)
    remote_cfg = make_db(tmp_path / "remote")
    copy_database(base_cfg.db_path, remote_cfg.db_path)

    with db.session(local_cfg) as conn:
        conn.execute(
            "INSERT INTO edges(id,source,target,type) VALUES('local-edge','parent','other','part')"
        )
    delete_node(remote_cfg, "parent")
    remote_snapshot = tmp_path / "remote-shared.db"
    snapshot.build_shared_snapshot(remote_cfg.db_path, remote_snapshot)

    with pytest.raises(merge.MergeConflictError, match="конфликт"):
        merge.merge_shared_databases(
            base_snapshot, local_cfg.db_path, remote_snapshot, tmp_path / "merged.db"
        )
