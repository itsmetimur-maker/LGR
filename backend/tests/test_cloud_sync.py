"""Regression tests for encrypted snapshots over a CAS provider."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import cloud_sync as sync, db
from lifegraph.config import Config
from test_provider_exchange import MemoryRevisionProvider

PASSWORD = "test-password-for-cloud-sync"


@pytest.fixture
def pair(tmp_path):
    a, b = Config(tmp_path / "home"), Config(tmp_path / "work")
    provider = MemoryRevisionProvider()
    db.migrate(a)
    b.ensure()
    return a, b, provider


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
        return sync.synchronize_with_provider(cfg, folder, PASSWORD, cfg.data_dir.name, **kwargs)


def test_sequential_exchange_and_device_settings(pair):
    a, b, folder = pair
    put(a, "home first")
    (a.data_dir / "device.json").write_text('{"ai":{"mode":"on"}}')
    (b.data_dir / "device.json").write_text('{"ai":{"mode":"off"}}')
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    assert get(b) == ("home first", b"\x00\xff")
    assert '"off"' in (b.data_dir / "device.json").read_text()
    initial_publication = folder.body
    put(b, "work next")
    exchange(b, folder)
    assert folder.body != initial_publication
    exchange(a, folder)
    assert get(a) == get(b) == ("work next", b"\x00\xff")
    first_publication = folder.body
    exchange(a, folder)
    assert folder.body == first_publication
    assert list((a.data_dir / "sync-recovery").glob("*.db"))
    data = folder.body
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


def test_unmergeable_edits_preserve_local_and_cloud_databases(pair):
    a,b,folder=pair
    put(a,"base")
    exchange(a,folder,initialize=True)
    exchange(b,folder)
    put(a,"home change")
    put(b,"work change")
    exchange(a,folder)
    before = folder.body
    with pytest.raises(sync.SyncError,match="вне записей"):
        exchange(b,folder)
    assert get(a)[0]=="home change" and get(b)[0]=="work change"
    assert folder.body == before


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
            "INSERT INTO nodes (id, type, title) VALUES ('local-a', 'goal', 'Локальная цель')"
        )
        conn.execute(
            "INSERT INTO nodes (id, type, title) VALUES ('local-b', 'sphere', 'Локальная сфера')"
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


def _thought_merge_triplet(tmp_path):
    from lifegraph import repo

    seed = Config(tmp_path / "thought-seed")
    db.migrate(seed)
    thought_id = "thought-sync-1"
    with db.session(seed) as conn:
        repo.apply_sync(conn, {
            "inbox": {"upsert": [
                {
                    "id": thought_id,
                    "text": "Исходная мысль для проверки синхронизации веток",
                    "type": "thought",
                    "t": 1000,
                    "updated": 1000,
                },
                {
                    "id": "thought-sync-2",
                    "text": "Вторая мысль для межтематической связи",
                    "type": "thought",
                    "t": 1100,
                    "updated": 1100,
                },
            ]},
            "thoughtBranches": {"upsert": [{
                "id": "branch-root",
                "thoughtId": thought_id,
                "parentBranchId": None,
                "forkEventId": None,
                "title": "Основная линия",
                "status": "active",
                "created": 1000,
                "updated": 1000,
            }]},
            "thoughtEvents": {"upsert": [
                {
                    "id": "event-origin",
                    "thoughtId": thought_id,
                    "branchId": "branch-root",
                    "parentEventId": None,
                    "kind": "origin",
                    "title": "Исходная мысль",
                    "text": "Начальное наблюдение",
                    "author": "user",
                    "sourceBranchId": None,
                    "sourceEventId": None,
                    "created": 1000,
                    "updated": 1000,
                },
                {
                    "id": "event-conclusion",
                    "thoughtId": thought_id,
                    "branchId": "branch-root",
                    "parentEventId": "event-origin",
                    "kind": "conclusion",
                    "title": "Промежуточный вывод",
                    "text": "Есть два направления проверки",
                    "author": "user",
                    "sourceBranchId": None,
                    "sourceEventId": None,
                    "created": 2000,
                    "updated": 2000,
                },
            ]},
        })
    paths = [tmp_path / name for name in (
        "thought-base.db", "thought-local.db", "thought-cloud.db"
    )]
    for path in paths:
        sync.snapshot(seed.db_path, path)
    return paths, thought_id


def _add_thought_branch(path, thought_id, branch_id, event_id, title, thesis):
    from lifegraph import repo

    branch = {
        "id": branch_id,
        "thoughtId": thought_id,
        "parentBranchId": "branch-root",
        "forkEventId": "event-conclusion",
        "title": title,
        "status": "active",
        "created": 3000,
        "updated": 3000,
    }
    event = {
        "id": event_id,
        "thoughtId": thought_id,
        "branchId": branch_id,
        "parentEventId": "event-conclusion",
        "kind": "hypothesis",
        "title": title,
        "text": thesis,
        "author": "user",
        "sourceBranchId": None,
        "sourceEventId": None,
        "created": 4000,
        "updated": 4000,
    }
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        repo.apply_sync(conn, {
            "thoughtBranches": {"upsert": [branch]},
            "thoughtEvents": {"upsert": [event]},
        })


def _add_thought_link(path, link_id, kind, note):
    from lifegraph import repo

    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        repo.apply_sync(conn, {"thoughtLinks": {"upsert": [{
            "id": link_id,
            "sourceThoughtId": "thought-sync-1",
            "targetThoughtId": "thought-sync-2",
            "kind": kind,
            "note": note,
            "created": 5000,
            "updated": 5000,
        }]}})


def test_snapshot_three_way_merge_combines_independent_thought_links(tmp_path):
    from lifegraph import repo, single_sync

    (base, local, incoming), _ = _thought_merge_triplet(tmp_path)
    _add_thought_link(local, "link-local", "associates", "Общая тема на домашнем ПК")
    _add_thought_link(incoming, "link-cloud", "explains", "Объясняющая связь на рабочем ПК")

    output = tmp_path / "thought-links-merged.db"
    single_sync.merge(base, local, incoming, output)

    with sqlite3.connect(output) as conn:
        conn.row_factory = sqlite3.Row
        links = repo.list_thought_links(conn)
        repo.validate_thought_links(conn)

    assert {item["id"] for item in links} == {"link-local", "link-cloud"}
    assert {item["kind"] for item in links} == {"associates", "explains"}


def test_snapshot_three_way_merge_combines_independent_thought_branches(tmp_path):
    from lifegraph import repo, single_sync

    (base, local, incoming), thought_id = _thought_merge_triplet(tmp_path)
    _add_thought_branch(
        local, thought_id, "branch-local", "event-local",
        "Проверка поведения", "Проверю влияние внешних отвлечений",
    )
    _add_thought_branch(
        incoming, thought_id, "branch-cloud", "event-cloud",
        "Проверка условий", "Проверю влияние неясных границ этапа",
    )

    output = tmp_path / "thought-merged.db"
    single_sync.merge(base, local, incoming, output)

    with sqlite3.connect(output) as conn:
        conn.row_factory = sqlite3.Row
        branches = repo.list_thought_branches(conn)
        events = repo.list_thought_events(conn)
        repo.validate_thought_development(conn)
    assert {x["id"] for x in branches} == {
        "branch-root", "branch-local", "branch-cloud"
    }
    assert {x["id"] for x in events} == {
        "event-origin", "event-conclusion", "event-local", "event-cloud"
    }


def test_snapshot_merge_rejects_parallel_continuations_in_same_thought_branch(tmp_path):
    from lifegraph import repo, single_sync

    (base, local, incoming), thought_id = _thought_merge_triplet(tmp_path)
    for path, event_id, title in (
        (local, "event-local-next", "Вывод на домашнем ПК"),
        (incoming, "event-cloud-next", "Вывод на рабочем ПК"),
    ):
        with sqlite3.connect(path) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            repo.apply_sync(conn, {"thoughtEvents": {"upsert": [{
                "id": event_id,
                "thoughtId": thought_id,
                "branchId": "branch-root",
                "parentEventId": "event-conclusion",
                "kind": "hypothesis",
                "title": title,
                "text": "Два одновременных продолжения одной ветки",
                "author": "user",
                "sourceBranchId": None,
                "sourceEventId": None,
                "created": 5000,
                "updated": 5000,
            }]}})

    output = tmp_path / "thought-conflict.db"
    with pytest.raises(sync.SyncError, match="продолжили одну ветку"):
        single_sync.merge(base, local, incoming, output)
    assert not output.exists()


def test_same_day_records_merge_both_directions(pair):
    from lifegraph import repo, single_sync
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
    assert folder.body is not None


def test_snapshot_sync_is_independent_of_cloned_incremental_device_id(pair):
    from lifegraph import repo

    a, b, folder = pair
    with db.session(a) as conn:
        repo.apply_sync(conn, {"nodes": {"upsert": [
            {"id": "shared-work", "type": "sphere", "title": "Работа"}
        ]}})
    exchange(a, folder, initialize=True)
    exchange(b, folder)

    # Reproduce two copied databases that retained the same old journal actor.
    with db.reader(a) as conn:
        actor = conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='device_id'"
        ).fetchone()[0]
    with db.session(b) as conn:
        conn.execute(
            "UPDATE sync_local_meta SET value=? WHERE key='device_id'",
            (actor,),
        )
    with db.reader(b) as conn:
        assert conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='device_id'"
        ).fetchone()[0] == actor

    def add_note(cfg, ident, value):
        with db.session(cfg) as conn:
            repo.apply_sync(conn, {"inbox": {"upsert": [{
                "id": ident, "text": value, "date": "2026-12-11",
                "type": "thought", "t": 1700000000000,
                "updated": 1700000000000, "nodeIds": ["shared-work"],
            }]}})

    add_note(a, "duplicate-actor-a", "Запись с первого ПК")
    add_note(b, "duplicate-actor-b", "Запись со второго ПК")
    exchange(a, folder)
    exchange(b, folder)
    exchange(a, folder)

    for cfg in (a, b):
        with db.reader(cfg) as conn:
            texts = {item["text"] for item in repo.list_inbox(conn)}
        assert texts == {"Запись с первого ПК", "Запись со второго ПК"}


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
        sync.synchronize_with_provider(b, folder, "different-password", "work")
    assert get(b)[0] == "base"
    folder.body = folder.body[:-32]
    with pytest.raises(sync.SyncError, match="повреждён"):
        exchange(b, folder)
    assert get(b)[0] == "base"


def test_local_lock_prevents_exchange_while_running(pair):
    a, _, _ = pair
    with sync.local_lock(a):
        with pytest.raises(sync.SyncError, match="База используется"):
            with sync.local_lock(a):
                pass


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
    from lifegraph import single_sync
    a, b, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    exchange(b, folder)
    put(a, "next")
    real_atomic_json = sync.atomic_json

    def fail_snapshot_baseline(path, data):
        if Path(path) == sync.provider_snapshot_baseline_path(a, folder.provider_id):
            raise OSError("simulated interrupted snapshot baseline update")
        return real_atomic_json(path, data)

    monkeypatch.setattr(sync, "atomic_json", fail_snapshot_baseline)
    with pytest.raises(OSError):
        exchange(a, folder)
    monkeypatch.setattr(sync, "atomic_json", real_atomic_json)
    exchange(a, folder)
    assert folder.body is not None
    exchange(b, folder)
    assert get(b)[0] == "next"


def test_local_status_records_api_exchange_without_exposing_password(pair):
    a, _, folder = pair
    put(a, "base")
    exchange(a, folder, initialize=True)
    checkpoint = sync.provider_snapshot_baseline_path(a, folder.provider_id)
    state = sync.read_json(checkpoint)
    assert state["id"] and sync.read_json(sync.status_path(a))["outcome"] == "ok"
    with pytest.raises(sync.SyncError, match="Неверный пароль"):
        sync.synchronize_with_provider(a, folder, "different-password", "home")
    assert sync.read_json(sync.status_path(a))["outcome"] == "error"
    assert sync.read_json(checkpoint) == state
    assert "different-password" not in sync.status_path(a).read_text(encoding="utf-8")


