"""Тесты сервера. Запуск из корня проекта:  python -m pytest backend/tests -q"""
from __future__ import annotations

import json
import math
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
    assert {"nodes", "edges", "checks", "metric_values", "journal", "reviews", "change_log", "settings", "thought_links"} <= tables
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
                              node(2, deadline="2027-05-01", criterion="10 км", startValue=3, targetValue=10, pos={"x": 10.5, "y": -3},
                                   deadlineHistory=[{"id": "h1", "changedAt": 1, "changedOn": "2026-11-09",
                                                    "from": "2027-04-01", "to": "2027-05-01",
                                                    "reason": "Недооценил объём работы"}]),
                              node(3, "metric", unit="км", agg="last"), node(4, "habit", schedule={"mode": "days", "days": [1, 3]})]},
        "edges": {"upsert": [{"id": "e1", "source": "n2", "target": "n1", "type": "part", "weight": 1},
                              {"id": "e2", "source": "n3", "target": "n2", "type": "measures", "weight": 1},
                              {"id": "e3", "source": "n4", "target": "n2", "type": "influences", "weight": -0.4, "comment": "мешает"}]},
        "checks": {"upsert": {"2026-11-09|n4": {"result": "done", "t": 1}}},
        "metricValues": {"upsert": [["n3", "2026-11-09", 5.2]]},
        "journal": {"upsert": {"2026-11-09": {"text": "Пробежал 5,2 км", "t": 1}}},
        "reviews": {"upsert": {"2026-11-09": {"wins": "много"}}},
        "settings": {"theme": "dark", "wipLimit": 5, "assistantPrompts": [{"id": "p1", "text": "Проверь противоречия в целях"}]},
        "log": [{"t": 1, "label": "первое"}, {"t": 2, "label": "второе", "ids": ["n2"], "origin": "ai"}],
    }
    r = client.post("/api/sync", json=ops)
    assert r.status_code == 200, r.text
    s = client.get("/api/state").json()
    n2 = next(n for n in s["nodes"] if n["id"] == "n2")
    assert n2["deadline"] == "2027-05-01" and n2["targetValue"] == 10 and n2["pos"] == {"x": 10.5, "y": -3}
    assert n2["deadlineHistory"] == [{"id": "h1", "changedAt": 1, "changedOn": "2026-11-09",
                                      "from": "2027-04-01", "to": "2027-05-01",
                                      "reason": "Недооценил объём работы"}]
    assert next(n for n in s["nodes"] if n["id"] == "n1")["color"] == "#2f9e6b"
    assert s["settings"]["assistantPrompts"] == [{"id": "p1", "text": "Проверь противоречия в целях"}]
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
    data["data"]["core"]["edges"].append({"id": "broken", "source": "n_10", "target": "missing", "type": "influences", "weight": 0.5})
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


# ------------------------------------------------------------- доменная целостность графа

def test_sync_rejects_invalid_part_types_and_cycles(client):
    client.post("/api/sync", json={"nodes": {"upsert": [node(1), node(2, "action"), node(3)]}})
    # Недопустимый тип целевого узла должен отклоняться отдельно от проверки циклов.
    invalid = client.post("/api/sync", json={"edges": {"upsert": [
        {"id": "bad", "source": "n1", "target": "n2", "type": "part", "weight": 1},
    ]}})
    assert invalid.status_code == 400 and "только к цели или сфере" in invalid.json()["error"]
    # Два допустимых направления между целями образуют цикл и должны быть отклонены.
    r = client.post("/api/sync", json={"edges": {"upsert": [
        {"id": "e1", "source": "n1", "target": "n3", "type": "part", "weight": 1},
        {"id": "e2", "source": "n3", "target": "n1", "type": "part", "weight": 1},
    ]}})
    assert r.status_code == 400 and "цикл" in r.json()["error"]


def test_sync_rejects_multiple_part_parents(client):
    r = client.post("/api/sync", json={
        "nodes": {"upsert": [node(1), node(2), node(3)]},
        "edges": {"upsert": [
            {"id": "e1", "source": "n3", "target": "n1", "type": "part", "weight": 1},
            {"id": "e2", "source": "n3", "target": "n2", "type": "part", "weight": 1},
        ]},
    })
    assert r.status_code == 400 and "только один родитель" in r.json()["error"]


