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


def create_legacy_mutable_snapshot(cfg, folder, *, legacy_head=None, ancestors=None):
    """Build a pre-upgrade fixed-name snapshot to exercise migration safeguards."""
    import datetime as dt
    import hashlib
    import uuid
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "snapshot.db"
        sync.snapshot(cfg.db_path, snapshot)
        logical, schema = sync.fingerprint(snapshot)
        _, _, salt, cipher = sync.scan(folder, PASSWORD)
        payload = snapshot.read_bytes()
        meta = {
            "id": uuid.uuid4().hex,
            "parent": None,
            "single": 1,
            "hash": logical,
            "schema": schema,
            "payload": hashlib.sha256(payload).hexdigest(),
            "created": dt.datetime.now(dt.timezone.utc).isoformat(),
            "device": cfg.data_dir.name,
            "ancestors": ancestors or [],
            "legacyHead": legacy_head,
        }
        path = folder / "lifegraph.lgrsync"
        sync.atomic_bytes(path, sync._encode(cipher, salt, meta, payload))
    sync.mark(cfg, meta)
    return path


def create_legacy_append_only_snapshot(cfg, folder):
    """Build the append-only snapshot format used before immutableVersion=2."""
    import datetime as dt
    import hashlib
    import uuid
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "snapshot.db"
        sync.snapshot(cfg.db_path, snapshot)
        logical, schema = sync.fingerprint(snapshot)
        _, _, salt, cipher = sync.scan(folder, PASSWORD)
        payload = snapshot.read_bytes()
        meta = {
            "id": uuid.uuid4().hex,
            "parent": None,
            "hash": logical,
            "schema": schema,
            "payload": hashlib.sha256(payload).hexdigest(),
            "created": dt.datetime.now(dt.timezone.utc).isoformat(),
            "device": cfg.data_dir.name,
        }
        path = folder / (meta["id"] + sync.EXT)
        sync.atomic_bytes(path, sync._encode(cipher, salt, meta, payload))
    sync.mark(cfg, meta)
    return meta, path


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
    assert len(list(folder.glob("*.lgrsync"))) == 1
    exchange(a, folder)
    assert len(list(folder.glob("*.lgrsync"))) == 1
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
    a,b,folder=pair
    put(a,"base")
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    put(a,"home change")
    put(b,"work change")
    exchange(a,folder)
    before={p.name:p.read_bytes() for p in folder.glob("*.lgrsync")}
    with pytest.raises(sync.SyncError,match="вне записей"):
        exchange(b,folder)
    assert get(a)[0]=="home change" and get(b)[0]=="work change"
    assert {p.name:p.read_bytes() for p in folder.glob("*.lgrsync")}==before
    assert len(before)==1


def _settings_merge_triplet(tmp_path):
    import json

    seed = Config(tmp_path / "settings-seed")
    db.migrate(seed)
    initial = {
        "theme": "light",
        "uiFont": "system",
        "graphLayouts": {"sphere": {"map": {"x": 1, "y": 2}}},
        "overviewItems": {},
    }
    with db.session(seed) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('app', ?)",
            (json.dumps(initial, ensure_ascii=False),),
        )
    paths = [tmp_path / name for name in ("settings-base.db", "settings-local.db", "settings-cloud.db")]
    for path in paths:
        sync.snapshot(seed.db_path, path)
    return paths, initial


