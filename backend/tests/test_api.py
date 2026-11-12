"""Тесты сервера. Запуск из корня проекта:  python -m pytest backend/tests -q"""
from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient  # noqa: E402

from lifegraph import db  # noqa: E402
from lifegraph.app import create_app  # noqa: E402
from lifegraph.config import Config  # noqa: E402
from lifegraph.stress import make_graph  # noqa: E402


@pytest.fixture()
def cfg(tmp_path):
    return Config(tmp_path / "data")


@pytest.fixture()
def client(cfg, tmp_path):
    app = create_app(cfg, static_dir=tmp_path / "no-frontend")
    with TestClient(app) as c:
        yield c


def node(i, type_="goal", **kw):
    return {"id": f"n{i}", "type": type_, "title": f"Узел {i}", "status": "active", "importance": 3, **kw}


# ------------------------------------------------------------- база и миграции
def test_migrations_create_schema(client, cfg):
    conn = sqlite3.connect(cfg.db_path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"nodes", "edges", "checks", "metric_values", "journal", "reviews", "change_log", "settings"} <= tables
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.available_migrations())
    conn.close()


def test_migrate_is_idempotent(cfg):
    assert db.migrate(cfg)          # первый раз применяет
    assert db.migrate(cfg) == []    # второй раз — ничего


def test_health_and_info(client):
    assert client.get("/api/health").json()["app"] == "LifeGraph"
    info = client.get("/api/info").json()
    assert info["counts"]["nodes"] == 0 and info["schema"] >= 1


# ------------------------------------------------------------- синхронизация
def test_sync_roundtrip_all_entities(client):
    ops = {
        "nodes": {"upsert": [node(1, "sphere", status=None, color="#2f9e6b", share=30),
                              node(2, deadline="2027-05-01", criterion="10 км", startValue=3, targetValue=10, pos={"x": 10.5, "y": -3}),
                              node(3, "metric", unit="км", agg="last"), node(4, "habit", schedule={"mode": "days", "days": [1, 3]})]},
        "edges": {"upsert": [{"id": "e1", "source": "n2", "target": "n1", "type": "part", "weight": 1},
                              {"id": "e2", "source": "n3", "target": "n2", "type": "measures", "weight": 1},
                              {"id": "e3", "source": "n4", "target": "n2", "type": "influences", "weight": -0.4, "comment": "мешает"}]},
        "checks": {"upsert": {"2026-11-09|n4": {"result": "done", "t": 1}}},
        "metricValues": {"upsert": [["n3", "2026-11-09", 5.2]]},
        "journal": {"upsert": {"2026-11-09": {"text": "Пробежал 5,2 км", "t": 1}}},
        "reviews": {"upsert": {"2026-11-09": {"wins": "много"}}},
        "settings": {"theme": "dark", "wipLimit": 5},
        "log": [{"t": 1, "label": "первое"}, {"t": 2, "label": "второе", "ids": ["n2"], "origin": "ai"}],
    }
    r = client.post("/api/sync", json=ops)
    assert r.status_code == 200, r.text
    s = client.get("/api/state").json()
    n2 = next(n for n in s["nodes"] if n["id"] == "n2")
    assert n2["deadline"] == "2027-05-01" and n2["targetValue"] == 10 and n2["pos"] == {"x": 10.5, "y": -3}
    assert next(n for n in s["nodes"] if n["id"] == "n1")["color"] == "#2f9e6b"
    assert next(n for n in s["nodes"] if n["id"] == "n4")["schedule"]["days"] == [1, 3]
    assert {e["id"] for e in s["edges"]} == {"e1", "e2", "e3"}
    assert next(e for e in s["edges"] if e["id"] == "e3")["comment"] == "мешает"
    assert s["checks"] == {"2026-11-09|n4": {"result": "done", "t": 1}}
    assert s["metricValues"] == {"n3": {"2026-11-09": 5.2}}
    assert s["journal"]["2026-11-09"]["text"] == "Пробежал 5,2 км"
    assert s["settings"]["theme"] == "dark"
    assert [l["label"] for l in s["log"]] == ["второе", "первое"]   # новые сверху
    assert s["log"][0]["origin"] == "ai"


