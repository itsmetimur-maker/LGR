"""Regression tests for the first stage of cloud snapshot exchange."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import cloud_sync as sync, db
from lifegraph.config import Config

PASSWORD = "test-password-for-cloud-sync"


@pytest.fixture
def pair(tmp_path):
    a, b = Config(tmp_path / "home"), Config(tmp_path / "work")
    folder = tmp_path / "cloud"
    folder.mkdir()
    db.migrate(a)
    for cfg in (a, b):
        sync.configure(cfg, folder)
    return a, b, folder


def put(cfg, value):
    with db.session(cfg) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS cloud_sync_test (id INTEGER PRIMARY KEY, text TEXT, bytes BLOB)")
        conn.execute("INSERT OR REPLACE INTO cloud_sync_test VALUES (1, ?, ?)", (value, b"\x00\xff"))
    return sync.fingerprint(cfg.db_path)[0]


def get(cfg):
    with db.reader(cfg) as conn:
        return tuple(conn.execute("SELECT text, bytes FROM cloud_sync_test WHERE id=1").fetchone())


def exchange(cfg, folder, **kwargs):
    with sync.local_lock(cfg):
        return sync.synchronize(cfg, folder, PASSWORD, cfg.data_dir.name, **kwargs)


def test_sequential_exchange_and_device_settings(pair):
    a, b, folder = pair
    put(a, "home first")
    (a.data_dir / "device.json").write_text('{"ai":{"mode":"on"}}')
    (b.data_dir / "device.json").write_text('{"ai":{"mode":"off"}}')
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    assert get(b) == ("home first", b"\x00\xff")
    assert '"off"' in (b.data_dir / "device.json").read_text()
    put(b, "work next")
    exchange(b, folder)
    exchange(a, folder)
    assert get(a) == get(b) == ("work next", b"\x00\xff")
    assert len(list(folder.glob("*.lgrsync"))) == 2
    exchange(a, folder)
    assert len(list(folder.glob("*.lgrsync"))) == 2
    assert list((a.data_dir / "sync-recovery").glob("*.db"))
    assert not list(folder.glob("*.db*"))
    for file in folder.glob("*.lgrsync"):
        data = file.read_bytes()
        assert b"SQLite format 3" not in data and b"work next" not in data


def test_independent_databases_require_explicit_adoption(pair):
    a, b, folder = pair
    put(a, "primary")
    db.migrate(b)
    put(b, "independent")
    exchange(a, folder, initialize=True)
    with pytest.raises(sync.SyncError, match="самостоятельная база"):
        exchange(b, folder)
    assert get(b)[0] == "independent"
    exchange(b, folder, adopt=True)
    assert get(b)[0] == "primary"
    copies = list((b.data_dir / "sync-recovery").glob("*.db"))
    assert len(copies) == 1
    with sqlite3.connect(copies[0]) as conn:
        assert conn.execute("SELECT text FROM cloud_sync_test").fetchone()[0] == "independent"
    conn.close()
    with pytest.raises(sync.SyncError, match="уже связан"):
        exchange(b, folder, adopt=True)


def test_concurrent_edits_preserve_branches(pair):
    a, b, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    put(a, "home change")
    put(b, "work change")
    exchange(a, folder)
    with pytest.raises(sync.SyncError, match="Оба компьютера"):
        exchange(b, folder)
    assert get(a)[0] == "home change"
    assert get(b)[0] == "work change"
    versions, heads, *_ = sync.scan(folder, PASSWORD)
    assert len(versions) == 3 and len(heads) == 2
    with pytest.raises(sync.SyncError, match="несколько ветвей"):
        exchange(a, folder)
    assert get(a)[0] == "home change"


def test_wrong_password_and_corruption_do_not_replace_local(pair):
    a, b, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    put(a, "next")
    exchange(a, folder)
    with pytest.raises(sync.SyncError, match="Неверный пароль"):
        sync.synchronize(b, folder, "different-password", "work")
    assert get(b)[0] == "base"
    versions, heads, *_ = sync.scan(folder, PASSWORD)
    path = versions[heads[0]]["path"]
    path.write_bytes(path.read_bytes()[:-32])
    with pytest.raises(sync.SyncError, match="повреждён"):
        exchange(b, folder)
    assert get(b)[0] == "base"


def test_missing_ancestor_blocks_transfer(pair):
    a, b, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    put(a, "next")
    exchange(a, folder)
    versions, _, *_ = sync.scan(folder, PASSWORD)
    root = next(v for v in versions.values() if v["meta"]["parent"] is None)
    root["path"].unlink()
    with pytest.raises(sync.SyncError, match="не полностью"):
        exchange(b, folder)
    assert get(b)[0] == "base"


def test_local_lock_prevents_exchange_while_running(pair):
    a, _, _ = pair
    with sync.local_lock(a):
        with pytest.raises(sync.SyncError, match="База используется"):
            with sync.local_lock(a):
                pass


def test_no_sync_inside_database_directory(pair):
    a, _, _ = pair
    with pytest.raises(sync.SyncError, match="отдельную"):
        sync.configure(a, a.data_dir)