@pytest.mark.parametrize("etype,weight", [
    ("part", 0), ("part", -0.1), ("influences", -1.01), ("influences", 1.01),
    ("influences", float("nan")), ("uses", -1),
])
def test_sync_rejects_invalid_semantic_weights(client, etype, weight):
    client.post("/api/sync", json={"nodes": {"upsert": [
        node(1, "goal"), node(2, "action"), node(3, "resource")
    ]}})
    target = "n1" if etype != "uses" else "n3"
    payload = {"edges": {"upsert": [
        {"id": "e", "source": "n2", "target": target, "type": etype, "weight": weight}
    ]}}
    if isinstance(weight, float) and not math.isfinite(weight):
        # httpx запрещает NaN в параметре json=; отправляем сырой JSON для проверки серверного парсера.
        r = client.post("/api/sync", content=json.dumps(payload, allow_nan=True),
                        headers={"content-type": "application/json"})
    else:
        r = client.post("/api/sync", json=payload)
    assert r.status_code == 400


def test_sync_rejects_check_for_non_action_or_habit(client):
    client.post("/api/sync", json={"nodes": {"upsert": [node(1, "goal")]}})
    r = client.post("/api/sync", json={"checks": {"upsert": {
        "2026-11-13|n1": {"result": "done"}
    }}})
    assert r.status_code == 400 and "действий и привычек" in r.json()["error"]


def test_sync_rejects_metric_value_for_non_metric(client):
    client.post("/api/sync", json={"nodes": {"upsert": [node(1, "goal")]}})
    r = client.post("/api/sync", json={"metricValues": {"upsert": [["n1", "2026-11-13", 42]]}})
    assert r.status_code == 400 and "типа «метрика»" in r.json()["error"]


def test_sync_rejects_node_type_change_that_invalidates_edges(client):
    client.post("/api/sync", json={"nodes": {"upsert": [
        node(1, "goal"), node(2, "metric")
    ]}, "edges": {"upsert": [
        {"id": "e", "source": "n2", "target": "n1", "type": "measures", "weight": 1}
    ]}})
    r = client.post("/api/sync", json={"nodes": {"upsert": [node(2, "action")]}})
    assert r.status_code == 400 and "«Измеряет» начинается с метрики" in r.json()["error"]
    assert next(n for n in client.get("/api/state").json()["nodes"] if n["id"] == "n2")["type"] == "metric"


def test_sync_validates_final_state_atomically(client):
    r = client.post("/api/sync", json={
        "nodes": {"upsert": [node(1), node(2, "action")]},
        "edges": {"upsert": [
            {"id": "e1", "source": "n2", "target": "n1", "type": "part", "weight": 1},
            {"id": "e2", "source": "n1", "target": "n2", "type": "part", "weight": 1},
        ]},
    })
    assert r.status_code == 400 and client.get("/api/state").json()["nodes"] == []


def test_rest_node_patch_cannot_break_edge_contract(client):
    metric = client.post("/api/nodes", json={"type": "metric", "title": "Метр"}).json()
    goal = client.post("/api/nodes", json={"type": "goal", "title": "Цель"}).json()
    assert client.post("/api/edges", json={"source": metric["id"], "target": goal["id"], "type": "measures"}).status_code == 201
    assert client.patch(f"/api/nodes/{metric['id']}", json={"type": "action"}).status_code == 400


def test_part_weight_positive_and_uses_nonnegative(client):
    client.post("/api/sync", json={"nodes": {"upsert": [
        node(1), node(2, "action"), node(3, "resource")
    ]}})
    for etype, target, weight in [("part", "n1", 0), ("uses", "n3", -0.01)]:
        r = client.post("/api/sync", json={"edges": {"upsert": [
            {"id": f"e-{etype}", "source": "n2", "target": target, "type": etype, "weight": weight}
        ]}})
        assert r.status_code == 400


def test_remote_bind_is_restricted_to_loopback():
    import run as launcher
    assert launcher.is_loopback_host("127.0.0.1")
    assert launcher.is_loopback_host("::1")
    assert launcher.is_loopback_host("localhost")
    assert not launcher.is_loopback_host("0.0.0.0")
    assert not launcher.is_loopback_host("192.168.1.10")


def test_navigation_excludes_removed_module_and_keeps_graph_controls(cfg):
    with TestClient(create_app(cfg)) as c:
        assert c.get("/").status_code == 200
        ui = c.get("/js/ui.js").text
        views = c.get("/js/views.js").text
        assert "Задачи и решения" not in ui
        assert "reasoning-mode" not in ui
        assert "Снять фокус" in views
        assert "Внешние связи" in views
        assert "Оргструктура" in views
        assert c.get("/js/reasoning.js").status_code == 404
        assert c.get("/api/ai/status").status_code == 200
        assert not any("reasoning" in getattr(route, "path", "") for route in c.app.routes)

