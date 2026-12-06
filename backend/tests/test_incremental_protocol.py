from __future__ import annotations

import struct

import pytest

from lifegraph import incremental_protocol as protocol


PASSWORD = "test-password-for-incremental-protocol"


def checkpoint():
    return {"type": "CHECKPOINT", "schema": 15, "vector": {}, "rows": {}}


def event_batch(sequence=1):
    return {
        "type": "EVENT_BATCH",
        "device_id": "device-a",
        "sequence": sequence,
        "transaction_id": "tx-" + str(sequence),
        "changes": [],
    }


def test_create_and_read_encrypted_checkpoint(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    state = protocol.create_log(path, PASSWORD, checkpoint())

    loaded = protocol.read_log(path, PASSWORD, include_frames=True)

    assert loaded.file_id == state.file_id
    assert loaded.frame_count == 1
    assert loaded.frames == (checkpoint(),)
    assert loaded.file_hash == state.file_hash
    assert PASSWORD.encode() not in path.read_bytes()


def test_existing_file_is_never_overwritten(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    protocol.create_log(path, PASSWORD, checkpoint())
    before = path.read_bytes()

    with pytest.raises(protocol.ProtocolError, match="уже существует"):
        protocol.create_log(path, PASSWORD, checkpoint())

    assert path.read_bytes() == before


def test_wrong_password_does_not_return_any_frames(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    protocol.create_log(path, PASSWORD, checkpoint())

    with pytest.raises(protocol.ProtocolError, match="Неверный пароль"):
        protocol.read_log(path, "different-password-123")


def test_append_builds_authenticated_hash_chain(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    first = protocol.create_log(path, PASSWORD, checkpoint())

    second = protocol.append_frame(
        path, PASSWORD, event_batch(), expected_file_hash=first.file_hash
    )
    third = protocol.append_frame(
        path, PASSWORD, {"type": "ACK", "device_id": "device-a", "vector": {"device-a": 1}},
        expected_file_hash=second.file_hash,
    )
    verified = protocol.read_log(path, PASSWORD, include_frames=True)

    assert third.frame_count == 3
    assert verified.frames[0]["type"] == "CHECKPOINT"
    assert verified.frames[1] == event_batch()
    assert verified.frames[2]["type"] == "ACK"
    assert third.last_hash != first.last_hash


def test_stale_file_hash_prevents_append(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    initial = protocol.create_log(path, PASSWORD, checkpoint())
    protocol.append_frame(path, PASSWORD, event_batch(), expected_file_hash=initial.file_hash)
    before = path.read_bytes()

    with pytest.raises(protocol.ConcurrentModification):
        protocol.append_frame(
            path, PASSWORD, {"type": "ACK", "device_id": "device-a", "vector": {}},
            expected_file_hash=initial.file_hash,
        )

    assert path.read_bytes() == before


def test_partial_final_frame_is_reported_without_rewriting_file(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    protocol.create_log(path, PASSWORD, checkpoint())
    with path.open("ab") as stream:
        stream.write(struct.pack(">I", 128) + b"partial")
    before = path.read_bytes()

    with pytest.raises(protocol.IncompleteTail) as caught:
        protocol.read_log(path, PASSWORD)

    assert caught.value.last_good_offset < len(before)
    assert path.read_bytes() == before


def test_truncated_frame_length_is_reported_as_incomplete_tail(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    protocol.create_log(path, PASSWORD, checkpoint())
    with path.open("ab") as stream:
        stream.write(b"\x00\x00")
    with pytest.raises(protocol.IncompleteTail, match="длина последнего кадра"):
        protocol.read_log(path, PASSWORD)


def test_checkpoint_cannot_be_appended_as_an_event(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    state = protocol.create_log(path, PASSWORD, checkpoint())
    before = path.read_bytes()

    with pytest.raises(protocol.ProtocolError, match="требуется кадр операции"):
        protocol.append_frame(path, PASSWORD, checkpoint(), expected_file_hash=state.file_hash)

    assert path.read_bytes() == before


def test_first_frame_must_be_checkpoint(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"

    with pytest.raises(protocol.ProtocolError, match="Первым кадром"):
        protocol.create_log(path, PASSWORD, event_batch())

    assert not path.exists()


def test_modified_ciphertext_is_rejected(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    protocol.create_log(path, PASSWORD, checkpoint())
    raw = bytearray(path.read_bytes())
    raw[-1] ^= 0x01
    path.write_bytes(raw)

    with pytest.raises(protocol.ProtocolError, match="целостность кадра"):
        protocol.read_log(path, PASSWORD)

def test_verified_frames_can_be_streamed_without_collecting_them(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    first = protocol.create_log(path, PASSWORD, checkpoint())
    protocol.append_frame(path, PASSWORD, event_batch(), expected_file_hash=first.file_hash)
    observed = []

    state = protocol.read_log(path, PASSWORD, on_frame=observed.append)

    assert state.frames == ()
    assert state.frame_count == 2
    assert state.last_frame_type == "EVENT_BATCH"
    assert state.last_frame_hash == protocol.hash_payload(event_batch())
    assert observed == [checkpoint(), event_batch()]


def test_read_log_exposes_exact_hash_before_each_frame(tmp_path):
    path = tmp_path / "lifegraph.lgrsync"
    first = protocol.create_log(path, PASSWORD, checkpoint())
    second = protocol.append_frame(
        path, PASSWORD, event_batch(), expected_file_hash=first.file_hash
    )
    third = protocol.append_frame(
        path,
        PASSWORD,
        {
            "type": "ACK",
            "device_id": "device-a",
            "vector": {"device-a": 1},
            "shared_fingerprint": "a" * 64,
            "observed_file_hash": second.file_hash,
        },
        expected_file_hash=second.file_hash,
    )

    loaded = protocol.read_log(path, PASSWORD, include_frames=True)

    assert len(loaded.frame_prefix_file_hashes) == 3
    assert loaded.frame_prefix_file_hashes[1] == first.file_hash
    assert loaded.frame_prefix_file_hashes[2] == second.file_hash
    assert loaded.file_hash == third.file_hash
