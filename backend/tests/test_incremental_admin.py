from __future__ import annotations

import pytest
from pathlib import Path

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_admin as admin
from lifegraph import incremental_engine as engine
from lifegraph import incremental_receiver as receiver
from lifegraph import incremental_protocol as protocol
from lifegraph import incremental_state as sync_state


PASSWORD = "test-password-for-incremental-admin"


def make_db(path):
    cfg = Config(path)
    db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('base','goal','Base')"
        )
    return cfg


def test_sync_status_reports_unacknowledged_device(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)

    status = admin.inspect_sync_state(log, PASSWORD)

    assert len(status["devices"]) == 2
    assert status["can_compact"] is True  # Both devices have acknowledged the checkpoint baseline.
    assert status["vector"] == {}


def test_device_retirement_requires_explicit_confirmation(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    registration = receiver.register_device(target, log, PASSWORD)

    with pytest.raises(admin.AdminError, match="явное подтверждение"):
        admin.retire_device(
            source, log, PASSWORD, registration["device_id"], confirmation="нет"
        )


def test_retired_device_is_removed_from_active_compaction_barrier(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    registration = receiver.register_device(target, log, PASSWORD)

    result = admin.retire_device(
        source, log, PASSWORD, registration["device_id"], confirmation="ДА"
    )
    status = admin.inspect_sync_state(log, PASSWORD)

    assert result["retired"] is True
    assert status["can_compact"] is True
    assert any(item["device_id"] == registration["device_id"] and item["retired"] for item in status["devices"])


def test_retirement_rejects_ack_with_wrong_shared_fingerprint(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    registration = receiver.register_device(target, log, PASSWORD)

    with db.session(source) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('new','goal','New shared state')"
        )
    engine.publish_pending(source, log, PASSWORD)
    plan = receiver.prepare_receive(
        target, log, PASSWORD, tmp_path / "staging" / "target.db"
    )
    receiver.commit_receive(target, plan, log, PASSWORD)
    receiver.acknowledge_receive(target, log, PASSWORD)

    current_log = protocol.read_log(log, PASSWORD)
    protocol.append_frame(
        log,
        PASSWORD,
        {
            "type": "ACK",
            "device_id": registration["device_id"],
            "vector": {"device-a": 1},
            "shared_fingerprint": "0" * 64,
            "observed_file_hash": current_log.file_hash,
        },
        expected_file_hash=current_log.file_hash,
    )

    with pytest.raises(admin.AdminError, match="подтверждения получения"):
        admin.retire_device(
            source, log, PASSWORD, registration["device_id"], confirmation="ДА"
        )


def test_last_active_device_cannot_be_retired(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    registration = receiver.register_device(target, log, PASSWORD)
    admin.retire_device(
        source, log, PASSWORD, registration["device_id"], confirmation="ДА"
    )
    current, _ = sync_state.read_state(log, PASSWORD)

    with pytest.raises(sync_state.StateError, match="Отключение устройства"):
        sync_state.reduce_frame(
            current,
            {
                "type": "DEVICE_RETIRE",
                "device_id": "device-a",
                "retired_by": registration["device_id"],
                "retired_utc": "2026-12-06T12:00:00Z",
            },
        )



def test_compaction_waits_for_both_devices_and_other_device_can_adopt(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)

    with db.session(source) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('remote','goal','Remote')"
        )
    engine.publish_pending(source, log, PASSWORD)

    plan = receiver.prepare_receive(
        target, log, PASSWORD, tmp_path / "staging" / "target.db"
    )
    receiver.commit_receive(target, plan, log, PASSWORD)
    receiver.acknowledge_receive(target, log, PASSWORD)
    receiver.acknowledge_receive(source, log, PASSWORD)

    before = admin.inspect_sync_state(log, PASSWORD)
    assert before["can_compact"] is True

    compacted = admin.compact_log(source, log, PASSWORD)
    after = admin.inspect_sync_state(log, PASSWORD)

    assert compacted["new_file_id"] != compacted["old_file_id"]
    assert after["frame_count"] == 3  # checkpoint plus two device registrations
    assert after["can_compact"] is True
    assert Path(compacted["backup_path"]).is_file()

    adopted = admin.adopt_compacted_log(target, log, PASSWORD)
    assert adopted["adopted"] is True
    with db.reader(target) as conn:
        assert conn.execute(
            "SELECT value FROM sync_v2_receipts WHERE key='file_id'"
        ).fetchone()[0] == compacted["new_file_id"]


def test_compaction_refuses_until_every_active_device_acknowledges(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)
    with db.session(source) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('remote','goal','Remote')"
        )
    engine.publish_pending(source, log, PASSWORD)
    receiver.acknowledge_receive(source, log, PASSWORD)

    with pytest.raises(admin.AdminError, match="не все активные"):
        admin.compact_log(source, log, PASSWORD)



def test_compaction_preserves_retired_device_state(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    registration = receiver.register_device(target, log, PASSWORD)
    admin.retire_device(
        source, log, PASSWORD, registration["device_id"], confirmation="ДА"
    )

    result = admin.compact_log(source, log, PASSWORD)
    status = admin.inspect_sync_state(log, PASSWORD)

    assert result["new_file_id"] != result["old_file_id"]
    retired = next(
        item for item in status["devices"]
        if item["device_id"] == registration["device_id"]
    )
    assert retired["retired"] is True
    assert status["can_compact"] is True



def test_other_device_can_adopt_compaction_while_preserving_new_unpublished_local_change(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)

    receiver.acknowledge_receive(source, log, PASSWORD)
    receiver.acknowledge_receive(target, log, PASSWORD)

    with db.session(target) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('local-after-ack','goal','Local after ACK')"
        )

    compacted = admin.compact_log(source, log, PASSWORD)
    adopted = admin.adopt_compacted_log(target, log, PASSWORD)

    assert adopted["adopted"] is True
    assert adopted["new_file_id"] == compacted["new_file_id"]
    with db.reader(target) as conn:
        assert conn.execute(
            "SELECT title FROM nodes WHERE id='local-after-ack'"
        ).fetchone()[0] == "Local after ACK"
        pending = conn.execute(
            "SELECT sequence,exported FROM sync_v2_transactions ORDER BY sequence"
        ).fetchall()
    assert any(int(row["exported"]) == 0 for row in pending)

    from lifegraph import incremental_exchange
    result = incremental_exchange.exchange(target, log, PASSWORD)
    assert result["published_transactions"] == 1
    assert result["acknowledged"] is True


def test_compaction_rejects_ack_bound_to_different_file_prefix(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)

    with db.session(source) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('remote','goal','Remote')"
        )
    engine.publish_pending(source, log, PASSWORD)
    plan = receiver.prepare_receive(
        target, log, PASSWORD, tmp_path / "staging" / "target.db"
    )
    receiver.commit_receive(target, plan, log, PASSWORD)
    receiver.acknowledge_receive(target, log, PASSWORD)
    receiver.acknowledge_receive(source, log, PASSWORD)

    current = protocol.read_log(log, PASSWORD)
    protocol.append_frame(
        log,
        PASSWORD,
        {
            "type": "ACK",
            "device_id": "device-a",
            "vector": {"device-a": 1},
            "shared_fingerprint": plan.shared_fingerprint,
            "observed_file_hash": "0" * 64,
        },
        expected_file_hash=current.file_hash,
    )

    with pytest.raises(admin.AdminError, match="не на ту версию"):
        admin.compact_log(source, log, PASSWORD)


def test_adopt_compaction_when_new_remote_events_arrived_after_checkpoint(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)
    receiver.acknowledge_receive(source, log, PASSWORD)
    receiver.acknowledge_receive(target, log, PASSWORD)

    with db.session(target) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('local-after-ack','goal','Local after ACK')"
        )

    compacted = admin.compact_log(source, log, PASSWORD)
    with db.session(source) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('remote-after-compact','goal','Remote after compact')"
        )
    engine.publish_pending(source, log, PASSWORD)

    adopted = admin.adopt_compacted_log(target, log, PASSWORD)
    assert adopted["new_file_id"] == compacted["new_file_id"]

    from lifegraph import incremental_exchange
    result = incremental_exchange.exchange(target, log, PASSWORD)

    assert result["published_transactions"] == 1
    assert result["acknowledged"] is True
    with db.reader(target) as conn:
        titles = {
            row["id"]: row["title"]
            for row in conn.execute(
                "SELECT id,title FROM nodes WHERE id IN "
                "('local-after-ack','remote-after-compact')"
            )
        }
    assert titles == {
        "local-after-ack": "Local after ACK",
        "remote-after-compact": "Remote after compact",
    }