def test_three_way_merge_keeps_local_graph_and_cloud_app_settings(tmp_path):
    import json
    from lifegraph import single_sync

    (base, local, incoming), _ = _settings_merge_triplet(tmp_path)
    with sqlite3.connect(local) as conn:
        conn.execute(
            "INSERT INTO nodes (id, type, title) VALUES ('local-a', 'sphere', 'Локальная сфера')"
        )
        conn.execute(
            "INSERT INTO nodes (id, type, title) VALUES ('local-b', 'goal', 'Локальная цель')"
        )
        conn.execute(
            "INSERT INTO edges (id, source, target, type) VALUES ('local-edge', 'local-a', 'local-b', 'part')"
        )
    with sqlite3.connect(incoming) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()
        app = json.loads(row[0])
        app.update({
            "graphActiveSphere": "cloud-sphere",
            "overviewItems": {"inbox_horizon": {"horizon": "now"}},
        })
        app["graphLayouts"]["cloud-sphere"] = {"map": {"x": 56, "y": 56.5}}
        conn.execute(
            "UPDATE settings SET value=? WHERE key='app'",
            (json.dumps(app, ensure_ascii=False),),
        )

    output = tmp_path / "settings-merged.db"
    single_sync.merge(base, local, incoming, output)

    with sqlite3.connect(output) as conn:
        assert {row[0] for row in conn.execute("SELECT id FROM nodes")} == {"local-a", "local-b"}
        assert conn.execute("SELECT id FROM edges").fetchone()[0] == "local-edge"
        merged = json.loads(conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0])
    assert merged["graphActiveSphere"] == "cloud-sphere"
    assert merged["graphLayouts"]["cloud-sphere"]["map"] == {"x": 56, "y": 56.5}
    assert merged["overviewItems"]["inbox_horizon"]["horizon"] == "now"


def test_three_way_merge_combines_independent_nested_app_properties(tmp_path):
    import json
    from lifegraph import single_sync

    (base, local, incoming), _ = _settings_merge_triplet(tmp_path)
    with sqlite3.connect(local) as conn:
        app = json.loads(conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0])
        app["uiFont"] = "serif"
        app["graphLayouts"]["sphere"]["map"]["x"] = 10
        conn.execute("UPDATE settings SET value=? WHERE key='app'", (json.dumps(app),))
    with sqlite3.connect(incoming) as conn:
        app = json.loads(conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0])
        app["graphActiveSphere"] = "cloud-sphere"
        app["graphLayouts"]["sphere"]["map"]["y"] = 20
        conn.execute("UPDATE settings SET value=? WHERE key='app'", (json.dumps(app),))

    output = tmp_path / "settings-merged.db"
    single_sync.merge(base, local, incoming, output)
    with sqlite3.connect(output) as conn:
        merged = json.loads(conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0])
    assert merged["uiFont"] == "serif"
    assert merged["graphActiveSphere"] == "cloud-sphere"
    assert merged["graphLayouts"]["sphere"]["map"] == {"x": 10, "y": 20}


def test_three_way_merge_rejects_conflicting_app_property(tmp_path):
    import json
    from lifegraph import single_sync

    (base, local, incoming), _ = _settings_merge_triplet(tmp_path)
    for path, theme in ((local, "dark"), (incoming, "system")):
        with sqlite3.connect(path) as conn:
            app = json.loads(conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()[0])
            app["theme"] = theme
            conn.execute("UPDATE settings SET value=? WHERE key='app'", (json.dumps(app),))

    output = tmp_path / "settings-merged.db"
    with pytest.raises(sync.SyncError, match="Конфликт настройки"):
        single_sync.merge(base, local, incoming, output)
    assert not output.exists()


def test_same_day_records_merge_both_directions(pair):
    from lifegraph import repo
    a,b,folder=pair
    with db.session(a) as conn:
        repo.apply_sync(conn,{"nodes":{"upsert":[{"id":"work","type":"sphere","title":"Работа"}]}})
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    def note(cfg,ident,text):
        with db.session(cfg) as conn:
            repo.apply_sync(conn,{"inbox":{"upsert":[{"id":ident,"text":text,"date":"2026-12-03","type":"thought","t":1700000000000,"updated":1700000000000,"nodeIds":["work"]}]}})
    note(a,"a","Дома")
    note(b,"b","На работе")
    exchange(a,folder)
    exchange(b,folder)
    exchange(a,folder)
    for cfg in (a,b):
        with db.reader(cfg) as conn:
            assert {r["text"] for r in repo.list_inbox(conn)}=={"Дома","На работе"}
    note(a,"c","Дома снова")
    note(b,"d","На работе снова")
    exchange(b,folder)
    exchange(a,folder)
    exchange(b,folder)
    for cfg in (a,b):
        with db.reader(cfg) as conn:
            assert {r["id"] for r in repo.list_inbox(conn)}=={"a","b","c","d"}
            assert all(r["nodeIds"]==["work"] for r in repo.list_inbox(conn))
    versions,heads,_,_=sync.scan(folder,PASSWORD)
    assert len(versions)==1 and len(heads)==1
    assert [p.name for p in folder.glob("*.lgrsync")]==["lifegraph.lgrsync"]


