from __future__ import annotations

import hashlib

import pytest

from lifegraph import incremental_protocol as protocol
from lifegraph import incremental_schema as schema
from lifegraph import incremental_state as state


PASSWORD = "test-password-for-state-reducer"


def checkpoint(tmp_path):
    snapshot = tmp_path / "shared.db"
    snapshot.write_bytes(b"shared sqlite checkpoint")
    return state.checkpoint_payload(
        snapshot,
        schema_version=17,
        schema_fingerprint="a" * 64,
        shared_fingerprint="b" * 64,
        row_counts={table: 0 for table in schema.SHARED_TABLES},
        vector={"device-a": 0},
        created_utc="2026-12-06T10:00:00Z",
    )


def register(device_id, base_vector=None):
    return {
        "type": "DEVICE_REGISTER",
        "device_id": device_id,
        "registered_utc": "2026-12-06T10:05:00Z",
        "checkpoint_file_id": "file-1",
        "checkpoint_shared_fingerprint": "b" * 64,
        "base_vector": base_vector or {},
    }


def ack(device_id, vector):
    return {
        "type": "ACK",
        "device_id": device_id,
        "vector": vector,
        "shared_fingerprint": "c" * 64,
        "observed_file_hash": "d" * 64,
    }


def event(device_id="device-a", sequence=1):
    return {
        "type": "EVENT_BATCH",
        "device_id": device_id,
        "sequence": sequence,
        "transaction_id": f"tx-{device_id}-{sequence}",
        "created_utc": "2026-12-06T10:11:00Z",
        "changes": [{"ordinal": 0, "table": "nodes", "pk": {"id": "n"},
                     "operation": "insert", "before": None,
                     "after": {"id": "n"}}],
    }


def initial_state(tmp_path):
    current = state.reduce_frames([checkpoint(tmp_path)], file_id="file-1")
    current = state.reduce_frame(current, register("device-a"))
    return current


def test_checkpoint_registers_no_device_until_registration_frame(tmp_path):
    frame = checkpoint(tmp_path)
    current = state.reduce_frames([frame])

    assert current.devices == {}
    assert current.vector == {}
    assert not state.can_cleanup_legacy(current)


def test_device_registration_requires_checkpoint_vector_and_file(tmp_path):
    current = state.reduce_frames([checkpoint(tmp_path)], file_id="file-1")
    current = state.reduce_frame(current, register("device-a"))
    current = state.reduce_frame(current, register("device-b"))
    assert set(current.devices) == {"device-a", "device-b"}

    invalid = register("device-c", {"device-a": 1})
    with pytest.raises(state.StateError, match="исходному вектору"):
        state.reduce_frame(current, invalid)


def test_event_sequences_must_be_contiguous_per_registered_device(tmp_path):
    current = initial_state(tmp_path)
    current = state.reduce_frame(current, event(sequence=1))
    assert current.vector == {"device-a": 1}

    with pytest.raises(state.StateError, match="нарушает последовательность"):
        state.reduce_frame(current, event(sequence=3))

    with pytest.raises(state.StateError, match="незарегистрированного"):
        state.reduce_frame(current, event("unknown", 1))


def test_acknowledgements_cannot_claim_future_or_rewind_state(tmp_path):
    current = initial_state(tmp_path)
    current = state.reduce_frame(current, register("device-b"))
    current = state.reduce_frame(current, event(sequence=1))
    current = state.reduce_frame(current, ack("device-a", {"device-a": 1}))

    with pytest.raises(state.StateError, match="будущие события"):
        state.reduce_frame(current, ack("device-b", {"device-a": 2}))

    with pytest.raises(state.StateError, match="откатывать"):
        state.reduce_frame(current, ack("device-a", {}))


