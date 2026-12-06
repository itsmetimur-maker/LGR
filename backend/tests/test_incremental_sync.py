from __future__ import annotations

import sqlite3
import sys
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
