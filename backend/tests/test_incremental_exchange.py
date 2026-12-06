from __future__ import annotations

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_admin as admin
from lifegraph import incremental_engine as engine
from lifegraph import incremental_exchange as exchange
from lifegraph import incremental_protocol as protocol
from lifegraph import incremental_receiver as receiver


PASSWORD = "test-password-for-full-exchange"


def make_db(path):
    cfg = Config(path)
    db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute("INSERT INTO nodes(id,type,title) VALUES('base','goal','Base')")
        conn.execute(
            "INSERT INTO ai_messages(t,conv,role,mode,content) "
            "VALUES(1,'local','user','assistant','private')"
        )
    return cfg


def add_node(cfg, node_id, title):
    with db.session(cfg) as conn:
        conn.execute("INSERT INTO nodes(id,type,title) VALUES(?,?,?)",
                     (node_id, "goal", title))


def title(cfg, node_id):
    with db.reader(cfg) as conn:
        row = conn.execute("SELECT title FROM nodes WHERE id=?", (node_id,)).fetchone()
        return row[0] if row else None


def test_full_exchange_merges_independent_local_changes_both_directions(tmp_path):
    pc1 = make_db(tmp_path / "pc1")
    pc2 = make_db(tmp_path / "pc2")
    cloud = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(pc1, cloud, PASSWORD, device_id="pc1")
    assert exchange.exchange(pc2, cloud, PASSWORD)["registered_now"] is True

    add_node(pc1, "from-pc1", "PC1")
    add_node(pc2, "from-pc2", "PC2")

    result1 = exchange.exchange(pc1, cloud, PASSWORD)
    assert result1["published_transactions"] == 1
    result2 = exchange.exchange(pc2, cloud, PASSWORD)
    assert result2["published_transactions"] == 1
    assert result2["received_transactions"] == 1
    assert title(pc2, "from-pc1") == "PC1"
    assert title(pc2, "from-pc2") == "PC2"

    result1 = exchange.exchange(pc1, cloud, PASSWORD)
    assert result1["received_transactions"] == 1
    assert title(pc1, "from-pc1") == "PC1"
    assert title(pc1, "from-pc2") == "PC2"

    for cfg in (pc1, pc2):
        with db.reader(cfg) as conn:
            assert conn.execute("SELECT content FROM ai_messages").fetchone()[0] == "private"


def test_full_exchange_refuses_same_row_conflict_and_records_evidence(tmp_path):
    pc1 = make_db(tmp_path / "pc1")
    pc2 = make_db(tmp_path / "pc2")
    cloud = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(pc1, cloud, PASSWORD, device_id="pc1")
    exchange.exchange(pc2, cloud, PASSWORD)

    with db.session(pc1) as conn:
        conn.execute("UPDATE nodes SET title='PC1 version' WHERE id='base'")
    with db.session(pc2) as conn:
        conn.execute("UPDATE nodes SET title='PC2 version' WHERE id='base'")

    exchange.exchange(pc1, cloud, PASSWORD)
    with pytest.raises(exchange.ExchangeError, match="конфликт"):
        exchange.exchange(pc2, cloud, PASSWORD)

    assert title(pc2, "base") == "PC2 version"
    with db.reader(pc2) as conn:
        row = conn.execute(
            "SELECT table_name,local_json,remote_after_json,resolved_utc "
            "FROM sync_v2_conflicts ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row is not None
    assert row["table_name"] == "nodes"
    assert '"PC2 version"' in row["local_json"]
    assert '"PC1 version"' in row["remote_after_json"]
    assert row["resolved_utc"] is None
    cloud_state = protocol.read_log(cloud, PASSWORD, include_frames=True)
    assert not any(
        frame.get("type") == "EVENT_BATCH" and frame.get("device_id") == "pc2"
        for frame in cloud_state.frames
    )


def test_ack_is_not_written_when_new_local_change_arrives_during_exchange(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    cloud = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(source, cloud, PASSWORD, device_id="source")
    receiver.register_device(target, cloud, PASSWORD)

    add_node(source, "remote", "Remote")
    engine.publish_pending(source, cloud, PASSWORD)
    plan = receiver.prepare_receive(target, cloud, PASSWORD, tmp_path / "stage" / "target.db")
    receiver.commit_receive(target, plan, cloud, PASSWORD)
    add_node(target, "late", "Late local write")

    with pytest.raises(receiver.ReceiveError, match="неопубликованные изменения"):
        receiver.acknowledge_receive(target, cloud, PASSWORD)
    assert protocol.read_log(cloud, PASSWORD).last_frame_type == "EVENT_BATCH"



def test_full_exchange_automatically_adopts_compacted_checkpoint(tmp_path):
    pc1 = make_db(tmp_path / "pc1")
    pc2 = make_db(tmp_path / "pc2")
    cloud = tmp_path / "cloud" / "lifegraph.lgrsync"
    engine.initialize_log(pc1, cloud, PASSWORD, device_id="pc1")
    exchange.exchange(pc2, cloud, PASSWORD)

    add_node(pc1, "shared", "Shared")
    exchange.exchange(pc1, cloud, PASSWORD)
    exchange.exchange(pc2, cloud, PASSWORD)

    compacted = admin.compact_log(pc1, cloud, PASSWORD)
    result = exchange.exchange(pc2, cloud, PASSWORD)

    assert result["registered_now"] is False
    assert title(pc2, "shared") == "Shared"
    with db.reader(pc2) as conn:
        row = conn.execute(
            "SELECT value FROM sync_v2_receipts WHERE key='file_id'"
        ).fetchone()
    assert row[0] == compacted["new_file_id"]
