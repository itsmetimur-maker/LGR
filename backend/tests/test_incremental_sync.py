from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import db, incremental_log, incremental_sync, sync_journal, sync_payload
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

    initial_size = path.stat().st_size
    add_node(home, "home-change", "Home changed row")
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    size_after_delta = path.stat().st_size
    assert size_after_delta - initial_size < 32 * 1024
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



def test_inbound_verification_failure_rolls_back_rows_and_sync_receipts(tmp_path, monkeypatch):
    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")

    add_node(home, "remote-change", "Remote change")
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    with db.reader(work) as conn:
        before_cursor = conn.execute(
            "SELECT value FROM sync_local_meta WHERE key=?",
            (sync_journal.LAST_EXPORTED_KEY,),
        ).fetchone()[0]
        before_applied = conn.execute("SELECT COUNT(*) FROM sync_applied").fetchone()[0]
        before_local_events = conn.execute("SELECT COUNT(*) FROM sync_events").fetchone()[0]
        assert conn.execute(
            "SELECT 1 FROM nodes WHERE id='remote-change'"
        ).fetchone() is None

    # Force the post-apply convergence check to fail. The real comparator is
    # covered separately; this test targets the surrounding transaction.
    monkeypatch.setattr(sync_payload, "database_equal_connection", lambda *_args: False)
    try:
        incremental_sync.exchange(work, folder, PASSWORD, "work")
    except Exception as exc:
        assert "ожидаемым общим состоянием" in str(exc)
    else:
        raise AssertionError("A failed convergence check must abort inbound sync")

    with db.reader(work) as conn:
        assert conn.execute(
            "SELECT 1 FROM nodes WHERE id='remote-change'"
        ).fetchone() is None
        after_cursor = conn.execute(
            "SELECT value FROM sync_local_meta WHERE key=?",
            (sync_journal.LAST_EXPORTED_KEY,),
        ).fetchone()[0]
        after_applied = conn.execute("SELECT COUNT(*) FROM sync_applied").fetchone()[0]
        after_local_events = conn.execute("SELECT COUNT(*) FROM sync_events").fetchone()[0]
        assert after_cursor == before_cursor
        assert after_applied == before_applied
        assert after_local_events == before_local_events
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"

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
    migrated = incremental_log.read_log(fixed, PASSWORD)
    assert migrated["frames"][0]["meta"]["requiredDeviceCount"] == 2
    assert not incremental_log.all_devices_acknowledged(incremental_log.log_state(migrated))
    assert (folder / (old["id"] + sync.EXT)).is_file()
    assert any(folder.glob("lifegraph-legacy-*.lgrlegacy"))
    with db.reader(cfg) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "LOCAL_BOOK_STAYS"
    incremental_sync.exchange(cfg, folder, PASSWORD, "home")
    try:
        incremental_sync.cleanup_legacy(cfg, folder, PASSWORD, "home")
    except Exception as exc:
        assert "обязательные активные компьютеры" in str(exc)
    else:
        raise AssertionError("Legacy snapshots must remain until the second PC registers")
    assert (folder / (old["id"] + sync.EXT)).is_file()