def test_compaction_and_legacy_cleanup_wait_for_all_devices(tmp_path):
    current = initial_state(tmp_path)
    current = state.reduce_frame(current, register("device-b"))
    current = state.reduce_frame(current, event(sequence=1))

    assert not state.can_compact(current)
    assert not state.can_cleanup_legacy(current)

    current = state.reduce_frame(current, ack("device-a", {"device-a": 1}))
    assert not state.can_compact(current)
    assert not state.can_cleanup_legacy(current)

    current = state.reduce_frame(current, ack("device-b", {"device-a": 1}))
    assert state.can_compact(current)
    assert state.can_cleanup_legacy(current)


def test_device_cannot_be_retired_before_acknowledging_current_state(tmp_path):
    current = initial_state(tmp_path)
    current = state.reduce_frame(current, register("device-b"))
    current = state.reduce_frame(current, event(sequence=1))
    retire = {
        "type": "DEVICE_RETIRE",
        "device_id": "device-b",
        "retired_by": "device-a",
        "retired_utc": "2026-12-06T10:12:00Z",
    }

    with pytest.raises(state.StateError, match="не подтвердившее"):
        state.reduce_frame(current, retire)


def test_checkpoint_snapshot_extraction_never_overwrites(tmp_path):
    frame = checkpoint(tmp_path)
    destination = tmp_path / "extracted.db"
    digest = state.extract_checkpoint_snapshot(frame, destination)
    assert digest == frame["snapshot_sha256"]
    assert destination.read_bytes() == b"shared sqlite checkpoint"

    with pytest.raises(state.StateError, match="уже существует"):
        state.extract_checkpoint_snapshot(frame, destination)


def test_log_state_is_reduced_streamingly(tmp_path):
    frame = checkpoint(tmp_path)
    path = tmp_path / "lifegraph.lgrsync"
    log = protocol.create_log(path, PASSWORD, frame)
    log = protocol.append_frame(
        path, PASSWORD, register("device-a"), expected_file_hash=log.file_hash
    )
    log = protocol.append_frame(
        path, PASSWORD, register("device-b"), expected_file_hash=log.file_hash
    )
    log = protocol.append_frame(
        path, PASSWORD, event(sequence=1), expected_file_hash=log.file_hash
    )

    reduced, verified = state.read_state(path, PASSWORD)

    assert reduced.frame_count == 4
    assert reduced.vector == {"device-a": 1}
    assert set(reduced.devices) == {"device-a", "device-b"}
    assert verified.frame_count == 4
    assert verified.frames == ()


def test_checkpoint_rejects_vector_for_unknown_device_after_registration(tmp_path):
    frame = checkpoint(tmp_path)
    frame["vector"] = {"unknown-device": 1}
    current = state.reduce_frames([frame])

    with pytest.raises(state.StateError, match="исходному вектору"):
        state.reduce_frame(current, register("device-a", {"unknown-device": 1}))



def test_retired_device_acknowledgement_is_required_only_through_retirement(tmp_path):
    current = state.reduce_frames([checkpoint(tmp_path)])
    current = state.reduce_frame(current, register("device-b"))
    current = state.reduce_frame(current, event(sequence=1))
    current = state.reduce_frame(current, ack("device-a", {"device-a": 1}))
    current = state.reduce_frame(current, ack("device-b", {"device-a": 1}))
    retire = {
        "type": "DEVICE_RETIRE",
        "device_id": "device-b",
        "retired_by": "device-a",
        "retired_utc": "2026-12-06T10:12:00Z",
    }
    current = state.reduce_frame(current, retire)
    current = state.reduce_frame(current, event(sequence=2))
    current = state.reduce_frame(current, ack("device-a", {"device-a": 2}))

    assert current.devices["device-b"].retired_vector == {"device-a": 1}
    assert state.all_devices_acknowledged(current)
    assert state.can_compact(current)



def test_single_registered_device_cannot_compact_even_if_fully_acknowledged(tmp_path):
    current = state.reduce_frames([checkpoint(tmp_path), register("device-a")])
    assert state.can_compact(current) is False
