from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import db, incremental_log, incremental_sync, sync_payload
from lifegraph.config import Config


PASSWORD = "test-password-for-incremental-sync"


def add_node(cfg: Config, ident: str, title: str) -> None:
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id, type, title) VALUES (?, 'goal', ?)",
            (ident, title),
        )


def add_book(cfg: Config, title: str) -> None:
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO kb_docs(t, title, file, chars, chunks) VALUES (1, ?, ?, 16, 1)",
            (title, title + ".pdf"),
        )


def titles(cfg: Config) -> set[str]:
    with db.reader(cfg) as conn:
        return {row[0] for row in conn.execute("SELECT title FROM nodes")}


def prepare_pair(tmp_path):
    home = Config(tmp_path / "home")
    work = Config(tmp_path / "work")
    folder = tmp_path / "cloud"
    folder.mkdir()
    for cfg in (home, work):
        db.migrate(cfg)
        add_node(cfg, "base", "Shared baseline")
    add_book(home, "HOME_PRIVATE_BOOK")
    add_book(work, "WORK_PRIVATE_BOOK")

    actor, cursor, _ = incremental_sync._identity(home)
    checkpoint = tmp_path / "checkpoint.db"
    sync_payload.shared_snapshot(home.db_path, checkpoint)
    path = folder / "lifegraph.lgrsync"
    incremental_log.create_log(
        path, checkpoint, PASSWORD, "home", actor=actor,
        vector={actor: cursor}, devices=[actor],
        ack_vectors={actor: {actor: cursor}},
    )
    incremental_sync._set_export_cursor(home, cursor)
    return home, work, folder, path


def test_incremental_roundtrip_sends_only_row_changes_and_keeps_each_book_local(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)

    # Work computer joins at the checkpoint while retaining its private library.
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    with db.reader(work) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "WORK_PRIVATE_BOOK"

    add_node(home, "home-change", "Home changed row")
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    size_after_delta = path.stat().st_size
    result = incremental_sync.exchange(work, folder, PASSWORD, "work")
    assert "получено" in result
    assert "Home changed row" in titles(work)
    with db.reader(work) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "WORK_PRIVATE_BOOK"

    add_node(work, "work-change", "Work changed row")
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    assert {"Home changed row", "Work changed row", "Shared baseline"} <= titles(home)
    assert {"Home changed row", "Work changed row", "Shared baseline"} <= titles(work)
    with db.reader(home) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "HOME_PRIVATE_BOOK"
    with db.reader(work) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "WORK_PRIVATE_BOOK"
    assert path.exists()
    assert size_after_delta < 2 * 1024 * 1024


def test_same_row_concurrent_edits_stop_without_overwriting_either_device(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")

    with db.session(home) as conn:
        conn.execute("UPDATE nodes SET title='Home version' WHERE id='base'")
    with db.session(work) as conn:
        conn.execute("UPDATE nodes SET title='Work version' WHERE id='base'")

    incremental_sync.exchange(home, folder, PASSWORD, "home")
    try:
        incremental_sync.exchange(work, folder, PASSWORD, "work")
    except Exception as exc:
        assert "конфликт" in str(exc).casefold() or "conflict" in str(exc).casefold()
    else:
        raise AssertionError("A divergent edit should have been rejected")

    with db.reader(home) as conn:
        assert conn.execute("SELECT title FROM nodes WHERE id='base'").fetchone()[0] == "Home version"
    with db.reader(work) as conn:
        assert conn.execute("SELECT title FROM nodes WHERE id='base'").fetchone()[0] == "Work version"


def test_compaction_waits_for_every_registered_device_acknowledgement(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)
    assert set(state["devices"]) == {incremental_sync._identity(home)[0], incremental_sync._identity(work)[0]}
    assert not incremental_log.all_devices_acknowledged(state)
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)
    assert incremental_log.all_devices_acknowledged(state)