def test_stale_legacy_device_merges_its_changes_after_incremental_migration(tmp_path, monkeypatch):
    from lifegraph import cloud_sync as sync, single_sync

    home = Config(tmp_path / "home")
    work = Config(tmp_path / "work")
    folder = tmp_path / "cloud"
    folder.mkdir()
    unrelated = folder / "LGR-finance-import.json"
    unrelated.write_text('{"keep": true}', encoding="utf-8")
    for cfg in (home, work):
        db.migrate(cfg)
        add_node(cfg, "base", "Shared baseline")
    add_book(home, "HOME_PRIVATE_BOOK")
    add_book(work, "WORK_PRIVATE_BOOK")

    def add_journal(cfg, date, text):
        with db.session(cfg) as conn:
            conn.execute(
                "INSERT INTO journal(date, text, t) VALUES (?, ?, ?)",
                (date, text, 1),
            )

    # Create a filtered single-snapshot baseline, as used before delta migration.
    base_filtered = tmp_path / "base-filtered.db"
    base_hash, base_schema = sync_payload.shared_snapshot(home.db_path, base_filtered)
    _, _, salt, cipher = sync.scan(folder, PASSWORD)
    root = single_sync.publish(
        folder, base_filtered, base_hash, base_schema, None,
        salt, cipher, "home", expected=None, legacy_head=None,
    )

    # The disconnected work PC retains its own verified filtered baseline.
    sync.mark(work, root)
    work_base = single_sync.base_file(work, root["id"])
    work_base.parent.mkdir(parents=True, exist_ok=True)
    sync_payload.shared_snapshot(work.db_path, work_base)

    # Each computer makes an independent journal entry.
    add_journal(home, "2026-12-02", "Home independent journal entry")
    add_journal(work, "2026-12-03", "Work independent journal entry")

    head_filtered = tmp_path / "head-filtered.db"
    head_hash, head_schema = sync_payload.shared_snapshot(home.db_path, head_filtered)
    fixed = folder / "lifegraph.lgrsync"
    middle = single_sync.publish(
        folder, head_filtered, head_hash, head_schema, root,
        salt, cipher, "home", expected=single_sync.digest(fixed), legacy_head=None,
    )
    # Pin a non-root legacy head, as happens after the old snapshot chain has
    # advanced. The permanent archive retains both this pointer and the work
    # device's older baseline even when predecessor .lgrsync files are absent.
    single_sync.publish(
        folder, head_filtered, head_hash, head_schema, middle,
        salt, cipher, "home", expected=single_sync.digest(fixed),
        legacy_head=middle["id"],
    )

    # Home converts its verified shared snapshot to the incremental file.
    result = incremental_sync.migrate(home, folder, PASSWORD, "home")
    assert "инкрементальный" in result
    assert fixed.read_bytes().startswith(incremental_log.MAGIC)
    retained = next(folder.glob("lifegraph-legacy-*.lgrlegacy"))
    archived, _, _, _ = single_sync.read_current(retained, PASSWORD)
    assert archived["meta"]["legacyHead"] == middle["id"]
    assert [root["id"], root["hash"]] in archived["meta"]["ancestors"]
    assert not [p for p in folder.glob("*.lgrsync") if p.name != fixed.name]

    # Work catches up from its baseline and contributes the independent entry.
    catch_up = incremental_sync.exchange(work, folder, PASSWORD, "work")
    assert "отправлено событий" in catch_up.casefold()
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    for cfg in (home, work):
        with db.reader(cfg) as conn:
            rows = {row[0] for row in conn.execute("SELECT text FROM journal")}
            assert "Home independent journal entry" in rows
            assert "Work independent journal entry" in rows
    with db.reader(home) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "HOME_PRIVATE_BOOK"
    with db.reader(work) as conn:
        assert conn.execute("SELECT title FROM kb_docs").fetchone()[0] == "WORK_PRIVATE_BOOK"


    log = incremental_log.read_log(folder / "lifegraph.lgrsync", PASSWORD)
    assert incremental_log.all_devices_acknowledged(incremental_log.log_state(log))

    # Simulate Dropbox/file-lock interference after the checkpoint has been
    # safely installed and only part of the old history has been removed.
    blocked = next(folder.glob("lifegraph-legacy-*.lgrlegacy"))
    original_unlink = Path.unlink
    failed_once = {"value": False}
    def fail_one_old_file(path, *args, **kwargs):
        if path == blocked and not failed_once["value"]:
            failed_once["value"] = True
            raise PermissionError("simulated cloud client lock")
        return original_unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", fail_one_old_file)

    partial = incremental_sync.cleanup_legacy(home, folder, PASSWORD, "home")
    assert "может быть продолжена" in partial
    assert blocked.is_file()
    resumable = incremental_log.read_log(folder / "lifegraph.lgrsync", PASSWORD)
    assert resumable["frames"][0]["meta"]["cleanupFiles"]

    monkeypatch.setattr(Path, "unlink", original_unlink)
    cleaned = incremental_sync.cleanup_legacy(home, folder, PASSWORD, "home")
    assert "Старая история снимков удалена" in cleaned
    assert len(list(folder.glob("*.lgrsync"))) == 1
    assert unrelated.read_text(encoding="utf-8") == '{"keep": true}'
    assert not list(folder.glob("lifegraph-legacy-*.lgrlegacy"))
    compacted = incremental_log.read_log(folder / "lifegraph.lgrsync", PASSWORD)
    assert len(compacted["frames"]) == 1
    assert compacted["frames"][0]["meta"].get("legacyHead") is None
    assert compacted["frames"][0]["meta"].get("cleanupFiles") == []