def test_journal_node_links_roundtrip_and_lifecycle(client, cfg):
    date = "2026-11-09"
    entry = {"text": "Наблюдение", "type": "entry", "tags": ["работа"], "nodeIds": ["n2", "n1", "n1"]}
    assert client.post("/api/sync", json={"nodes": {"upsert": [node(1), node(2)]},
                                          "journal": {"upsert": {date: entry}}}).status_code == 200
    def saved():
        return client.get("/api/state").json()["journal"][date]
    assert saved()["nodeIds"] == ["n1", "n2"]
    assert saved()["text"] == "Наблюдение"
    assert client.post("/api/sync", json={"nodes": {"upsert": [node(1, title="Переименован", archived=True)]}}).status_code == 200
    assert saved()["nodeIds"] == ["n1", "n2"]
    from lifegraph.ai import memory
    with db.reader(cfg) as conn:
        related = memory.journal_entries(conn, date, date)[0]["relatedNodes"]
        assert related[0] == {"id": "n1", "title": "Переименован"}
    exported = client.get("/api/export").json()
    assert client.post("/api/import", json=exported).status_code == 200
    assert saved()["nodeIds"] == ["n1", "n2"]
    assert client.post("/api/sync", json={"nodes": {"delete": ["n1"]}}).status_code == 200
    assert saved()["nodeIds"] == ["n2"]
    assert saved()["text"] == "Наблюдение"
    assert client.post("/api/sync", json={"journal": {"upsert": {date: {**saved(), "nodeIds": []}}}}).status_code == 200
    assert not saved().get("nodeIds")
    assert client.post("/api/sync", json={"journal": {"upsert": {date: {**saved(), "nodeIds": ["n2"]}}}}).status_code == 200
    assert client.post("/api/sync", json={"journal": {"delete": [date]}}).status_code == 200
    with db.reader(cfg) as conn:
        assert conn.execute("SELECT COUNT(*) FROM journal_nodes").fetchone()[0] == 0


def test_journal_links_reject_unknown_nodes_atomically(client):
    date = "2026-11-09"
    assert client.post("/api/sync", json={"journal": {"upsert": {date: {"text": "Старая запись"}}}}).status_code == 200
    for invalid in (["missing"], "n1", [1], None):
        result = client.post("/api/sync", json={"journal": {"upsert": {date: {"text": "Ошибка", "nodeIds": invalid}}}})
        assert result.status_code == 400
        assert client.get("/api/state").json()["journal"][date]["text"] == "Старая запись"


def test_journal_link_migration_preserves_existing_entries(tmp_path, monkeypatch):
    cfg = Config(tmp_path / "legacy")
    migrations = db.available_migrations()
    with monkeypatch.context() as patch:
        patch.setattr(db, "available_migrations", lambda: [(n, p) for n, p in migrations if n <= 4])
        db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute("INSERT INTO journal (date, text, t) VALUES (?, ?, ?)", ("2026-11-09", "Старая запись", 1))
    db.migrate(cfg)
    with db.reader(cfg) as conn:
        assert conn.execute("SELECT text FROM journal").fetchone()[0] == "Старая запись"
        assert conn.execute("SELECT COUNT(*) FROM journal_nodes").fetchone()[0] == 0


def test_life_system_elements_and_noncausal_relations(client):
    date = "2026-11-09"
    a = {"id": "interest", "type": "element", "title": "Интерес к философии", "nature": "intention"}
    b = {"id": "belief", "type": "element", "title": "Убеждение", "nature": "representation"}
    edge = {"id": "relation", "type": "relates", "source": a["id"], "target": b["id"], "weight": 0.4}
    assert client.post("/api/sync", json={"nodes": {"upsert": [a, b]}, "edges": {"upsert": [edge]}, "journal": {"upsert": {date: {"text": "Размышление", "nodeIds": ["interest"]}}}}).status_code == 200
    state = client.get("/api/state").json()
    assert state["nodes"][0]["type"] == "element"
    assert {n["nature"] for n in state["nodes"]} == {"intention", "representation"}
    assert state["edges"][0]["weight"] == 1
    assert state["journal"][date]["nodeIds"] == ["interest"]
    assert client.post("/api/import", json=client.get("/api/export").json()).status_code == 200
    assert len(client.get("/api/state").json()["nodes"]) == 2
    assert client.post("/api/sync", json={"nodes": {"upsert": [{**a, "nature": "invalid"}]}}).status_code == 400
    assert client.get("/api/nodes/interest").json()["nature"] == "intention"