def test_conflicting_record_edit_is_not_overwritten(pair):
    from lifegraph import repo
    a,b,folder=pair
    item={"id":"same","text":"Исходная","t":1000,"updated":1000}
    with db.session(a) as conn:
        repo.apply_sync(conn,{"inbox":{"upsert":[item]}})
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    for cfg,text in ((a,"Дома"),(b,"На работе")):
        with db.session(cfg) as conn:
            repo.apply_sync(conn,{"inbox":{"upsert":[{**item,"text":text,"updated":2000}]}})
    exchange(a,folder)
    with pytest.raises(sync.SyncError,match="Конфликт одной записи"):
        exchange(b,folder)
    with db.reader(b) as conn:
        assert repo.list_inbox(conn)[0]["text"]=="На работе"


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


def test_legacy_history_conversion_preserves_files(pair):
    from lifegraph import single_sync

    a,b,folder=pair
    put(a,"legacy")
    old,old_path=create_legacy_append_only_snapshot(a,folder)
    exchange(a,folder)
    assert old_path.exists()
    assert (folder/"lifegraph.lgrsync").exists()
    exchange(b,folder)
    put(b,"updated")
    exchange(b,folder)
    exchange(a,folder)
    assert get(a)[0]=="updated"
    versions,heads,_,_,legacy=single_sync.scan_history(folder,PASSWORD)
    assert len(versions)==1 and len(heads)==1
    assert old["id"] in legacy
    assert old_path.exists()
    assert len(list(folder.glob("*.lgrsync")))==2

def test_immutable_v2_history_migrates_and_older_device_catches_up(pair,tmp_path):
    import datetime as dt
    import hashlib
    import uuid
    from lifegraph import single_sync

    a,b,folder=pair
    db.migrate(b)
    _,_,salt,cipher=sync.scan(folder,PASSWORD)

    def snapshot(cfg, parent, *, fixed_root=False):
        source=tmp_path/(uuid.uuid4().hex+".db")
        sync.snapshot(cfg.db_path,source)
        logical,schema=sync.fingerprint(source)
        payload=source.read_bytes()
        meta={
            "id":uuid.uuid4().hex,
            "parent":parent,
            "immutableVersion":2,
            "hash":logical,
            "schema":schema,
            "payload":hashlib.sha256(payload).hexdigest(),
            "created":dt.datetime.now(dt.timezone.utc).isoformat(),
            "device":cfg.data_dir.name,
        }
        path=folder/(meta["id"]+sync.EXT)
        sync.atomic_bytes(path,sync._encode(cipher,salt,meta,payload))
        if fixed_root:
            fixed=folder/"lifegraph.lgrsync"
            path.rename(fixed)
            path=fixed
        sync.mark(cfg,meta)
        return meta,path

    put(a,"first")
    root,root_path=snapshot(a,None,fixed_root=True)
    sync.snapshot(a.db_path,b.db_path)
    sync.mark(b,root)

    put(a,"second")
    middle,_=snapshot(a,root["id"])
    put(a,"latest")
    head,_=snapshot(a,middle["id"])

    # Convert the old fixed-name root to its authenticated ID filename.
    retained=folder/(root["id"]+sync.EXT)
    root_path.rename(retained)
    retained_bytes=retained.read_bytes()

    # Main device is already at the verified old head; it creates the new
    # permanent file without deleting or rewriting any old snapshot.
    assert "Данные совпадают" in exchange(a,folder)
    current,_,_,_=single_sync.read_current(folder/"lifegraph.lgrsync",PASSWORD)
    assert current["meta"]["legacyHead"]==head["id"]
    assert retained.exists() and retained.read_bytes()==retained_bytes
    assert len(list(folder.glob("*.lgrsync")))==4

    # A second device whose baseline is two generations behind still proves
    # ancestry through the retained immutable v2 chain and receives latest data.
    result = exchange(b,folder)
    assert (
        "Облачная версия получена" in result
        or "Записи с обоих компьютеров объединены" in result
    )
    assert get(a)[0]==get(b)[0]=="latest"
    assert sync.status(a)["linked"] and sync.status(b)["linked"]

    # Once both devices have adopted the permanent file, the old chain can
    # be removed; the permanent file remains independently verifiable.
    for path in folder.glob("*.lgrsync"):
        if path.name!="lifegraph.lgrsync":
            path.unlink()
    assert "Данные совпадают" in exchange(a,folder)
    assert "Данные совпадают" in exchange(b,folder)
    versions,heads,_,_,legacy=single_sync.scan_history(folder,PASSWORD)
    assert len(versions)==1 and len(heads)==1 and not legacy
    assert list(folder.glob("*.lgrsync"))==[folder/"lifegraph.lgrsync"]

