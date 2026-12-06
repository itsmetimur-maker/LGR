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

def test_session_exchange_before_and_after_server(pair, monkeypatch):
    import importlib.util
    import uvicorn
    a, b, folder = pair
    put(a, "home first")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    put(a, "home latest")
    exchange(a, folder)
    path = Path(__file__).resolve().parents[1] / "run.py"
    spec = importlib.util.spec_from_file_location("lifegraph_run_test", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    monkeypatch.setattr(sys, "argv", ["run.py", "--cloud-sync", "--data", str(b.data_dir), "--no-browser"])
    monkeypatch.setenv("LIFEGRAPH_DATA", str(b.data_dir))
    monkeypatch.setattr(runner, "port_busy", lambda *_: False)
    prompts = []
    def password(prompt):
        prompts.append(prompt)
        return PASSWORD
    monkeypatch.setattr(runner.getpass, "getpass", password)

    def serve(*args, **kwargs):
        assert get(b)[0] == "home latest"
        with pytest.raises(sync.SyncError, match="База используется"):
            with sync.local_lock(b):
                pass
        put(b, "work next")

    monkeypatch.setattr(uvicorn, "run", serve)
    runner.main()
    assert len(prompts) == 1
    exchange(a, folder)
    assert get(a)[0] == "work next"


def test_session_refuses_unconnected_pc(pair, monkeypatch):
    import importlib.util
    import uvicorn
    _, b, _ = pair
    path = Path(__file__).resolve().parents[1] / "run.py"
    spec = importlib.util.spec_from_file_location("lifegraph_run_test", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    monkeypatch.setattr(sys, "argv", ["run.py", "--cloud-sync", "--data", str(b.data_dir), "--no-browser"])
    monkeypatch.setenv("LIFEGRAPH_DATA", str(b.data_dir))
    monkeypatch.setattr(runner, "port_busy", lambda *_: False)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("Must not start"))
    monkeypatch.setattr(runner.getpass, "getpass", lambda *_: pytest.fail("Must not request password"))
    with pytest.raises(SystemExit) as exc:
        runner.main()
    assert exc.value.code == 1
    assert not b.db_path.exists()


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


def test_cloud_settings_api_only_configures_folder(tmp_path):
    from starlette.testclient import TestClient
    from lifegraph.app import create_app
    cfg = Config(tmp_path / "data")
    folder = tmp_path / "cloud"
    folder.mkdir()
    app = create_app(cfg, static_dir=tmp_path / "no-frontend")
    with TestClient(app) as c:
        assert c.get("/api/cloud-sync").json()["configured"] is False
        assert c.post("/api/cloud-sync/configure", json={"folder": "relative"}).status_code == 400
        assert c.post("/api/cloud-sync/configure", json={"folder": str(cfg.data_dir)}).status_code == 400
        r = c.post("/api/cloud-sync/configure", json={"folder": str(folder)})
        assert r.status_code == 200 and r.json()["configured"]
        assert not r.json()["linked"] and not r.json()["deliveryConfirmed"]
        assert not list(folder.iterdir())
        app.state.cloud_sync_session = True
        assert c.get("/api/cloud-sync").json()["sessionEnabled"]
        assert c.post("/api/cloud-sync/configure", json={"folder": str(folder)}).status_code == 409


def _wizard_runner():
    import importlib.util
    path = Path(__file__).resolve().parents[1] / "run.py"
    spec = importlib.util.spec_from_file_location("lifegraph_wizard_test", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


def test_wizard_initializes_and_connects_without_commands(pair, monkeypatch):
    a, b, folder = pair
    put(a, "first")
    sync.folder_config(a).unlink()
    sync.folder_config(b).unlink()
    runner = _wizard_runner()
    prompts = iter([str(folder), "1", "да", "да"])
    monkeypatch.setattr("builtins.input", lambda *_: next(prompts))
    monkeypatch.setattr(runner.getpass, "getpass", lambda *_: PASSWORD)
    with sync.local_lock(a):
        after = runner.prepare_cloud_session(a, interactive_setup=True)
        assert sync.status(a)["linked"]
        put(a, "next")
        after()
    prompts = iter([str(folder), "2", "да"])
    with sync.local_lock(b):
        runner.prepare_cloud_session(b, interactive_setup=True)
    assert sync.status(b)["linked"] and get(b)[0] == "next"


def test_wizard_does_not_replace_independent_local_database(pair, monkeypatch):
    a, b, folder = pair
    put(a, "home")
    db.migrate(b)
    put(b, "work")
    exchange(a, folder, initialize=True)
    runner = _wizard_runner()
    prompts = iter(["2", "да"])
    monkeypatch.setattr("builtins.input", lambda *_: next(prompts))
    monkeypatch.setattr(runner.getpass, "getpass", lambda *_: PASSWORD)
    with sync.local_lock(b):
        with pytest.raises(sync.SyncError, match="самостоятельная база"):
            runner.prepare_cloud_session(b, interactive_setup=True)
    assert get(b)[0] == "work"
    assert not sync.status(b)["linked"]


def test_wizard_cannot_reinitialize_existing_history(pair, monkeypatch):
    a, b, folder = pair
    put(a, "home")
    db.migrate(b)
    put(b, "work")
    exchange(a, folder, initialize=True)
    runner = _wizard_runner()
    prompts = iter(["1", "да", "да"])
    monkeypatch.setattr("builtins.input", lambda *_: next(prompts))
    monkeypatch.setattr(runner.getpass, "getpass", lambda *_: PASSWORD)
    with sync.local_lock(b):
        with pytest.raises(sync.SyncError, match="история уже существует"):
            runner.prepare_cloud_session(b, interactive_setup=True)
    assert get(b)[0] == "work"
    assert len(list(folder.glob("*.lgrsync"))) == 1


def test_wizard_cancelled_before_password_or_transfer(pair, monkeypatch):
    a, _, folder = pair
    put(a, "local")
    runner = _wizard_runner()
    prompts = iter(["1", "да", "нет"])
    monkeypatch.setattr("builtins.input", lambda *_: next(prompts))
    monkeypatch.setattr(runner.getpass, "getpass", lambda *_: pytest.fail("Must not request password"))
    with sync.local_lock(a):
        with pytest.raises(sync.SyncError, match="отменено"):
            runner.prepare_cloud_session(a, interactive_setup=True)
    assert not list(folder.iterdir())
    assert get(a)[0] == "local"


def test_remembered_password_skips_future_prompt(pair, monkeypatch):
    from lifegraph import cloud_secret
    a, _, folder = pair
    put(a, "initial")
    exchange(a, folder, initialize=True)
    runner = _wizard_runner()
    stored = {}
    monkeypatch.setattr(cloud_secret, "supported", lambda: True)
    monkeypatch.setattr(cloud_secret, "load", lambda cfg: stored.get(cfg.data_dir))
    monkeypatch.setattr(cloud_secret, "save", lambda cfg, p: stored.__setitem__(cfg.data_dir, p))
    monkeypatch.setattr(runner.getpass, "getpass", lambda *_: PASSWORD)
    monkeypatch.setattr("builtins.input", lambda *_: "ДА")
    with sync.local_lock(a):
        runner.prepare_cloud_session(a, interactive_setup=True, remember_password=True)
    assert stored[a.data_dir] == PASSWORD
    monkeypatch.setattr(runner.getpass, "getpass", lambda *_: pytest.fail("No repeated password"))
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("No repeated setup"))
    with sync.local_lock(a):
        runner.prepare_cloud_session(a, interactive_setup=True, remember_password=True)


def test_password_not_remembered_without_consent(pair, monkeypatch):
    from lifegraph import cloud_secret
    a, _, folder = pair
    put(a, "initial")
    exchange(a, folder, initialize=True)
    runner = _wizard_runner()
    monkeypatch.setattr(cloud_secret, "supported", lambda: True)
    monkeypatch.setattr(cloud_secret, "load", lambda *_: None)
    monkeypatch.setattr(cloud_secret, "save", lambda *_: pytest.fail("No consent"))
    monkeypatch.setattr(runner.getpass, "getpass", lambda *_: PASSWORD)
    monkeypatch.setattr("builtins.input", lambda *_: "нет")
    with sync.local_lock(a):
        runner.prepare_cloud_session(a, interactive_setup=True, remember_password=True)


def test_dpapi_roundtrip_and_forget(tmp_path):
    from lifegraph import cloud_secret
    if not cloud_secret.supported():
        pytest.skip("DPAPI is Windows-only")
    cfg = Config(tmp_path / "local")
    password = "уникальная тестовая фраза 123!"
    cloud_secret.save(cfg, password)
    encrypted = cloud_secret.path(cfg).read_bytes()
    assert password.encode("utf-8") not in encrypted
    assert cloud_secret.load(cfg) == password
    cloud_secret.forget(cfg)
    assert cloud_secret.load(cfg) is None


def test_publish_only_never_replaces_running_database(pair):
    a, b, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    put(a, "new from home")
    exchange(a, folder, publish_only=True)
    before = sync.fingerprint(b.db_path)[0]
    with pytest.raises(sync.SyncError, match="Локальная база не заменена"):
        exchange(b, folder, publish_only=True)
    assert sync.fingerprint(b.db_path)[0] == before
    assert get(b)[0] == "base"
    exchange(b, folder)
    assert get(b)[0] == "new from home"


def test_live_publish_api_requires_session_and_preserves_local_state(pair):
    from starlette.testclient import TestClient
    from lifegraph.app import create_app
    a, b, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    app = create_app(a, static_dir=a.data_dir / "no-frontend")
    with TestClient(app) as c:
        assert c.post("/api/cloud-sync/publish").status_code == 409
        app.state.cloud_sync_session = True
        app.state.cloud_publish = lambda: sync.synchronize(a, folder, PASSWORD, "home", publish_only=True)
        assert c.get("/api/cloud-sync").json()["canPublish"]
        put(a, "live change")
        result = c.post("/api/cloud-sync/publish")
        assert result.status_code == 200 and result.json()["ok"]
        assert get(a)[0] == "live change"
    exchange(b, folder)
    assert get(b)[0] == "live change"


def test_inbox_in_encrypted_cloud_snapshot(pair):
    from lifegraph import repo
    a,b,folder=pair
    item={"id":"i1","text":"Личная свободная мысль","t":1700000000000,"updated":1700000000000}
    with db.session(a) as conn:
        repo.apply_sync(conn,{"inbox":{"upsert":[item]}})
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    with db.reader(b) as conn:
        assert repo.list_inbox(conn)==[item]
    with db.session(b) as conn:
        repo.apply_sync(conn,{"inbox":{"upsert":[{**item,"text":"Уточнение","updated":1700000000001}]}})
    exchange(b,folder)
    exchange(a,folder)
    with db.reader(a) as conn:
        assert repo.list_inbox(conn)[0]["text"]=="Уточнение"


def test_merge_keeps_deletion_and_independent_graph_change(pair):
    from lifegraph import repo
    a,b,folder=pair
    item={"id":"old","text":"Удалить","t":1000,"updated":1000}
    with db.session(a) as conn:
        repo.apply_sync(conn,{"inbox":{"upsert":[item]}})
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    with db.session(a) as conn:
        repo.apply_sync(conn,{"inbox":{"delete":["old"]},"nodes":{"upsert":[{"id":"new","type":"sphere","title":"Здоровье"}]}})
    with db.session(b) as conn:
        repo.apply_sync(conn,{"inbox":{"upsert":[{"id":"new-note","text":"Другая запись","t":2000,"updated":2000}]}})
    exchange(a,folder)
    exchange(b,folder)
    exchange(a,folder)
    for cfg in (a,b):
        with db.reader(cfg) as conn:
            assert [r["id"] for r in repo.list_inbox(conn)]==["new-note"]
            assert [r["id"] for r in repo.list_nodes(conn)]==["new"]


def test_normal_launcher_receives_without_prompts(pair, monkeypatch):
    from lifegraph import cloud_secret
    import uvicorn
    a,b,folder=pair
    put(a,"home")
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    put(a,"home latest")
    exchange(a,folder)
    runner=_wizard_runner()
    monkeypatch.setattr(sys,"argv",["run.py","--data",str(b.data_dir),"--no-browser"])
    monkeypatch.setenv("LIFEGRAPH_DATA",str(b.data_dir))
    monkeypatch.setattr(runner,"port_busy",lambda *_:False)
    monkeypatch.setattr(cloud_secret,"load",lambda *_:PASSWORD)
    monkeypatch.setattr(runner.getpass,"getpass",lambda *_:pytest.fail("Unexpected password prompt"))
    monkeypatch.setattr("builtins.input",lambda *_:pytest.fail("Unexpected confirmation"))
    def serve(app,*args,**kwargs):
        assert get(b)[0]=="home latest"
        assert callable(app.state.cloud_auto_publish)
        put(b,"work latest")
    monkeypatch.setattr(uvicorn,"run",serve)
    runner.main()
    exchange(a,folder)
    assert get(a)[0]=="work latest"


def test_auto_worker_publishes_saved_records_and_retries(pair, monkeypatch):
    import time
    from starlette.testclient import TestClient
    from lifegraph import app as application, repo
    a,b,folder=pair
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    monkeypatch.setattr(application,"CLOUD_RETRY_SECONDS",0.15)
    monkeypatch.setattr(application,"CLOUD_DEBOUNCE_SECONDS",0.05)
    app=application.create_app(a,static_dir=a.data_dir/"no-frontend")
    calls=[]
    def publish():
        calls.append(True)
        if len(calls)==1:
            sync.record_status(a,"error","Test temporary failure")
            raise sync.SyncError("Test temporary failure")
        return sync.synchronize(a,folder,PASSWORD,"home",publish_only=True)
    app.state.cloud_auto_publish=publish
    app.state.cloud_publish=publish
    app.state.cloud_sync_session=True
    with TestClient(app) as c:
        assert c.get("/api/cloud-sync").json()["automatic"]
        assert c.post("/api/sync",json={"inbox":{"upsert":[{"id":"auto","text":"Автоматически","t":1000,"updated":1000}]}}).status_code==200
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            status=c.get("/api/cloud-sync").json()
            if len(calls)>=2 and not status["busy"] and not status["pending"] and status["last"]["outcome"]=="ok":
                break
            time.sleep(.05)
        else:
            pytest.fail("Automatic publish did not complete")
    exchange(b,folder)
    with db.reader(b) as conn:
        assert [x["text"] for x in repo.list_inbox(conn)]==["Автоматически"]


def test_first_connection_merges_independent_entries(pair):
    from lifegraph import repo
    a,b,folder=pair
    db.migrate(b)
    for cfg,ident,title in ((a,"home","Дом"),(b,"work","Работа")):
        with db.session(cfg) as conn:
            repo.apply_sync(conn,{"nodes":{"upsert":[{"id":ident,"type":"sphere","title":title}]},
                "inbox":{"upsert":[{"id":"note-"+ident,"text":title,"t":1000,"updated":1000,
                "date":"2026-12-03","type":"idea","nodeIds":[ident]}]}})
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    exchange(a,folder)
    for cfg in (a,b):
        assert sync.status(cfg)["linked"]
        with db.reader(cfg) as conn:
            assert {x["id"] for x in repo.list_nodes(conn)}=={"home","work"}
            notes={x["id"]:x for x in repo.list_inbox(conn)}
            assert set(notes)=={"note-home","note-work"}
            assert notes["note-work"]["nodeIds"]==["work"]
    assert len(list(folder.glob("*.lgrsync")))==1
    assert len(list((b.data_dir/"sync-recovery").glob("*.db")))>=2


def test_first_connection_uses_verified_backup_for_deletion(pair):
    from lifegraph import repo
    a,b,folder=pair
    with db.session(a) as conn:
        repo.apply_sync(conn,{"inbox":{"upsert":[{"id":"old","text":"old","t":1000,"updated":1000}]}})
    exchange(a,folder,initialize=True)
    # Simulate copied database without a cloud baseline, but with a verified old backup.
    sync.snapshot(a.db_path,b.db_path)
    b.backups_dir.mkdir(exist_ok=True)
    sync.snapshot(b.db_path,b.backups_dir/"lifegraph_common.db")
    with db.session(a) as conn:
        repo.apply_sync(conn,{"inbox":{"delete":["old"]}})
    exchange(a,folder)
    with db.session(b) as conn:
        repo.apply_sync(conn,{"inbox":{"upsert":[{"id":"new","text":"new","t":2000,"updated":2000}]}})
    exchange(b,folder)
    exchange(a,folder)
    for cfg in (a,b):
        with db.reader(cfg) as conn:
            assert [x["id"] for x in repo.list_inbox(conn)]==["new"]


def test_first_connection_resolves_check_timestamps(pair):
    from lifegraph import repo
    a,b,folder=pair
    with db.session(a) as conn:
        repo.apply_sync(conn,{"nodes":{"upsert":[{"id":"habit","type":"habit","title":"Привычка"}]},
            "checks":{"upsert":{"2026-12-03|habit":{"result":"partial","t":1000},
                                "2026-12-02|habit":{"result":"done","t":1000}}}})
    sync.snapshot(a.db_path,b.db_path)
    with db.session(b) as conn:
        repo.apply_sync(conn,{"checks":{"upsert":{"2026-12-03|habit":{"result":"done","t":2000},
                                "2026-12-02|habit":{"result":"done","t":3000}}},
            "inbox":{"upsert":[{"id":"work-note","text":"Рабочая запись","t":2000,"updated":2000}]}})
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    exchange(a,folder)
    for cfg in (a,b):
        with db.reader(cfg) as conn:
            assert repo.load_state(conn)["checks"]=={
                "2026-12-03|habit":{"result":"done","t":2000},
                "2026-12-02|habit":{"result":"done","t":3000}}
            assert repo.list_inbox(conn)[0]["id"]=="work-note"


def test_parallel_checks_and_records_merge(pair):
    from lifegraph import repo
    a,b,folder=pair
    with db.session(a) as conn:
        repo.apply_sync(conn,{"nodes":{"upsert":[{"id":"habit","type":"habit","title":"Привычка"}]}})
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    for cfg,day in ((a,"2026-12-02"),(b,"2026-12-03")):
        with db.session(cfg) as conn:
            repo.apply_sync(conn,{"checks":{"upsert":{day+"|habit":{"result":"done","t":1000}}},
                "inbox":{"upsert":[{"id":day,"text":day,"t":1000,"updated":1000}]}})
    exchange(a,folder)
    exchange(b,folder)
    exchange(a,folder)
    for cfg in (a,b):
        with db.reader(cfg) as conn:
            assert len(repo.load_state(conn)["checks"])==2
            assert len(repo.list_inbox(conn))==2


def test_initial_ambiguous_checks_and_other_conflicts_reported(pair):
    from lifegraph import repo
    a,b,folder=pair
    with db.session(a) as conn:
        repo.apply_sync(conn,{"nodes":{"upsert":[{"id":"habit","type":"habit","title":"Привычка"}]},
            "checks":{"upsert":{"2026-12-03|habit":{"result":"done","t":1000}}},"settings":{"theme":"light"}})
    sync.snapshot(a.db_path,b.db_path)
    with db.session(b) as conn:
        repo.apply_sync(conn,{"checks":{"upsert":{"2026-12-03|habit":{"result":"skip","t":1000}}},
            "settings":{"theme":"dark"}})
    exchange(a,folder,initialize=True)
    before=sync.fingerprint(b.db_path)
    with pytest.raises(sync.SyncError,match="отметки"):
        exchange(b,folder)
    assert sync.fingerprint(b.db_path)==before


def test_initial_connection_reconciles_edge_and_settings(pair):
    import json
    from lifegraph import repo
    a,b,folder=pair
    nodes=[{"id":"g","type":"goal","title":"Цель"},
           {"id":"h","type":"habit","title":"Привычка"}]
    edge={"id":"e","source":"h","target":"g","type":"influences",
          "weight":0.5,"created":1000}
    with db.session(a) as conn:
        repo.apply_sync(conn,{"nodes":{"upsert":nodes},"edges":{"upsert":[edge]},
            "settings":{"theme":"light","uiFontSize":14,"wipLimit":7,"focusDepth":2}})
    sync.snapshot(a.db_path,b.db_path)
    with db.session(b) as conn:
        repo.apply_sync(conn,{"edges":{"upsert":[{**edge,"weight":0.8}]},
            "settings":{"theme":"dark","uiFontSize":16,"wipLimit":9,"abandonDays":21},
            "inbox":{"upsert":[{"id":"work","text":"Рабочая запись","t":2000,"updated":2000}]}})
    exchange(a,folder,initialize=True)
    message=exchange(b,folder)
    assert "Разрешено расхождений" in message
    exchange(a,folder)
    for cfg in (a,b):
        with db.reader(cfg) as conn:
            state=repo.load_state(conn)
            assert state["edges"][0]["weight"]==0.5
            assert state["settings"]=={"theme":"dark","uiFontSize":16,"wipLimit":7,"focusDepth":2,"abandonDays":21}
            assert state["inbox"][0]["id"]=="work"
    report=next((b.data_dir/"sync-recovery").glob("initial-merge-*.json"))
    data=json.loads(report.read_text(encoding="utf-8"))
    assert {x["table"] for x in data["decisions"]}=={"edges","settings"}
    assert (report.parent/data["localBackup"]).exists()
    assert (report.parent/data["cloudBackup"]).exists()


def test_initial_connection_ignores_edge_created_only(pair):
    from lifegraph import repo
    a,b,folder=pair
    with db.session(a) as conn:
        repo.apply_sync(conn,{"nodes":{"upsert":[{"id":"g","type":"goal","title":"Цель"},
            {"id":"h","type":"habit","title":"Привычка"}]},
            "edges":{"upsert":[{"id":"e","source":"h","target":"g","type":"influences","weight":0.5,"created":1000}]}})
    sync.snapshot(a.db_path,b.db_path)
    with db.session(b) as conn:
        conn.execute("UPDATE edges SET created=2000 WHERE id='e'")
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    assert sync.status(b)["linked"]
    assert not list((b.data_dir/"sync-recovery").glob("initial-merge-*.json"))



def test_snapshots_use_one_permanent_file_and_replace_atomically(pair):
    from lifegraph import single_sync

    a,b,folder=pair
    put(a,"first")
    exchange(a,folder,initialize=True)
    path=folder/"lifegraph.lgrsync"
    first_bytes=path.read_bytes()
    first,_,_,_=single_sync.read_current(path,PASSWORD)
    first_id=first["meta"]["id"]
    first_hash=first["meta"]["hash"]
    assert first["meta"]["single"]==1
    assert first["meta"]["parent"] is None
    assert len(list(folder.glob("*.lgrsync")))==1

    put(a,"second")
    exchange(a,folder)
    second_bytes=path.read_bytes()
    second,_,_,_=single_sync.read_current(path,PASSWORD)
    assert second_bytes!=first_bytes
    assert second["meta"]["id"]!=first_id
    assert [first_id,first_hash] in second["meta"]["ancestors"]
    assert len(list(folder.glob("*.lgrsync")))==1
    assert not list(folder.glob(".*.tmp"))

    put(a,"third")
    exchange(a,folder)
    exchange(b,folder)
    current,_,_,_=single_sync.read_current(path,PASSWORD)
    assert current["meta"]["id"]!=second["meta"]["id"]
    assert len(list(folder.glob("*.lgrsync")))==1
    assert get(b)[0]=="third"
    assert not list(folder.glob(".*.tmp"))


def test_parallel_single_file_updates_preserve_conflict_copy(pair,tmp_path):
    import shutil

    a,b,folder=pair
    put(a,"base")
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    path=folder/"lifegraph.lgrsync"
    stale=tmp_path/"stale-dropbox-view"
    stale.mkdir()
    shutil.copy2(path,stale/path.name)

    put(a,"home branch")
    exchange(a,folder)
    main_before=path.read_bytes()

    put(b,"work branch")
    exchange(b,stale)
    branch_bytes=(stale/path.name).read_bytes()
    conflict=folder/"lifegraph (Конфликтующая копия с компьютера TIMUR).lgrsync"
    conflict.write_bytes(branch_bytes)

    before=sync.fingerprint(a.db_path)
    with pytest.raises(sync.SyncError,match="содержит отличающиеся данные"):
        exchange(a,folder)
    assert path.read_bytes()==main_before
    assert conflict.read_bytes()==branch_bytes
    assert sync.fingerprint(a.db_path)==before
    assert get(a)[0]=="home branch"


def test_partial_snapshot_transfer_blocks_without_replacing_local_database(pair):
    import uuid

    a,b,folder=pair
    put(a,"complete")
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    before=sync.fingerprint(b.db_path)
    partial=folder/(uuid.uuid4().hex+sync.EXT)
    partial.write_bytes(b"LGRSYNC1-partial-upload")
    with pytest.raises(sync.SyncError,match="Неполный заголовок"):
        exchange(b,folder)
    assert sync.fingerprint(b.db_path)==before
    assert get(b)[0]=="complete"
    assert partial.exists()


def test_latest_single_file_embeds_lineage_for_stale_device(pair,tmp_path):
    import shutil

    a,b,folder=pair
    put(a,"base")
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    current=folder/"lifegraph.lgrsync"
    first,_,_,_=__import__("lifegraph.single_sync",fromlist=["read_current"]).read_current(current,PASSWORD)

    put(a,"newer")
    exchange(a,folder)
    stale=tmp_path/"stale-dropbox-view"
    stale.mkdir()
    shutil.copy2(current,stale/current.name)

    exchange(b,stale)
    assert get(b)[0]=="newer"
    versions,heads,_,_,_=__import__("lifegraph.single_sync",fromlist=["scan_history"]).scan_history(stale,PASSWORD)
    assert len(versions)==1 and len(heads)==1
    assert [first["meta"]["id"],first["meta"]["hash"]] in versions[heads[0]]["meta"]["ancestors"]


def test_legacy_mutable_root_accepts_embedded_ancestry_without_legacy_payload(pair):
    from lifegraph import single_sync

    a, _, folder = pair
    put(a, "legacy base")
    legacy, legacy_path = create_legacy_append_only_snapshot(a, folder)
    put(a, "current legacy-root data")
    root = create_legacy_mutable_snapshot(
        a, folder, legacy_head=legacy["id"],
        ancestors=[[legacy["id"], legacy["hash"]]],
    )
    root_bytes = root.read_bytes()
    legacy_path.unlink()

    before = sync.fingerprint(a.db_path)
    assert "Данные совпадают" in exchange(a, folder)
    assert sync.fingerprint(a.db_path) == before

    original, _, _, _ = single_sync.read_current(root, PASSWORD)
    original_id = original["meta"]["id"]
    original_hash = original["meta"]["hash"]
    put(a, "updated single-file data")
    assert "обновлён" in exchange(a, folder)
    version, _, _, _ = single_sync.read_current(root, PASSWORD)
    assert root.read_bytes()!=root_bytes
    assert version["meta"]["id"] != original_id
    assert [original_id, original_hash] in version["meta"]["ancestors"]
    assert not legacy_path.exists()
    versions, heads, _, _, _ = single_sync.scan_history(folder, PASSWORD)
    assert len(heads)==1 and len(versions)==1
    assert versions[heads[0]]["meta"]["id"]==version["meta"]["id"]


def test_legacy_mutable_root_updates_in_place_and_old_device_catches_up(pair):
    from lifegraph import single_sync

    a,b,folder=pair
    put(a,"legacy base")
    sync.snapshot(a.db_path,b.db_path)
    legacy,legacy_path=create_legacy_append_only_snapshot(a,folder)
    put(a,"current legacy-root data")
    root=create_legacy_mutable_snapshot(
        a,folder,legacy_head=legacy["id"],
        ancestors=[[legacy["id"],legacy["hash"]]],
    )
    root_before=root.read_bytes()

    assert "Данные совпадают" in exchange(a,folder)
    put(a,"new single-file data")
    assert "обновлён" in exchange(a,folder)
    assert root.read_bytes()!=root_before
    assert legacy_path.exists()
    version,_,_,_=single_sync.read_current(root,PASSWORD)
    assert [legacy["id"],legacy["hash"]] in version["meta"]["ancestors"]

    sync.mark(b,legacy)
    assert "Облачная версия получена" in exchange(b,folder)
    assert get(b)[0]=="new single-file data"
    assert len(list(folder.glob("*.lgrsync")))==2


def test_legacy_head_remains_pinned_after_many_single_file_updates():
    from lifegraph import single_sync

    legacy_id = "legacy-root-id"
    legacy_hash = "legacy-root-hash"
    prior = {"id": legacy_id, "hash": legacy_hash, "ancestors": []}
    ancestors = single_sync.build_ancestors(prior, legacy_id)

    for index in range(single_sync.MAX_ANCESTORS + 40):
        prior = {
            "id": f"single-{index}",
            "hash": f"hash-{index}",
            "ancestors": ancestors,
        }
        ancestors = single_sync.build_ancestors(prior, legacy_id)

    assert len(ancestors) == single_sync.MAX_ANCESTORS
    assert ancestors[0] == [legacy_id, legacy_hash]
    assert ancestors[-1] == [prior["id"], prior["hash"]]

def test_publish_refuses_to_replace_unexpected_cloud_version(pair,tmp_path):
    from lifegraph import single_sync

    a,_,folder=pair
    put(a,"stable")
    exchange(a,folder,initialize=True)
    path=folder/"lifegraph.lgrsync"
    before=path.read_bytes()
    version,salt,cipher,_=single_sync.read_current(path,PASSWORD)
    source=tmp_path/"source.db"
    sync.snapshot(a.db_path,source)
    logical,schema=sync.fingerprint(source)
    with pytest.raises(sync.SyncError,match="изменился"):
        single_sync.publish(folder,source,logical,schema,version["meta"],salt,cipher,
                            "test-device",expected="not-the-current-digest",legacy_head=None)
    assert path.read_bytes()==before

    # Simulate another writer creating the permanent file after the initial
    # absence check. Initial installation must not replace that file.
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(single_sync, "digest", lambda _path: None)
    try:
        with pytest.raises(sync.SyncError, match="Не удалось атомарно обновить"):
            single_sync.publish(folder,source,logical,schema,version["meta"],salt,cipher,
                                "test-device",expected=None,legacy_head=None)
    finally:
        monkeypatch.undo()
    assert path.read_bytes()==before
    assert not list(folder.glob(".*.tmp"))

def test_dropbox_conflict_copy_with_same_database_is_ignored_and_preserved(pair):
    a, _, folder = pair
    put(a, "unchanged")
    main = create_legacy_mutable_snapshot(a, folder)
    conflict = folder / "lifegraph (Конфликтующая копия с компьютера TIMUR 2026-12-04).lgrsync"
    conflict.write_bytes(main.read_bytes())

    assert "Данные совпадают" in exchange(a, folder)
    assert main.exists() and conflict.exists()
    assert conflict.read_bytes() == main.read_bytes()


def test_dropbox_conflict_copy_with_same_id_but_different_encryption_is_rejected(pair):
    import tempfile
    from lifegraph import single_sync

    a, _, folder = pair
    put(a, "unchanged")
    main = create_legacy_mutable_snapshot(a, folder)
    conflict = folder / "lifegraph (Конфликтующая копия с компьютера TIMUR 2026-12-04).lgrsync"

    version, salt, cipher, _ = single_sync.read_current(main, PASSWORD)
    with tempfile.TemporaryDirectory() as tmp:
        payload_path = Path(tmp) / "payload.db"
        sync.load_payload(version, cipher, payload_path)
        payload = payload_path.read_bytes()
    # Fernet encryption is randomized: this has the same metadata and DB payload,
    # but is not a byte-identical copy of the original snapshot.
    conflict.write_bytes(sync._encode(cipher, salt, version["meta"], payload))

    main_before, conflict_before = main.read_bytes(), conflict.read_bytes()
    assert conflict_before != main_before
    with pytest.raises(sync.SyncError, match="тот же ID"):
        exchange(a, folder)
    assert main.read_bytes() == main_before
    assert conflict.read_bytes() == conflict_before
    assert get(a)[0] == "unchanged"


def test_dropbox_conflict_copy_with_different_database_is_reported_and_preserved(pair):
    import datetime as dt
    import hashlib
    import uuid
    import tempfile
    from lifegraph import single_sync

    a, _, folder = pair
    put(a, "main version")
    main = create_legacy_mutable_snapshot(a, folder)
    conflict = folder / "lifegraph (Конфликтующая копия с компьютера TIMUR 2026-12-04).lgrsync"

    version, salt, cipher, _ = single_sync.read_current(main, PASSWORD)
    with tempfile.TemporaryDirectory() as tmp:
        altered = Path(tmp) / "altered.db"
        sync.load_payload(version, cipher, altered)
        conn = sqlite3.connect(altered)
        try:
            conn.execute("UPDATE cloud_sync_test SET text='conflicting version' WHERE id=1")
            conn.commit()
        finally:
            conn.close()
        logical, schema = sync.fingerprint(altered)
        payload = altered.read_bytes()
        meta = {**version["meta"], "id": uuid.uuid4().hex, "hash": logical, "schema": schema,
                "payload": hashlib.sha256(payload).hexdigest(),
                "created": dt.datetime.now(dt.timezone.utc).isoformat()}
        conflict.write_bytes(sync._encode(cipher, salt, meta, payload))

    main_before, conflict_before = main.read_bytes(), conflict.read_bytes()
    with pytest.raises(sync.SyncError, match="cloud_sync_test"):
        exchange(a, folder)
    assert main.read_bytes() == main_before
    assert conflict.read_bytes() == conflict_before
    assert get(a)[0] == "main version"
