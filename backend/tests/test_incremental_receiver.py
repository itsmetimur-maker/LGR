from __future__ import annotations

import sqlite3

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_engine as engine
from lifegraph import incremental_journal as journal
from lifegraph import incremental_receiver as receiver
from lifegraph import incremental_protocol as protocol


PASSWORD = "test-password-for-incremental-receiver"


def make_db(tmp_path, name):
    cfg = Config(tmp_path / name)
    db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('base','goal','Base')"
        )
        conn.execute(
            "INSERT INTO ai_messages(t,conv,role,mode,content) "
            "VALUES(1,'local','user','assistant','private note')"
        )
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


def node_title(path, node_id):
    with sqlite3.connect(path) as conn:
        row = conn.execute("SELECT title FROM nodes WHERE id=?", (node_id,)).fetchone()
        return row[0] if row else None


def test_receive_prepares_remote_insert_without_touching_live_or_personal_data(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)

    add_node(source, "remote", "Remote row")
    engine.publish_pending(source, log, PASSWORD)
    staging = tmp_path / "staging" / "target.db"

    plan = receiver.prepare_receive(target, log, PASSWORD, staging)

    assert plan.applied_transactions == 1
    assert node_title(staging, "remote") == "Remote row"
    assert node_title(target.db_path, "remote") is None
    with sqlite3.connect(staging) as conn:
        assert conn.execute("SELECT content FROM ai_messages").fetchone()[0] == "private note"
    with sqlite3.connect(target.db_path) as conn:
        assert conn.execute("SELECT content FROM ai_messages").fetchone()[0] == "private note"


def test_receive_conflict_preserves_live_database_and_removes_failed_stage(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)

    update_node(source, "base", "Remote version")
    engine.publish_pending(source, log, PASSWORD)
    update_node(target, "base", "Local version")
    staging = tmp_path / "staging" / "conflict.db"

    with pytest.raises(Exception, match="конфликт"):
        receiver.prepare_receive(target, log, PASSWORD, staging)

    assert node_title(target.db_path, "base") == "Local version"
    assert not staging.exists()
    with sqlite3.connect(target.db_path) as conn:
        conflict = conn.execute(
            "SELECT table_name,local_json,remote_after_json,resolved_utc "
            "FROM sync_v2_conflicts ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert conflict is not None
    assert conflict[0] == "nodes"
    assert '"Local version"' in conflict[1]
    assert '"Remote version"' in conflict[2]
    assert conflict[3] is None


def test_registration_refuses_a_different_existing_shared_database(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    add_node(target, "independent", "Independent local data")

    with pytest.raises(receiver.ReceiveError, match="не совпадает"):
        receiver.register_device(target, log, PASSWORD)

    assert node_title(target.db_path, "independent") == "Independent local data"


def test_receive_is_idempotent_when_event_receipt_is_already_in_local_copy(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)
    add_node(source, "once", "Once")
    engine.publish_pending(source, log, PASSWORD)

    first = receiver.prepare_receive(target, log, PASSWORD, tmp_path / "first.db")
    # Simulate the receipt having been persisted locally after a prior successful
    # apply, while leaving the source test fixture untouched.
    local = sqlite3.connect(target.db_path)
    stage = sqlite3.connect(first.staging_path)
    try:
        stage.backup(local)
        local.commit()
    finally:
        stage.close()
        local.close()

    second = receiver.prepare_receive(target, log, PASSWORD, tmp_path / "second.db")
    assert second.applied_transactions == 0
    assert node_title(second.staging_path, "once") == "Once"



def test_commit_receive_promotes_shared_rows_and_preserves_live_personal_data(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)
    add_node(source, "remote", "Remote row")
    engine.publish_pending(source, log, PASSWORD)

    staging = tmp_path / "staging" / "target.db"
    plan = receiver.prepare_receive(target, log, PASSWORD, staging)
    result = receiver.commit_receive(target, plan, log, PASSWORD)

    assert result["already_committed"] is False
    assert node_title(target.db_path, "remote") == "Remote row"
    with sqlite3.connect(target.db_path) as conn:
        assert conn.execute("SELECT content FROM ai_messages").fetchone()[0] == "private note"
    repeated = receiver.commit_receive(target, plan, log, PASSWORD)
    assert repeated["already_committed"] is True


def test_commit_receive_refuses_live_changes_after_prepare(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)
    add_node(source, "remote", "Remote row")
    engine.publish_pending(source, log, PASSWORD)

    plan = receiver.prepare_receive(
        target, log, PASSWORD, tmp_path / "staging" / "target.db"
    )
    add_node(target, "new-local", "Changed after preparation")

    with pytest.raises(receiver.ReceiveError, match="изменились после подготовки"):
        receiver.commit_receive(target, plan, log, PASSWORD)

    assert node_title(target.db_path, "remote") is None
    assert node_title(target.db_path, "new-local") == "Changed after preparation"


def test_commit_receive_does_not_replace_local_autoincrement_high_watermark(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)
    add_node(source, "remote", "Remote row")
    engine.publish_pending(source, log, PASSWORD)

    plan = receiver.prepare_receive(
        target, log, PASSWORD, tmp_path / "staging" / "target.db"
    )
    receiver.commit_receive(target, plan, log, PASSWORD)

    with sqlite3.connect(target.db_path) as conn:
        conn.execute(
            "INSERT INTO ai_messages(t,conv,role,mode,content) "
            "VALUES(2,'local','user','assistant','second private note')"
        )
        conn.commit()
        assert conn.execute(
            "SELECT COUNT(*) FROM ai_messages"
        ).fetchone()[0] == 2



def test_ack_is_appended_only_after_commit_and_is_idempotent(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)
    add_node(source, "remote", "Remote row")
    engine.publish_pending(source, log, PASSWORD)

    plan = receiver.prepare_receive(
        target, log, PASSWORD, tmp_path / "staging" / "target.db"
    )
    receiver.commit_receive(target, plan, log, PASSWORD)
    first = receiver.acknowledge_receive(target, log, PASSWORD)
    second = receiver.acknowledge_receive(target, log, PASSWORD)
    state = protocol.read_log(log, PASSWORD, include_frames=True)

    assert first["appended"] is True
    assert second["appended"] is False
    assert state.frame_count == 5
    assert state.last_frame["type"] == "ACK"
    assert state.last_frame["vector"] == {"device-a": 1}


def test_ack_is_refused_when_local_shared_state_has_unapplied_changes(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)
    add_node(source, "remote", "Remote row")
    engine.publish_pending(source, log, PASSWORD)

    with pytest.raises(receiver.ReceiveError, match="не все удалённые транзакции применены"):
        receiver.acknowledge_receive(target, log, PASSWORD)

    assert protocol.read_log(log, PASSWORD).frame_count == 4



def test_new_device_can_register_at_checkpoint_and_catch_up_after_events_exist(tmp_path):
    source = make_db(tmp_path, "source")
    target = make_db(tmp_path, "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    add_node(source, "already-published", "Published before registration")
    engine.publish_pending(source, log, PASSWORD)

    registration = receiver.register_device(target, log, PASSWORD)
    assert registration["already_registered"] is False
    plan = receiver.prepare_receive(
        target, log, PASSWORD, tmp_path / "staging" / "late-device.db"
    )
    receiver.commit_receive(target, plan, log, PASSWORD)
    ack = receiver.acknowledge_receive(target, log, PASSWORD)

    assert node_title(target.db_path, "already-published") == "Published before registration"
    assert ack["appended"] is True