def test_semantic_history_roundtrip_and_validation(client, cfg):
    date = "2026-11-09"
    entry = {"id": "rev1", "date": date, "t": 1000, "before": "Работа прежде всего источник дохода",
             "after": "Работа также возможность развития", "reason": "Новый опыт",
             "source": {"date": date, "text": "Освоил новый способ работы"}}
    n = {"id": "work", "type": "element", "title": "Работа", "desc": entry["after"],
         "semanticHistory": [entry]}
    assert client.post("/api/sync", json={"nodes": {"upsert": [n]},
        "journal": {"upsert": {date: {"text": entry["source"]["text"], "nodeIds": ["work"]}}}}).status_code == 200
    assert client.get("/api/nodes/work").json()["semanticHistory"] == [entry]
    assert client.patch("/api/nodes/work", json={"desc": "Исправлено оформление текста"}).status_code == 200
    assert client.get("/api/nodes/work").json()["semanticHistory"] == [entry]
    assert client.post("/api/sync", json={"journal": {"delete": [date]}}).status_code == 200
    assert client.get("/api/nodes/work").json()["semanticHistory"] == [entry]
    assert client.post("/api/import", json=client.get("/api/export").json()).status_code == 200
    assert client.get("/api/nodes/work").json()["semanticHistory"] == [entry]
    for invalid in (None, {}, [entry, entry], [{**entry, "date": "2026-02-30"}], [{**entry, "after": entry["before"]}], [{**entry, "source": {"date": date}}]):
        assert client.patch("/api/nodes/work", json={"semanticHistory": invalid}).status_code == 400
        assert client.get("/api/nodes/work").json()["semanticHistory"] == [entry]


def test_discoveries_lifecycle(client, cfg):
    date = "2026-11-09"
    n = {"id": "interest", "type": "element", "title": "Интерес"}
    item = {"id": "d1", "date": date, "text": "Новая мысль", "source": "Книга",
            "application": "", "t": 1000, "updated": 1000, "nodeIds": ["interest", "interest"]}
    second = {**item, "id": "d2", "text": "Другая мысль", "nodeIds": []}
    assert client.post("/api/sync", json={"nodes": {"upsert": [n]}, "discoveries": {"upsert": [item, second]}}).status_code == 200
    def saved():
        return {x["id"]: x for x in client.get("/api/state").json()["discoveries"]}
    assert len(saved()) == 2
    assert saved()["d1"]["nodeIds"] == ["interest"]
    assert client.get("/api/state").json()["journal"] == {}
    changed = {**saved()["d1"], "application": "Попробовал применить", "updated": 2000}
    assert client.post("/api/sync", json={"discoveries": {"upsert": [changed]}}).status_code == 200
    assert saved()["d1"]["application"] == changed["application"]
    assert client.patch("/api/nodes/interest", json={"title": "Переименован"}).status_code == 200
    assert saved()["d1"]["nodeIds"] == ["interest"]
    for bad in ({**changed, "text": " "}, {**changed, "date": "2026-02-30"}, {**changed, "nodeIds": ["missing"]}):
        assert client.post("/api/sync", json={"discoveries": {"upsert": [bad]}}).status_code == 400
        assert saved()["d1"]["text"] == "Новая мысль"
    exported = client.get("/api/export").json()
    assert client.post("/api/import", json=exported).status_code == 200
    assert saved()["d1"]["application"] == "Попробовал применить"
    assert client.post("/api/sync", json={"nodes": {"delete": ["interest"]}}).status_code == 200
    assert saved()["d1"]["nodeIds"] == []
    assert saved()["d1"]["text"] == "Новая мысль"
    assert client.post("/api/sync", json={"discoveries": {"delete": ["d1"]}}).status_code == 200
    assert set(saved()) == {"d2"}


