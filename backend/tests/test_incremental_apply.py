from __future__ import annotations

from copy import deepcopy

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_apply as apply
from lifegraph import incremental_journal as journal


def ready_db(tmp_path, name):
    cfg = Config(tmp_path / name)
    db.migrate(cfg)
    with db.session(cfg) as conn:
        journal.install_tracking(conn)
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


def pending(cfg):
    with db.reader(cfg) as conn:
        return journal.pending_transactions(conn)


def apply_one(cfg, batch):
    with db.session(cfg) as conn:
        return apply.apply_batch(conn, batch)


def get_node(cfg, node_id):
    with db.reader(cfg) as conn:
        row = conn.execute("SELECT id,title FROM nodes WHERE id=?", (node_id,)).fetchone()
        return dict(row) if row else None


def test_remote_insert_is_applied_and_not_rejournaled(tmp_path):
    source = ready_db(tmp_path, "source")
    target = ready_db(tmp_path, "target")
    add_node(source, "shared", "Shared")
    batch = pending(source)[0]

    assert apply_one(target, batch) is True
    assert get_node(target, "shared") == {"id": "shared", "title": "Shared"}
    assert pending(target) == []

    with db.reader(target) as conn:
        receipt = conn.execute(
            "SELECT event_hash FROM sync_v2_applied WHERE device_id=? AND sequence=?",
            (batch["device_id"], batch["sequence"]),
        ).fetchone()
    assert receipt is not None


def test_repeated_identical_event_is_idempotent(tmp_path):
    source = ready_db(tmp_path, "source")
    target = ready_db(tmp_path, "target")
    add_node(source, "shared", "Shared")
    batch = pending(source)[0]

    assert apply_one(target, batch) is True
    assert apply_one(target, batch) is False
    assert get_node(target, "shared") == {"id": "shared", "title": "Shared"}


def test_same_event_identity_with_different_content_is_rejected(tmp_path):
    source = ready_db(tmp_path, "source")
    target = ready_db(tmp_path, "target")
    add_node(source, "shared", "Shared")
    batch = pending(source)[0]
    apply_one(target, batch)
    altered = deepcopy(batch)
    altered["created_utc"] = "different"

    with pytest.raises(apply.ApplyError, match="разные данные"):
        apply_one(target, altered)


def test_update_conflict_preserves_local_row_and_reports_both_versions(tmp_path):
    source = ready_db(tmp_path, "source")
    target = ready_db(tmp_path, "target")
    add_node(source, "shared", "Base")
    add_node(target, "shared", "Base")

    # The independently-created insert is identical, so it is safe to acknowledge.
    assert apply_one(target, pending(source)[0]) is True
    update_node(source, "shared", "Remote")
    update_node(target, "shared", "Local")
    remote_update = pending(source)[1]

    with pytest.raises(apply.ConflictError) as caught:
        apply_one(target, remote_update)

    assert get_node(target, "shared") == {"id": "shared", "title": "Local"}
    conflict = caught.value.conflicts[0]
    assert conflict["remote_before"]["title"] == "Base"
    assert conflict["remote_after"]["title"] == "Remote"
    assert conflict["local"]["title"] == "Local"


def test_conflict_rolls_back_earlier_changes_in_same_transaction(tmp_path):
    source = ready_db(tmp_path, "source")
    target = ready_db(tmp_path, "target")
    add_node(source, "one", "One")
    add_node(source, "two", "Two")
    # Seed the target with the same base rows.
    add_node(target, "one", "One")
    add_node(target, "two", "Two")
    for batch in pending(source):
        apply_one(target, batch)

    with db.session(source) as conn:
        conn.execute("UPDATE nodes SET title='Remote one' WHERE id='one'")
        conn.execute("UPDATE nodes SET title='Remote two' WHERE id='two'")
    update_node(target, "two", "Local two")
    batch = pending(source)[-1]

    with pytest.raises(apply.ConflictError):
        apply_one(target, batch)

    assert get_node(target, "one") == {"id": "one", "title": "One"}
    assert get_node(target, "two") == {"id": "two", "title": "Local two"}


def test_update_and_delete_apply_with_before_image_checks(tmp_path):
    source = ready_db(tmp_path, "source")
    target = ready_db(tmp_path, "target")
    add_node(source, "shared", "Base")
    batch_insert = pending(source)[0]
    apply_one(target, batch_insert)

    update_node(source, "shared", "Changed")
    batch_update = pending(source)[-1]
    apply_one(target, batch_update)
    assert get_node(target, "shared")["title"] == "Changed"

    with db.session(source) as conn:
        conn.execute("DELETE FROM nodes WHERE id='shared'")
    batch_delete = pending(source)[-1]
    apply_one(target, batch_delete)
    assert get_node(target, "shared") is None

def test_event_batch_rejects_unexpected_top_level_fields(tmp_path):
    source = ready_db(tmp_path, "source")
    target = ready_db(tmp_path, "target")
    add_node(source, "shared", "Shared")
    batch = pending(source)[0]
    batch["untrusted_extra"] = "not part of the protocol"

    with pytest.raises(apply.ApplyError, match="корректная транзакция"):
        apply_one(target, batch)