def test_sync_deletes_and_cascade(client):
    client.post("/api/sync", json={"nodes": {"upsert": [node(1), node(2, "habit")]},
                                   "edges": {"upsert": [{"id": "e1", "source": "n2", "target": "n1", "type": "part", "weight": 1}]},
                                   "checks": {"upsert": {"2026-11-01|n2": {"result": "done"}}}})
    r = client.post("/api/sync", json={"nodes": {"delete": ["n2"]}})
    assert r.status_code == 200
    s = client.get("/api/state").json()
    assert [n["id"] for n in s["nodes"]] == ["n1"] and s["edges"] == [] and s["checks"] == {}


def test_node_update_keeps_edges(client):
    """Обновление узла не должно удалять его связи (ON CONFLICT DO UPDATE, а не REPLACE)."""
    client.post("/api/sync", json={"nodes": {"upsert": [node(1), node(2, "habit")]},
                                   "edges": {"upsert": [{"id": "e1", "source": "n2", "target": "n1", "type": "part", "weight": 1}]}})
    client.post("/api/sync", json={"nodes": {"upsert": [node(1, title="Новое имя")]}})
    s = client.get("/api/state").json()
    assert len(s["edges"]) == 1 and next(n for n in s["nodes"] if n["id"] == "n1")["title"] == "Новое имя"


def test_sync_is_atomic_on_error(client):
    client.post("/api/sync", json={"nodes": {"upsert": [node(1)]}})
    bad = {"nodes": {"upsert": [node(2)]}, "edges": {"upsert": [{"id": "e1", "source": "n2", "target": "nX", "type": "part"}]}}
    r = client.post("/api/sync", json=bad)
    assert r.status_code == 400 and "не найден" in r.json()["error"]
    assert [n["id"] for n in client.get("/api/state").json()["nodes"]] == ["n1"]   # n2 не сохранился


@pytest.mark.parametrize("payload, text", [
    ({"nodes": {"upsert": [{"id": "x", "type": "unicorn", "title": "a"}]}}, "тип узла"),
    ({"nodes": {"upsert": [{"id": "x", "type": "goal", "title": "  "}]}}, "пустое название"),
    ({"nodes": {"upsert": [{"id": "x", "type": "goal", "title": "a", "importance": 9}]}}, "Важность"),
    ({"checks": {"upsert": {"2026-01-01|nope": {"result": "done"}}}}, "несуществующий"),
])
def test_sync_validation(client, payload, text):
    r = client.post("/api/sync", json=payload)
    assert r.status_code == 400 and text in r.json()["error"]


def test_influence_weight_range(client):
    client.post("/api/sync", json={"nodes": {"upsert": [node(1), node(2, "skill")]}})
    r = client.post("/api/sync", json={"edges": {"upsert": [{"id": "e", "source": "n2", "target": "n1", "type": "influences", "weight": 3}]}})
    assert r.status_code == 400


# ------------------------------------------------------------- REST
def test_rest_nodes_and_edge_rules(client):
    a = client.post("/api/nodes", json={"type": "sphere", "title": "Здоровье"}).json()
    g1 = client.post("/api/nodes", json={"type": "goal", "title": "10 км"}).json()
    g2 = client.post("/api/nodes", json={"type": "goal", "title": "5 км"}).json()
    assert client.get(f"/api/nodes/{g1['id']}").json()["status"] == "active"
    assert client.post("/api/edges", json={"source": g1["id"], "target": a["id"], "type": "part"}).status_code == 201
    assert client.post("/api/edges", json={"source": g2["id"], "target": g1["id"], "type": "part"}).status_code == 201
    r = client.post("/api/edges", json={"source": g1["id"], "target": g2["id"], "type": "part"})   # цикл
    assert r.status_code == 400 and "цикл" in r.json()["error"]
    r = client.post("/api/edges", json={"source": a["id"], "target": g1["id"], "type": "part"})
    assert r.status_code == 400
    r = client.post("/api/edges", json={"source": g1["id"], "target": a["id"], "type": "influences"})
    assert r.status_code == 400 and "сферы" in r.json()["error"]
    p = client.patch(f"/api/nodes/{g1['id']}", json={"title": "Пробежать 10 км", "deadline": "2027-04-01"}).json()
    assert p["title"] == "Пробежать 10 км" and p["deadline"] == "2027-04-01"
    assert client.delete(f"/api/nodes/{g2['id']}").json()["ok"]
    assert client.get(f"/api/nodes/{g2['id']}").json()["archived"] is True
    assert len(client.get("/api/nodes").json()) == 2                       # архив по умолчанию скрыт
    assert client.delete(f"/api/nodes/{g2['id']}?hard=1").status_code == 200
    assert client.get(f"/api/nodes/{g2['id']}").status_code == 404
    log = client.get("/api/state").json()["log"]
    assert any("API" in l["label"] for l in log)


