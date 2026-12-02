"""Manual snapshot transfer regression tests."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph import cloud_sync as sync, db, manual_snapshot as manual
from lifegraph.config import Config

PASSWORD = "manual-password-123"


def make(cfg, text):
    db.migrate(cfg)
    with db.session(cfg) as c:
        c.execute("CREATE TABLE IF NOT EXISTS sample (text TEXT)")
        c.execute("DELETE FROM sample")
        c.execute("INSERT INTO sample VALUES (?)", (text,))


def read(cfg):
    with db.reader(cfg) as c:
        return c.execute("SELECT text FROM sample").fetchone()[0]


def test_round_trip_and_recovery(tmp_path):
    a,b=Config(tmp_path/"a"),Config(tmp_path/"b")
    make(a,"work")
    make(b,"home")
    blob=manual.export_snapshot(a,PASSWORD)
    with pytest.raises(sync.SyncError):
        manual.stage(b,blob,"wrong-password-123")
    assert read(b)=="home"
    manual.stage(b,blob,PASSWORD)
    assert read(b)=="home"
    with sync.local_lock(b):
        manual.apply_pending(b)
    assert read(b)=="work"
    copies=list((b.data_dir/"sync-recovery").glob("*.db"))
    assert len(copies)==1
    import sqlite3
    with sqlite3.connect(copies[0]) as c:
        assert c.execute("SELECT text FROM sample").fetchone()[0]=="home"
    assert not manual.pending(b).exists()


def test_single_child_and_change_guard(tmp_path):
    a,b=Config(tmp_path/"a"),Config(tmp_path/"b")
    make(a,"first")
    make(b,"home")
    folder=tmp_path/"cloud";folder.mkdir()
    sync.synchronize(a,folder,PASSWORD,"work",initialize=True)
    make(a,"second")
    sync.synchronize(a,folder,PASSWORD,"work")
    versions,heads,*_=sync.scan(folder,PASSWORD)
    blob=versions[heads[0]]["path"].read_bytes()
    manual.stage(b,blob,PASSWORD)
    make(b,"new local")
    with pytest.raises(sync.SyncError,match="изменилась"):
        manual.apply_pending(b)
    assert read(b)=="new local"
    manual.cancel(b)
    manual.stage(b,blob,PASSWORD)
    manual.apply_pending(b)
    assert read(b)=="second"


def test_linked_requires_detach(tmp_path):
    a=Config(tmp_path/"a");make(a,"local")
    folder=tmp_path/"cloud";folder.mkdir()
    sync.configure(a,folder)
    sync.synchronize(a,folder,PASSWORD,"home",initialize=True)
    blob=manual.export_snapshot(a,PASSWORD)
    with pytest.raises(sync.SyncError,match="отключение"):
        manual.stage(a,blob,PASSWORD)
    manual.stage(a,blob,PASSWORD,True)
    manual.apply_pending(a)
    assert not sync.baseline_path(a).exists()
    assert not sync.folder_config(a).exists()
    assert list(folder.glob("*.lgrsync"))