def test_inbox_roundtrip_validation_and_independent_journal(client):
    a = {"id": "i1", "text": "Первая свободная мысль", "t": 1000, "updated": 1000}
    b = {"id": "i2", "text": "Вторая мысль", "t": 2000, "updated": 2000}
    assert client.post("/api/sync", json={"inbox": {"upsert": [a,b]}}).status_code == 200
    def saved():
        return client.get("/api/state").json()["inbox"]
    assert saved() == [b,a]
    assert client.get("/api/state").json()["journal"] == {}
    assert client.get("/api/state").json()["discoveries"] == []
    a2 = {**a,"text":"Уточнение","updated":3000}
    assert client.post("/api/sync", json={"inbox":{"upsert":[a2]}}).status_code == 200
    assert saved() == [b,a2]
    for invalid in ({**b,"text":" "},{**b,"t":5000},{**b,"t":1001},{**b,"id":""}):
        assert client.post("/api/sync", json={"inbox":{"delete":["i1"],"upsert":[invalid]}}).status_code == 400
        assert saved() == [b,a2]
    exported=client.get("/api/export").json()
    assert exported["data"]["core"]["inbox"] == [b,a2]
    assert client.post("/api/import",json=exported).status_code == 200
    assert saved() == [b,a2]
    assert client.post("/api/sync",json={"inbox":{"delete":["i1"]}}).status_code == 200
    assert saved()==[b]


def test_inbox_migration_preserves_existing_model(tmp_path, monkeypatch):
    cfg=Config(tmp_path/"legacy")
    migrations=db.available_migrations()
    with monkeypatch.context() as patch:
        patch.setattr(db,"available_migrations",lambda:[(n,p) for n,p in migrations if n<=6])
        db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute("INSERT INTO journal (date,text,t) VALUES (?,?,?)",("2026-11-09","Старая запись",1))
    db.migrate(cfg)
    with db.reader(cfg) as conn:
        assert conn.execute("SELECT text FROM journal").fetchone()[0]=="Старая запись"
        assert conn.execute("SELECT COUNT(*) FROM inbox").fetchone()[0]==0
        assert db.schema_version(conn)==max(n for n,_ in db.available_migrations())


def test_inbox_available_to_assistant_as_unclassified_notes(client,cfg):
    from lifegraph.ai.assistant import Assistant
    item={"id":"i1","text":"Наблюдение о проекте","t":1700000000000,"updated":1700000000000}
    assert client.post("/api/sync",json={"inbox":{"upsert":[item]}}).status_code==200
    with db.reader(cfg) as conn:
        lines=Assistant._inbox_lines(conn,"проект")
    assert len(lines)==1 and "Наблюдение о проекте" in lines[0]


def test_categorized_records_with_node_links(client):
    node={"id":"rec-node","type":"sphere","title":"Работа"}
    a={"id":"r1","text":"Идея","date":"2026-11-09","type":"idea","t":1000,"updated":1000,"nodeIds":["rec-node"]}
    b={"id":"r2","text":"Мысль","date":"2026-11-09","type":"thought","t":2000,"updated":2000}
    assert client.post("/api/sync",json={"nodes":{"upsert":[node]},"inbox":{"upsert":[a,b]}}).status_code==200
    assert client.get("/api/state").json()["inbox"]==[b,a]
    c={**a,"type":"discovery","updated":3000,"nodeIds":[]}
    assert client.post("/api/sync",json={"inbox":{"upsert":[c]}}).status_code==200
    c.pop("nodeIds")
    assert client.get("/api/export").json()["data"]["core"]["inbox"]==[b,c]
    for invalid in ({**b,"type":"wrong"},{**b,"date":"2026-02-31"},{**b,"nodeIds":["missing"]}):
        assert client.post("/api/sync",json={"inbox":{"upsert":[invalid]}}).status_code==400

