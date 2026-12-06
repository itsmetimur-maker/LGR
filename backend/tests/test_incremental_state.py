from __future__ import annotations

import hashlib

import pytest

from lifegraph import incremental_protocol as protocol
from lifegraph import incremental_schema as schema
from lifegraph import incremental_state as state


PASSWORD = "test-password-for-state-reducer"


def checkpoint(tmp_path, *, required=2, with_legacy=True):
    snapshot = tmp_path / "shared.db"
    snapshot.write_bytes(b"shared sqlite checkpoint")
    files = [{"name": "legacy-root.lgrsync", "sha256": hashlib.sha256(b"legacy").hexdigest()}] if with_legacy else None
    return state.checkpoint_payload(
        snapshot,
        schema_version=17,
        schema_fingerprint="a" * 64,
        shared_fingerprint="b" * 64,
        row_counts={table: 0 for table in schema.SHARED_TABLES},
        device_id="device-a",
        device_label="Home PC",
        registered_utc="2026-12-06T10:00:00Z",
        required_device_count=required,
        legacy_cleanup_files=files,
    )


def register_second():
    return {
        "type": "DEVICE_REGISTER",
        "device_id": "device-b",
        "label": "Work PC",
        "registered_utc": "2026-12-06T10:05:00Z",
        "base_vector": {},
    }


def ack(device_id, vector):
    return {
        "type": "ACK",
        "device_id": device_id,
        "ack_vector": vector,
        "ack_utc": "2026-12-06T10:10:00Z",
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


def test_checkpoint_registers_first_device_and_validates_snapshot_hash(tmp_path):
    frame = checkpoint(tmp_path)
    current = state.reduce_frames([frame])

    assert set(current.devices) == {"device-a"}
    assert current.vector == {}
    assert current.ack_vectors["device-a"] == {}
    assert not state.can_cleanup_legacy(current)


def test_second_device_registration_requires_exact_current_vector(tmp_path):
    frame = checkpoint(tmp_path)
    current = state.reduce_frames([frame])
    current = state.reduce_frame(current, register_second())

    assert set(current.devices) == {"device-a", "device-b"}
    assert current.ack_vectors["device-b"] == {}

    invalid = register_second()
    invalid["base_vector"] = {"device-a": 1}
    with pytest.raises(state.StateError, match="точное текущее"):
        state.reduce_frame(state.reduce_frames([frame]), invalid)


def test_event_sequences_must_be_contiguous_per_registered_device(tmp_path):
    current = state.reduce_frames([checkpoint(tmp_path)])
    current = state.reduce_frame(current, event(sequence=1))
    assert current.vector == {"device-a": 1}

    with pytest.raises(state.StateError, match="пропуск или повтор"):
        state.reduce_frame(current, event(sequence=3))

    with pytest.raises(state.StateError, match="незарегистрированного"):
        state.reduce_frame(current, event("unknown", 1))


def test_acknowledgements_cannot_claim_future_or_rewind_state(tmp_path):
    current = state.reduce_frames([checkpoint(tmp_path)])
    current = state.reduce_frame(current, register_second())
    current = state.reduce_frame(current, event(sequence=1))
    current = state.reduce_frame(current, ack("device-a", {"device-a": 1}))

    with pytest.raises(state.StateError, match="будущие события"):
        state.reduce_frame(current, ack("device-b", {"device-a": 2}))

    with pytest.raises(state.StateError, match="откатывать"):
        state.reduce_frame(current, ack("device-a", {}))


def test_compaction_and_legacy_cleanup_wait_for_all_devices(tmp_path):
    current = state.reduce_frames([checkpoint(tmp_path)])
    current = state.reduce_frame(current, register_second())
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
    current = state.reduce_frames([checkpoint(tmp_path)])
    current = state.reduce_frame(current, register_second())
    current = state.reduce_frame(current, event(sequence=1))
    retire = {
        "type": "DEVICE_RETIRE",
        "device_id": "device-b",
        "retired_by": "device-a",
        "retired_utc": "2026-12-06T10:12:00Z",
        "confirmed": True,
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
    protocol.create_log(path, PASSWORD, frame)
    first = protocol.read_log(path, PASSWORD)
    protocol.append_frame(path, PASSWORD, register_second(), expected_file_hash=first.file_hash)
    second = protocol.read_log(path, PASSWORD)
    protocol.append_frame(path, PASSWORD, event(sequence=1), expected_file_hash=second.file_hash)

    reduced, log = state.read_state(path, PASSWORD)

    assert reduced.frame_count == 3
    assert reduced.vector == {"device-a": 1}
    assert log.frame_count == 3
    assert log.frames == ()

def test_checkpoint_rejects_vector_for_unregistered_device(tmp_path):
    frame = checkpoint(tmp_path)
    frame["vector"] = {"unknown-device": 1}

    with pytest.raises(state.StateError, match="незарегистрированное устройство"):
        state.reduce_frames([frame])


def test_last_active_device_cannot_retire_itself_or_others(tmp_path):
    current = state.reduce_frames([checkpoint(tmp_path)])
    retire = {
        "type": "DEVICE_RETIRE",
        "device_id": "device-a",
        "retired_by": "device-a",
        "retired_utc": "2026-12-06T10:12:00Z",
        "confirmed": True,
    }

    with pytest.raises(state.StateError, match="Отключение устройства"):
        state.reduce_frame(current, retire)
