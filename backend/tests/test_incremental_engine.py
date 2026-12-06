from __future__ import annotations

import sqlite3

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_engine as engine
from lifegraph import incremental_journal as journal
from lifegraph import incremental_protocol as protocol


PASSWORD = "test-password-for-incremental-engine"


def make_db(tmp_path):
    cfg = Config(tmp_path / "data")
    db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('base','goal','Base row')"
        )
        conn.execute(
            "INSERT INTO ai_messages(t,conv,role,mode,content) "
            "VALUES(1,'local','user','assistant','private')"
        )
    return cfg


def add_node(cfg, node_id, title):
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES(?,?,?)",
            (node_id, "goal", title),
        )


def test_initialize_creates_encrypted_checkpoint_without_personal_tables(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "cloud" / "lifegraph.lgrsync"

    state = engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    restored = tmp_path / "restored.db"
    info = engine.inspect_checkpoint(log, PASSWORD, restored)

    assert state.frame_count == 2
    assert info.shared_fingerprint
    conn = sqlite3.connect(restored)
    try:
        names = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        assert "nodes" in names
        assert "ai_messages" not in names
        assert conn.execute("SELECT title FROM nodes WHERE id='base'").fetchone()[0] == "Base row"
    finally:
        conn.close()


def test_initialize_never_overwrites_existing_cloud_file(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "lifegraph.lgrsync"
    first = engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    before = log.read_bytes()

    with pytest.raises(engine.ExchangeError, match="уже существует"):
        engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")

    assert log.read_bytes() == before
    assert first.file_hash == protocol.read_log(log, PASSWORD).file_hash


def test_publish_appends_only_new_local_transactions(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    add_node(cfg, "new-one", "New one")
    add_node(cfg, "new-two", "New two")

    result = engine.publish_pending(cfg, log, PASSWORD)
    again = engine.publish_pending(cfg, log, PASSWORD)
    state = protocol.read_log(log, PASSWORD, include_frames=True)

    assert result["appended"] == 2
    assert again["appended"] == 0
    assert state.frame_count == 4
    assert [frame["sequence"] for frame in state.frames if frame["type"] == "EVENT_BATCH"] == [1, 2]


def test_checkpoint_vector_covers_transactions_already_in_snapshot(tmp_path):
    cfg = make_db(tmp_path)
    with db.session(cfg) as conn:
        journal.install_tracking(conn)
    add_node(cfg, "before-cloud", "Already in checkpoint")
    log = tmp_path / "lifegraph.lgrsync"

    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    result = engine.publish_pending(cfg, log, PASSWORD)
    state = protocol.read_log(log, PASSWORD, include_frames=True)

    assert result["appended"] == 0
    assert result["covered_by_checkpoint"] == 1
    assert state.frame_count == 2


def test_publish_recovers_append_completed_before_local_export_mark(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    add_node(cfg, "crash-window", "Crash window")

    with sqlite3.connect(cfg.db_path) as conn:
        batch = journal.pending_transactions(conn)[0]
    state = protocol.read_log(log, PASSWORD)
    protocol.append_frame(log, PASSWORD, batch, expected_file_hash=state.file_hash)

    result = engine.publish_pending(cfg, log, PASSWORD)
    verified = protocol.read_log(log, PASSWORD, include_frames=True)

    assert result["appended"] == 0
    assert result["recovered_existing"] == 1
    assert verified.frame_count == 3


def test_publish_rejects_same_event_identity_with_different_content(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    add_node(cfg, "tamper", "Original")
    with sqlite3.connect(cfg.db_path) as conn:
        batch = journal.pending_transactions(conn)[0]
    altered = dict(batch)
    altered["created_utc"] = "altered"
    state = protocol.read_log(log, PASSWORD)
    protocol.append_frame(log, PASSWORD, altered, expected_file_hash=state.file_hash)

    with pytest.raises(engine.ExchangeError, match="другим содержимым"):
        engine.publish_pending(cfg, log, PASSWORD)



def test_publisher_records_its_own_event_as_applied_for_ack(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    add_node(cfg, "published", "Published")
    engine.publish_pending(cfg, log, PASSWORD)

    with db.reader(cfg) as conn:
        row = conn.execute(
            "SELECT event_hash FROM sync_v2_applied WHERE device_id='device-a' AND sequence=1"
        ).fetchone()
    assert row is not None
    from lifegraph import incremental_receiver as receiver
    ack = receiver.acknowledge_receive(cfg, log, PASSWORD)
    assert ack["appended"] is True


def test_limited_publish_does_not_claim_full_local_state_is_acknowledgeable(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    add_node(cfg, "one", "One")
    add_node(cfg, "two", "Two")

    result = engine.publish_pending(cfg, log, PASSWORD, limit=1)
    assert result["appended"] == 1
    from lifegraph import incremental_receiver as receiver
    with pytest.raises(Exception, match="ACK запрещён"):
        receiver.acknowledge_receive(cfg, log, PASSWORD)



def test_event_from_unregistered_device_is_rejected(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    from lifegraph import incremental_protocol as protocol
    state = protocol.read_log(log, PASSWORD)
    fake = {
        "type": "EVENT_BATCH",
        "device_id": "not-registered",
        "sequence": 1,
        "transaction_id": "foreign-tx",
        "created_utc": "2026-12-06T00:00:00+00:00",
        "changes": [{"ordinal": 0}],
    }
    protocol.append_frame(log, PASSWORD, fake, expected_file_hash=state.file_hash)

    with pytest.raises(engine.ExchangeError, match="незарегистрированное устройство"):
        engine.publish_pending(cfg, log, PASSWORD)


def test_ack_cannot_claim_events_not_yet_present_in_log(tmp_path):
    cfg = make_db(tmp_path)
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    from lifegraph import incremental_protocol as protocol
    state = protocol.read_log(log, PASSWORD)
    fake_ack = {
        "type": "ACK",
        "device_id": "device-a",
        "vector": {"device-a": 999},
        "shared_fingerprint": "a" * 64,
        "observed_file_hash": "b" * 64,
    }
    protocol.append_frame(log, PASSWORD, fake_ack, expected_file_hash=state.file_hash)

    with pytest.raises(engine.ExchangeError, match="ещё не опубликованные"):
        engine.publish_pending(cfg, log, PASSWORD)



def test_initialize_refuses_existing_legacy_snapshot_folder(tmp_path):
    cfg = make_db(tmp_path)
    folder = tmp_path / "cloud"
    folder.mkdir()
    old_snapshot = folder / "5bc7f34c2a924e41a2d569ce2fb182bf.lgrsync"
    old_snapshot.write_bytes(b"preserve old file")
    log = folder / "lifegraph.lgrsync"

    with pytest.raises(engine.ExchangeError, match="файлы прежней синхронизации"):
        engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")

    assert old_snapshot.read_bytes() == b"preserve old file"
    assert not log.exists()


def test_publish_conflict_preserves_local_change_and_records_cloud_row(tmp_path):
    cfg = make_db(tmp_path)
    from lifegraph import incremental_receiver as receiver

    target = make_db(tmp_path / "second-device")
    log = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(cfg, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)

    with db.session(cfg) as conn:
        conn.execute("UPDATE nodes SET title='Remote version' WHERE id='base'")
    engine.publish_pending(cfg, log, PASSWORD)

    with db.session(target) as conn:
        conn.execute("UPDATE nodes SET title='Local version' WHERE id='base'")
    before_frames = protocol.read_log(log, PASSWORD).frame_count

    with pytest.raises(engine.ExchangeError, match="конфликтует"):
        engine.publish_pending(target, log, PASSWORD)

    with db.reader(target) as conn:
        local_title = conn.execute(
            "SELECT title FROM nodes WHERE id='base'"
        ).fetchone()[0]
        conflict = conn.execute(
            "SELECT local_json,remote_before_json,remote_after_json,resolved_utc "
            "FROM sync_v2_conflicts ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert local_title == "Local version"
    assert conflict is not None
    assert '"Local version"' in conflict["local_json"]
    assert '"Base row"' in conflict["remote_before_json"]
    assert '"Remote version"' in conflict["remote_after_json"]
    assert conflict["resolved_utc"] is None
    assert protocol.read_log(log, PASSWORD).frame_count == before_frames