# ------------------------------------------------------------- полный JSON-бэкап финансов
def test_export_import_roundtrip_includes_complete_finance_ledger(client, cfg):
    # Use one explicit node so this test isolates finance backup/restore behavior.
    node_id = "finance_backup_node"
    synced = client.post("/api/sync", json={
        "nodes": {"upsert": [{
            "id": node_id, "type": "sphere", "title": "Тестовая сфера",
            "created": 1, "updated": 1,
        }]},
    })
    assert synced.status_code == 200, synced.text

    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO finance_accounts "
            "(id,name,opening,archived,revision,opening_verified,account_type) "
            "VALUES (?,?,?,?,?,?,?)",
            ("acc_backup", "Тестовый счёт", 125000, 0, "acc-rev", 1, "bank"),
        )
        conn.execute(
            "INSERT INTO finance_operations "
            "(id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("op_backup", "2026-12-01", "income", 25000, "acc_backup", None,
             "default_salary", "Проверка JSON", node_id, "op-rev", 1),
        )
        conn.execute(
            "INSERT INTO finance_import_rows (id,source,row_number,raw,operation_id,reason) "
            "VALUES (?,?,?,?,?,?)",
            ("imp_backup", "statement.csv", 1, '{"amount":25000}', "op_backup", ""),
        )
        conn.execute(
            "INSERT INTO finance_reconciliations (id,date,amount,included_ids,revision) "
            "VALUES (?,?,?,?,?)",
            ("acc_backup", "2026-12-01", 150000, '["op_backup"]', "rec-rev"),
        )
        conn.execute(
            "INSERT INTO finance_budgets (id,period,category_id,amount,revision) "
            "VALUES (?,?,?,?,?)",
            ("budget_backup", "2026-12", "default_salary", 300000, "budget-rev"),
        )

    exported = client.get("/api/export")
    assert exported.status_code == 200
    payload = exported.json()
    assert payload["formatVersion"] == 1
    assert payload["data"]["modules"]["finance"]["format"] == "lifegraph-finance"
    tables = payload["data"]["modules"]["finance"]["tables"]
    assert {name: len(rows) for name, rows in tables.items()} == {
        "finance_accounts": 1,
        "finance_categories": len(tables["finance_categories"]),
        "finance_operations": 1,
        "finance_import_rows": 1,
        "finance_reconciliations": 1,
        "finance_budgets": 1,
    }
    assert tables["finance_operations"][0]["node_id"] == node_id

    # Import the exported document over itself; every finance table must
    # retain its exact persisted rows and graph references.
    restored = client.post("/api/import", json=payload)
    assert restored.status_code == 200, restored.text
    assert restored.json()["stats"]["finance"] == {
        name: len(rows) for name, rows in tables.items()
    }

    with db.reader(cfg) as conn:
        for table, rows in tables.items():
            actual = [dict(row) for row in conn.execute(
                "SELECT * FROM " + table + " ORDER BY id"
            )]
            assert actual == rows
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_legacy_graph_import_preserves_finance_records_and_restored_node_links(client, cfg):
    node_id = "legacy_finance_link_node"
    synced = client.post("/api/sync", json={
        "nodes": {"upsert": [{
            "id": node_id, "type": "sphere", "title": "Сфера для финансовой связи",
            "created": 1, "updated": 1,
        }]},
    })
    assert synced.status_code == 200, synced.text

    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO finance_accounts "
            "(id,name,opening,archived,revision,opening_verified,account_type) "
            "VALUES (?,?,?,?,?,?,?)",
            ("legacy_acc", "Счёт для проверки", 50000, 0, "legacy-acc-rev", 1, "bank"),
        )
        conn.execute(
            "INSERT INTO finance_operations "
            "(id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("legacy_op", "2026-12-01", "income", 10000, "legacy_acc", None,
             "default_salary", "Сохранить связь", node_id, "legacy-op-rev", 1),
        )

    # Simulate a graph-only JSON backup created before finance was added to export.
    current_export = client.get("/api/export").json()
    legacy_payload = {
        **current_export["data"]["core"],
        "format": "lifegraph",
        "schemaVersion": 1,
    }

    restored = client.post("/api/import", json=legacy_payload)
    assert restored.status_code == 200, restored.text

    with db.reader(cfg) as conn:
        operation = conn.execute(
            "SELECT id, account_id, amount, node_id FROM finance_operations WHERE id=?",
            ("legacy_op",),
        ).fetchone()
        assert tuple(operation) == ("legacy_op", "legacy_acc", 10000, node_id)
        assert conn.execute(
            "SELECT 1 FROM finance_accounts WHERE id=?", ("legacy_acc",)
        ).fetchone() is not None
        assert conn.execute(
            "SELECT 1 FROM nodes WHERE id=?", (node_id,)
        ).fetchone() is not None
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert restored.json()["stats"]["financeNodeLinksRestored"] == 1


def test_invalid_finance_json_import_rolls_back_graph_replacement(client, cfg):
    original = client.post("/api/nodes", json={"type": "goal", "title": "Сохранить при ошибке"}).json()
    payload = {
        "nodes": [{"id": "replacement", "type": "goal", "title": "Не должно сохраниться"}],
        "edges": [],
        "finance": {"format": "lifegraph-finance", "version": 999, "tables": {}},
    }
    response = client.post("/api/import", json=payload)
    assert response.status_code == 400
    state = client.get("/api/state").json()
    assert any(node["id"] == original["id"] for node in state["nodes"])
    assert not any(node["id"] == "replacement" for node in state["nodes"])