def test_part_has_single_parent(client):
    s1 = client.post("/api/nodes", json={"type": "sphere", "title": "A"}).json()
    s2 = client.post("/api/nodes", json={"type": "sphere", "title": "B"}).json()
    g = client.post("/api/nodes", json={"type": "goal", "title": "G"}).json()
    client.post("/api/edges", json={"source": g["id"], "target": s1["id"], "type": "part"})
    client.post("/api/edges", json={"source": g["id"], "target": s2["id"], "type": "part"})
    parts = [e for e in client.get("/api/edges").json() if e["type"] == "part"]
    assert len(parts) == 1 and parts[0]["target"] == s2["id"]


# ------------------------------------------------------------- импорт, экспорт, бэкапы
def test_export_import_roundtrip(client, cfg):
    g = make_graph(60)
    client.post("/api/sync", json={"nodes": {"upsert": g["nodes"]}, "edges": {"upsert": g["edges"]},
                                   "journal": {"upsert": {"2026-11-01": {"text": "т"}}}})
    exported = client.get("/api/export")
    assert "attachment" in exported.headers["content-disposition"]
    data = exported.json()
    data["edges"].append({"id": "broken", "source": "n_10", "target": "missing", "type": "influences", "weight": 0.5})
    r = client.post("/api/import", json=data)
    assert r.status_code == 200 and r.json()["stats"]["skippedEdges"] == 1
    s = client.get("/api/state").json()
    assert len(s["nodes"]) == 60 and len(s["edges"]) == len(g["edges"]) and s["journal"]
    assert any("before-import" in b["name"] for b in db.list_backups(cfg))


def test_backup_and_prune(client, cfg):
    cfg.backups_keep = 3
    for _ in range(5):
        assert client.post("/api/backup").status_code == 200
        time.sleep(1.05)  # имя файла содержит секунды
    assert len(db.list_backups(cfg)) == 3


def test_api_errors_are_json(client):
    r = client.get("/api/nodes/unknown")
    assert r.status_code == 404 and r.json() == {"ok": False, "error": "Узел не найден"}
    r = client.post("/api/sync", content=b"not json", headers={"content-type": "application/json"})
    assert r.status_code == 400


# ------------------------------------------------------------- критерий приёмки этапа 0
def test_stress_2000_nodes_via_api(client):
    g = make_graph(2000)
    t0 = time.perf_counter()
    r = client.post("/api/sync", json={"nodes": {"upsert": g["nodes"]}, "edges": {"upsert": g["edges"]}})
    t1 = time.perf_counter()
    assert r.status_code == 200, r.text
    s = client.get("/api/state").json()
    t2 = time.perf_counter()
    assert len(s["nodes"]) == 2000 and len(s["edges"]) == len(g["edges"])
    gr = client.get("/api/graph").json()
    assert len(gr["nodes"]) == 2000
    print(f"\n  запись 2000 узлов / {len(g['edges'])} связей: {(t1 - t0) * 1000:.0f} мс; чтение: {(t2 - t1) * 1000:.0f} мс")
    assert t1 - t0 < 10 and t2 - t1 < 5