def test_dropbox_conflict_copy_stops_sync_and_preserves_both_files(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    conflict = folder / "lifegraph (Конфликтующая копия с компьютера).lgrsync"
    conflict.write_bytes(b"preserve this provider copy")
    before = path.read_bytes()

    try:
        incremental_sync.exchange(home, folder, PASSWORD, "home")
    except Exception as exc:
        assert "конфликтующая копия" in str(exc).casefold()
    else:
        raise AssertionError("A Dropbox conflict copy must stop incremental sync")

    assert path.read_bytes() == before
    assert conflict.read_bytes() == b"preserve this provider copy"


def test_compaction_threshold_ignores_large_checkpoint_without_delta_frames(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)

    # Model a large base checkpoint; there is no appended change history yet.
    log["frames"][0]["raw"] = log["frames"][0]["raw"] + b"x" * (40 * 1024 * 1024)
    log["size"] = (
        len(incremental_log.MAGIC) + 16 + incremental_log.FRAME_LENGTH_SIZE
        + len(log["frames"][0]["raw"])
    )
    assert not incremental_log.needs_compaction(
        log, state, max_bytes=16 * 1024 * 1024, max_events=1000, max_age_days=365
    )

    # Once appended frames exceed the growth threshold, compaction is due.
    log["size"] += 17 * 1024 * 1024
    assert incremental_log.needs_compaction(
        log, state, max_bytes=16 * 1024 * 1024, max_events=1000, max_age_days=365
    )


def test_duplicate_device_registration_is_rejected(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)
    actor = log["frames"][0]["meta"]["actor"]
    incremental_log.append_ack(path, log, actor, state["vector"], register=True)

    updated = incremental_log.read_log(path, PASSWORD)
    try:
        incremental_log.log_state(updated)
    except Exception as exc:
        assert "уже зарегистрировано" in str(exc)
    else:
        raise AssertionError("A device cannot register twice in the same cloud history")


def test_publish_only_does_not_apply_unseen_remote_events_to_open_database(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    add_node(home, "home-published", "Remote update")

    incremental_sync.exchange(home, folder, PASSWORD, "home")
    before = titles(work)

    try:
        incremental_sync.exchange(work, folder, PASSWORD, "work", publish_only=True)
    except Exception as exc:
        assert "Получение отложено" in str(exc)
    else:
        raise AssertionError("A live publish-only exchange must not receive remote events")

    assert titles(work) == before
    assert "Remote update" not in titles(work)
    # The normal closed-server exchange may now receive the event.
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    assert "Remote update" in titles(work)


def test_publish_only_can_append_local_changes_when_remote_is_fully_acknowledged(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    add_node(work, "work-published", "Local update")

    result = incremental_sync.exchange(
        work, folder, PASSWORD, "work", publish_only=True
    )
    assert "отправлено событий" in result.casefold()
    log = incremental_log.read_log(path, PASSWORD)
    remote = tmp_path / "materialized.db"
    incremental_sync._materialize(log, remote)
    with sqlite3.connect(remote) as conn:
        assert conn.execute(
            "SELECT title FROM nodes WHERE id='work-published'"
        ).fetchone()[0] == "Local update"


def test_net_zero_local_edits_are_still_published_without_sequence_gaps(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    actor = incremental_sync._identity(home)[0]
    before = incremental_log.log_state(incremental_log.read_log(path, PASSWORD))
    before_seq = before["vector"].get(actor, 0)

    add_node(home, "temporary", "Temporary row")
    with db.session(home) as conn:
        conn.execute("DELETE FROM nodes WHERE id='temporary'")

    # The shared row state is unchanged, but two journal events must still be
    # published so future event sequence numbers remain contiguous.
    log_before_sync = incremental_log.read_log(path, PASSWORD)
    assert sync_payload.shared_fingerprint(home.db_path)[0] == _shared_hash_from_log(
        log_before_sync, tmp_path
    )
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    updated = incremental_log.log_state(incremental_log.read_log(path, PASSWORD))
    assert updated["vector"][actor] == before_seq + 2
    assert sum(len(batch["events"]) for batch in updated["batches"]) >= 2
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    assert "temporary" not in titles(work)


def _shared_hash_from_log(log, tmp_path):
    path = tmp_path / "logged-state.db"
    incremental_sync._materialize(log, path)
    return sync_payload.shared_fingerprint(path)[0]


def test_checkpoint_serializes_cleanup_manifest_and_roundtrips_it(tmp_path):
    checkpoint = tmp_path / "checkpoint.db"
    db_cfg = Config(tmp_path / "device")
    db.migrate(db_cfg)
    sync_payload.shared_snapshot(db_cfg.db_path, checkpoint)

    path = tmp_path / "lifegraph.lgrsync"
    manifest = [{
        "name": "legacy-id.lgrsync",
        "size": 1234,
        "sha256": "a" * 64,
    }]
    incremental_log.create_log(
        path, checkpoint, PASSWORD, "device",
        actor=incremental_sync._identity(db_cfg)[0],
        cleanup_files=manifest,
    )
    loaded = incremental_log.read_log(path, PASSWORD)
    assert loaded["frames"][0]["meta"]["cleanupFiles"] == manifest


def _compact_current_history(home, folder, password, tmp_path):
    log = incremental_log.read_log(folder / "lifegraph.lgrsync", password)
    state = incremental_log.log_state(log)
    assert incremental_log.all_devices_acknowledged(state)
    source = tmp_path / "compact-source.db"
    shared = tmp_path / "compact-shared.db"
    incremental_sync._materialize(log, source)
    sync_payload.shared_snapshot(source, shared)
    actor = incremental_sync._identity(home)[0]
    incremental_log.compact_log(
        folder / "lifegraph.lgrsync", log, state, shared,
        password, "home", actor,
    )


def test_registered_device_can_publish_local_events_after_checkpoint_compaction(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    _compact_current_history(home, folder, PASSWORD, tmp_path)

    add_node(work, "after-compact", "Local edit after compaction")
    result = incremental_sync.exchange(work, folder, PASSWORD, "work")
    assert "отправлено событий" in result.casefold()
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    with db.reader(home) as conn:
        assert conn.execute(
            "SELECT 1 FROM nodes WHERE id='after-compact'"
        ).fetchone() is not None


def test_registered_device_refuses_stale_backup_after_compaction(tmp_path):
    from lifegraph import cloud_sync as sync

    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    stale_backup = tmp_path / "home-before-remote-update.db"
    sync.snapshot(home.db_path, stale_backup)

    add_node(home, "remote-checkpoint-edit", "Remote checkpoint edit")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    _compact_current_history(home, folder, PASSWORD, tmp_path)

    # Simulate restoring an older full SQLite backup after the cloud has safely
    # compacted the event history. It must not be silently treated as up to date.
    sync.snapshot(stale_backup, home.db_path)
    try:
        incremental_sync.exchange(home, folder, PASSWORD, "home")
    except Exception as exc:
        assert "Откат" in str(exc) or "checkpoint" in str(exc).casefold()
    else:
        raise AssertionError("A stale local database must be rejected after compaction")
    with db.reader(home) as conn:
        assert conn.execute(
            "SELECT 1 FROM nodes WHERE id='remote-checkpoint-edit'"
        ).fetchone() is None


def test_registered_device_reports_stale_backup_after_other_device_changes_and_compacts(tmp_path):
    from lifegraph import cloud_sync as sync

    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    # The backup predates a change authored only by the other registered device.
    stale_backup = tmp_path / "home-before-work-update.db"
    sync.snapshot(home.db_path, stale_backup)

    add_node(work, "work-checkpoint-edit", "Work checkpoint edit")
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    _compact_current_history(home, folder, PASSWORD, tmp_path)

    # The local device has no own event sequence to compare with the checkpoint
    # vector, so the common-state verification must explain the possible rollback.
    sync.snapshot(stale_backup, home.db_path)
    try:
        incremental_sync.exchange(home, folder, PASSWORD, "home")
    except Exception as exc:
        message = str(exc).casefold()
        assert "откат" in message or "резервной копии" in message
    else:
        raise AssertionError("A stale backup missing another device's compacted changes must be rejected")

    with db.reader(home) as conn:
        assert conn.execute(
            "SELECT 1 FROM nodes WHERE id='work-checkpoint-edit'"
        ).fetchone() is None
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"


def test_lost_append_readback_does_not_advance_local_event_cursor(tmp_path, monkeypatch):
    from lifegraph import cloud_sync as sync

    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    add_node(home, "pending-before-loss", "Keep pending until verified")
    actor, _, exported_before = incremental_sync._identity(home)
    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)

    original_read = incremental_log.read_log
    first = {"value": True}

    def read_without_just_appended_frame(file_path, password):
        current = original_read(file_path, password)
        if first["value"]:
            first["value"] = False
            current["frames"] = current["frames"][:-1]
        return current

    monkeypatch.setattr(incremental_log, "read_log", read_without_just_appended_frame)
    try:
        incremental_sync._append_pending(home, path, PASSWORD, actor, log, state)
    except sync.SyncError as exc:
        assert "Отправка не подтверждена" in str(exc)
    else:
        raise AssertionError("The local receipt must not advance when the appended frame is absent on read-back")

    monkeypatch.setattr(incremental_log, "read_log", original_read)
    with db.reader(home) as conn:
        last_exported = int(conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='last_exported_seq'"
        ).fetchone()[0])
        pending = conn.execute(
            "SELECT COUNT(*) FROM sync_events WHERE seq>?", (exported_before,)
        ).fetchone()[0]
    assert pending >= 1
    assert last_exported == exported_before


def test_incremental_exchange_updates_local_linked_version_receipt(tmp_path):
    from lifegraph import cloud_sync as sync

    home, work, folder, path = prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    add_node(home, "receipt-update", "Update displayed linked version")
    incremental_sync.exchange(home, folder, PASSWORD, "home")

    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)
    materialized = tmp_path / "receipt-state.db"
    logical_hash, _ = incremental_sync._materialize(log, materialized)
    receipt = sync.read_json(sync.baseline_path(home))
    assert receipt["incremental"] is True
    assert receipt["single"] is True
    assert receipt["id"] == log["frames"][-1]["meta"]["id"]
    assert receipt["hash"] == logical_hash
    assert receipt["vector"] == state["vector"]


def test_legacy_streaming_append_preserves_file_changed_during_copy(tmp_path, monkeypatch):
    from hashlib import sha256
    from lifegraph import cloud_sync as sync

    home, work, folder, path = prepare_pair(tmp_path)

    # Re-encode the fixture as a pre-segment chained journal. New checkpoints
    # use immutable sidecar segments and intentionally never rewrite this file.
    current = incremental_log.read_log(path, PASSWORD)
    legacy_meta = dict(current["frames"][0]["meta"])
    legacy_meta.pop("storage", None)
    legacy_root = (
        incremental_log.MAGIC
        + current["salt"]
        + incremental_log._pack_frame(
            current["cipher"],
            current["salt"],
            legacy_meta,
            zlib.compress(current["frames"][0]["payload"], level=6),
        )
    )
    path.write_bytes(legacy_root)
    log = incremental_log.read_log(path, PASSWORD)

    original = path.read_bytes()
    competing = original + b"provider-side-change"
    original_digest = incremental_log.digest
    first = {"value": True}

    def change_after_initial_digest(candidate):
        if candidate == path and first["value"]:
            first["value"] = False
            path.write_bytes(competing)
            return sha256(original).hexdigest()
        return original_digest(candidate)

    monkeypatch.setattr(incremental_log, "digest", change_after_initial_digest)
    try:
        incremental_log.append_frame(
            path, log, "ack", b'{"device":"other","vector":{},"register":false}',
            {"actor": "other", "register": False},
        )
    except sync.SyncError as exc:
        assert "изменился во время добавления" in str(exc)
    else:
        raise AssertionError("A concurrent legacy journal change must prevent replacement")

    assert path.read_bytes() == competing
    assert not list(folder.glob(".lifegraph.lgrsync.*.tmp"))


def test_remote_state_cache_seeds_registration_ack_cursor_before_replay(tmp_path):
    home, work, folder, path = prepare_pair(tmp_path)
    home_actor, home_cursor, _ = incremental_sync._identity(home)
    work_actor, _, _ = incremental_sync._identity(work)

    # The current device has already published changes after the checkpoint.
    add_node(home, "home-before-join", "Home change before second device joins")
    with db.reader(home) as conn:
        home_batch = sync_journal.pending_batch(conn)
    log = incremental_log.read_log(path, PASSWORD)
    incremental_log.append_events(path, log, home_batch)

    # Match the real first-exchange order: materialize the remote state before
    # the new device's registration ACK is appended.
    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)
    cache_work = tmp_path / "cache-work"
    cache_work.mkdir()
    cache_path = incremental_sync._update_remote_state_cache(
        home, folder, log, state, cache_work
    )

    # Model a device that joins with an existing event history through 101.
    # Its first event after registration is therefore 102; the earlier rows
    # are already represented by the reconciled shared state and are not
    # appended to this incremental log.
    add_node(work, "registered-device-change", "Post-registration change")
    with db.reader(work) as conn:
        pending = sync_journal.pending_batch(conn)

    event = dict(pending["events"][-1])
    event["seq"] = 102
    event.pop("hash", None)
    event["hash"] = sync_journal._event_hash(event)
    batch = {
        "actor": work_actor,
        "from": 102,
        "to": 102,
        "events": [event],
    }

    registration_vector = dict(state["vector"])
    registration_vector[work_actor] = 101
    incremental_log.append_ack(
        path,
        log,
        work_actor,
        registration_vector,
        register=True,
    )
    log = incremental_log.read_log(path, PASSWORD)
    incremental_log.append_events(path, log, batch)

    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)
    assert state["vector"][work_actor] == 102

    # Reuse the pre-registration cache and apply the new device's event.
    updated_cache = incremental_sync._update_remote_state_cache(
        home, folder, log, state, cache_work
    )
    assert updated_cache == cache_path

    with sqlite3.connect(updated_cache) as conn:
        assert conn.execute(
            "SELECT title FROM nodes WHERE id='home-before-join'"
        ).fetchone() == ("Home change before second device joins",)
        assert conn.execute(
            "SELECT title FROM nodes WHERE id='registered-device-change'"
        ).fetchone() == ("Post-registration change",)
        assert conn.execute(
            "SELECT 1 FROM sync_applied WHERE actor=? AND seq=102",
            (work_actor,),
        ).fetchone() is not None

    _, meta_path = incremental_sync._remote_cache_paths(home, folder)
    cache_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert cache_meta["vector"][home_actor] == home_cursor + len(home_batch["events"])
    assert cache_meta["vector"][work_actor] == 102