def test_compaction_keeps_device_registry_and_acknowledged_vector(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    before = incremental_log.read_log(path, PASSWORD)
    before_state = incremental_log.log_state(before)
    assert not incremental_log.all_devices_acknowledged(before_state)

    incremental_sync.exchange(home, folder, PASSWORD, "home")
    before = incremental_log.read_log(path, PASSWORD)
    before_state = incremental_log.log_state(before)
    assert incremental_log.all_devices_acknowledged(before_state)

    add_node(home, "compact-me", "Checkpoint candidate")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    pending = incremental_log.read_log(path, PASSWORD)
    pending_state = incremental_log.log_state(pending)
    assert not incremental_log.all_devices_acknowledged(pending_state)

    incremental_sync.exchange(work, folder, PASSWORD, "work")
    ready = incremental_log.read_log(path, PASSWORD)
    ready_state = incremental_log.log_state(ready)
    assert incremental_log.all_devices_acknowledged(ready_state)

    with tempfile.TemporaryDirectory() as temp_dir:
        state_db = Path(temp_dir) / "state.db"
        filtered_db = Path(temp_dir) / "filtered.db"
        incremental_sync._materialize(ready, state_db)
        sync_payload.shared_snapshot(state_db, filtered_db)
        old_vector = dict(ready_state["vector"])
        old_devices = set(ready_state["devices"])
        incremental_log.compact_log(
            path, ready, ready_state, filtered_db, PASSWORD, "home",
            incremental_sync._identity(home)[0],
        )

    compacted = incremental_log.read_log(path, PASSWORD)
    compacted_state = incremental_log.log_state(compacted)
    assert len(compacted["frames"]) == 1
    assert compacted_state["vector"] == old_vector
    assert set(compacted_state["devices"]) == old_devices
    assert incremental_log.all_devices_acknowledged(compacted_state)


def test_truncated_incremental_file_is_rejected(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    path.write_bytes(path.read_bytes()[:-3])
    try:
        incremental_log.read_log(path, PASSWORD)
    except Exception as exc:
        assert "загружен не полностью" in str(exc)
    else:
        raise AssertionError("A truncated frame must be rejected")


def test_migration_from_legacy_root_preserves_original_snapshot_and_creates_log(tmp_path):
    from lifegraph import cloud_sync as sync

    cfg = Config(tmp_path / "device")
    folder = tmp_path / "cloud"
    folder.mkdir()
    db.migrate(cfg)
    add_node(cfg, "legacy-node", "Legacy shared row")
    add_book(cfg, "LOCAL_BOOK_STAYS")

    raw = tmp_path / "legacy.db"
    sync.snapshot(cfg.db_path, raw)
    logical, schema = sync.fingerprint(raw)
    _, _, salt, cipher = sync.scan(folder, PASSWORD)
    old = sync.publish(folder, raw, logical, schema, None, cipher, salt, "legacy-device")
    fixed = folder / "lifegraph.lgrsync"
    (folder / (old["id"] + sync.EXT)).replace(fixed)

    result = incremental_sync.migrate(cfg, folder, PASSWORD, "home")
    assert "инкрементальный" in result
    assert fixed.read_bytes().startswith(incremental_log.MAGIC)
    assert (folder / (old["id"] + sync.EXT)).is_file()
    assert any(folder.glob("lifegraph-legacy-*.lgrlegacy"))
    with db.reader(cfg) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "LOCAL_BOOK_STAYS"
    incremental_sync.exchange(cfg, folder, PASSWORD, "home")


def test_stale_legacy_device_merges_its_changes_after_incremental_migration(tmp_path):
    from lifegraph import cloud_sync as sync, single_sync

    home = Config(tmp_path / "home")
    work = Config(tmp_path / "work")
    folder = tmp_path / "cloud"
    folder.mkdir()
    for cfg in (home, work):
        db.migrate(cfg)
        add_node(cfg, "base", "Shared baseline")
    add_book(home, "HOME_PRIVATE_BOOK")
    add_book(work, "WORK_PRIVATE_BOOK")

    # Publish the original immutable shared root.
    root_raw = tmp_path / "root.db"
    sync.snapshot(home.db_path, root_raw)
    root_hash, root_schema = sync.fingerprint(root_raw)
    _, _, salt, cipher = sync.scan(folder, PASSWORD)
    root = sync.publish(folder, root_raw, root_hash, root_schema, None, cipher, salt, "legacy-home")

    # The work PC records the old common version before going offline.
    sync.mark(work, root)
    single_sync.remember(work, root, work.db_path)

    # Home changes data and prepares the previous single-snapshot format.
    add_node(home, "home-only", "Home independent change")
    head_raw = tmp_path / "head.db"
    sync.snapshot(home.db_path, head_raw)
    head_hash, head_schema = sync.fingerprint(head_raw)
    head = sync.publish(folder, head_raw, head_hash, head_schema, root["id"], cipher, salt, "legacy-home")
    head_filtered = tmp_path / "head-filtered.db"
    filtered_hash, filtered_schema = sync_payload.shared_snapshot(home.db_path, head_filtered)
    single_sync.publish(
        folder, head_filtered, filtered_hash, filtered_schema, head,
        salt, cipher, "home", expected=None, legacy_head=head["id"],
    )

    # The old work device changes another row while disconnected.
    add_node(work, "work-only", "Work independent change")

    # Home converts the current shared snapshot to the incremental log.
    result = incremental_sync.migrate(home, folder, PASSWORD, "home")
    assert "инкрементальный" in result
    assert (folder / "lifegraph.lgrsync").read_bytes().startswith(incremental_log.MAGIC)
    assert (folder / (root["id"] + sync.EXT)).is_file()
    assert (folder / (head["id"] + sync.EXT)).is_file()

    # Work catches up from its verified legacy baseline and contributes its own
    # row delta; both personal AI libraries must survive unchanged.
    catch_up = incremental_sync.exchange(work, folder, PASSWORD, "work")
    assert "отправлено событий" in catch_up
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    expected = {"base", "home-only", "work-only"}
    assert expected <= {ident for ident in ("base", "home-only", "work-only")
                        if ident in titles(home) and ident in titles(work)}
    with db.reader(home) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "HOME_PRIVATE_BOOK"
    with db.reader(work) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "WORK_PRIVATE_BOOK"
