"""Structural and import validation for the synthetic one-month demo dataset."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import db, repo  # noqa: E402
from lifegraph.config import Config  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "data" / "demo" / "lifegraph-month-demo.json"


def test_month_demo_fixture_imports_into_isolated_database(tmp_path):
    state = json.loads(FIXTURE.read_text(encoding="utf-8"))
    cfg = Config(tmp_path / "demo-data")
    db.migrate(cfg)

    with db.session(cfg) as conn:
        stats = repo.replace_all(conn, state)
        counts = repo.counts(conn)
        loaded = repo.load_state(conn)

    assert stats["skippedEdges"] == 0
    assert counts == {
        "nodes": 59,
        "archived": 0,
        "edges": 63,
        "checks": 107,
        "metricValues": 240,
        "journal": 16,
        "log": 0,
        "thoughtLinks": 0,
        "thoughtFields": 0,
    }
    assert Counter(n["type"] for n in loaded["nodes"]) == {
        "sphere": 9,
        "goal": 10,
        "habit": 7,
        "skill": 6,
        "metric": 8,
        "barrier": 5,
        "resource": 4,
        "action": 10,
    }
    assert len(loaded["edges"]) == 63
    assert len(loaded["journal"]) == 16
    assert all("тестовые-данные" in item.get("tags", []) for item in loaded["journal"].values())
    assert all(n.get("desc") for n in loaded["nodes"])
    assert state["demoInfo"]["period"] == {"from": "2026-10-15", "to": "2026-11-13"}
    assert cfg.db_path.exists()


def test_month_demo_keeps_confirmed_context_separate_from_synthetic_assumptions():
    state = json.loads(FIXTURE.read_text(encoding="utf-8"))
    by_id = {n["id"]: n for n in state["nodes"]}

    assert "ПОДТВЕРЖДЁННЫЙ КОНТЕКСТ" in by_id["sp_work"]["desc"]
    assert "ПОДТВЕРЖДЁННЫЙ КОНТЕКСТ" in by_id["sp_lifegraph"]["desc"]
    assert "ПОДТВЕРЖДЁННЫЙ ИНТЕРЕС" in by_id["sp_learning"]["desc"]
    assert "ЗАГОТОВКА" in by_id["sp_relations"]["desc"]
    assert "ЗАГОТОВКА" in by_id["sp_finance"]["desc"]
    assert not any(any(word in n["title"].lower() for word in ("доход", "зарплата", "кредит", "ипотека")) for n in state["nodes"])
    assert all("тестовые-данные" in n.get("tags", []) for n in state["nodes"])