def test_legacy_fixed_name_root_is_preserved_before_single_file_conversion(pair):
    from lifegraph import single_sync

    a, _, folder = pair
    put(a, "legacy fixed-name root")
    legacy, legacy_path = create_legacy_append_only_snapshot(a, folder)

    fixed_path = folder / "lifegraph.lgrsync"
    legacy_path.rename(fixed_path)
    old_bytes = fixed_path.read_bytes()

    # The old fixed-name snapshot is not the new single-file format. Refuse to
    # overwrite it until it has been retained under its authenticated snapshot ID.
    with pytest.raises(sync.SyncError, match="Неизвестный формат актуального снимка"):
        exchange(a, folder)
    assert fixed_path.read_bytes() == old_bytes

    retained_path = folder / (legacy["id"] + sync.EXT)
    fixed_path.rename(retained_path)
    assert "Данные совпадают" in exchange(a, folder)

    assert retained_path.exists()
    assert retained_path.read_bytes() == old_bytes
    current, _, _, _ = single_sync.read_current(folder / "lifegraph.lgrsync", PASSWORD)
    assert current["meta"]["single"] == 1
    assert current["meta"]["legacyHead"] == legacy["id"]
    assert [legacy["id"], legacy["hash"]] in current["meta"]["ancestors"]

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

def test_restore_failure_rolls_back_previous_database(pair, monkeypatch):
    a, b, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    before = sync.fingerprint(b.db_path)[0]
    put(a, "next")
    exchange(a, folder)
    real_snapshot = sync.snapshot

    def fail_after_copy(source, dest):
        real_snapshot(source, dest)
        if source.name == "restored.db" and dest == b.db_path:
            raise OSError("simulated failure after copy")

    monkeypatch.setattr(sync, "snapshot", fail_after_copy)
    with pytest.raises(sync.SyncError, match="прежняя база восстановлена"):
        exchange(b, folder)
    assert sync.fingerprint(b.db_path)[0] == before
    assert get(b)[0] == "base"
    assert list((b.data_dir / "sync-recovery").glob("*.db"))


def test_recover_after_publish_before_baseline_update(pair, monkeypatch):
    a, b, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    put(a, "next")
    real_mark = sync.mark

    def fail_mark(*args, **kwargs):
        raise OSError("simulated interrupted baseline update")

    monkeypatch.setattr(sync, "mark", fail_mark)
    with pytest.raises(OSError):
        exchange(a, folder)
    monkeypatch.setattr(sync, "mark", real_mark)
    exchange(a, folder)
    versions, heads, _, _ = sync.scan(folder, PASSWORD)
    assert len(versions) == 1 and len(heads) == 1
    exchange(b, folder)
    assert get(b)[0] == "next"



def test_local_status_reports_exchange_but_not_remote_delivery(pair):
    a, _, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    state = sync.status(a)
    assert state["configured"] and state["linked"] and state["folderAvailable"]
    assert state["version"] and state["last"]["outcome"] == "ok"
    assert state["deliveryConfirmed"] is False
    with pytest.raises(sync.SyncError, match="Неверный пароль"):
        sync.synchronize(a, folder, "different-password", "home")
    assert sync.status(a)["last"]["outcome"] == "error"
    assert sync.status(a)["version"] == state["version"]
    assert "different-password" not in sync.status_path(a).read_text(encoding="utf-8")


