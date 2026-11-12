"""Синтетический граф для проверки производительности (критерий приёмки этапа 0).

    python -m lifegraph.stress            # 2000 узлов во временной базе
    python -m lifegraph.stress 5000
Запускать из папки backend при активированном окружении .venv.
"""
from __future__ import annotations

import random
import sys
import tempfile
import time
from pathlib import Path

from .catalog import NODE_TYPES

TYPES = ["action", "habit", "skill", "metric", "barrier", "resource"]


def make_graph(n: int = 2000, seed: int = 7) -> dict:
    rnd = random.Random(seed)
    t = int(time.time() * 1000)
    nodes, edges = [], []
    spheres = [f"sp_{i}" for i in range(8)]
    for i, sid in enumerate(spheres):
        nodes.append({"id": sid, "type": "sphere", "title": f"Сфера {i + 1}", "created": t, "updated": t})
    goals: list[str] = []
    for i in range(8, n):
        is_goal = i < 8 + n * 0.18
        typ = "goal" if is_goal else rnd.choice(TYPES)
        nid = f"n_{i}"
        nodes.append({"id": nid, "type": typ, "title": f"{NODE_TYPES[typ]} {i}", "importance": rnd.randint(1, 5),
                      "status": "active", "created": t, "updated": t})
        if is_goal:
            parent = rnd.choice(goals) if goals and rnd.random() < 0.6 else rnd.choice(spheres)
            edges.append({"id": f"e_p{i}", "source": nid, "target": parent, "type": "part", "weight": 1})
            goals.append(nid)
        elif typ in ("action", "habit"):
            edges.append({"id": f"e_p{i}", "source": nid, "target": rnd.choice(goals), "type": "part", "weight": 1})
        elif typ == "metric":
            edges.append({"id": f"e_m{i}", "source": nid, "target": rnd.choice(goals), "type": "measures", "weight": 1})
        else:
            edges.append({"id": f"e_i{i}", "source": nid, "target": rnd.choice(goals), "type": "influences",
                          "weight": -0.5 if typ == "barrier" else 0.5})
    ids = [x["id"] for x in nodes if x["type"] != "sphere"]
    for k in range(int(n * 0.8)):
        a, b = rnd.choice(ids), rnd.choice(ids)
        if a != b:
            edges.append({"id": f"e_x{k}", "source": a, "target": b, "type": "influences", "weight": round(rnd.uniform(-0.4, 1.0), 1) or 0.1})
    return {"nodes": nodes, "edges": edges}


def main() -> None:
    from starlette.testclient import TestClient

    from .app import create_app
    from .config import Config

    n = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(Config(Path(tmp)), static_dir=Path(tmp) / "none")
        with TestClient(app) as c:
            g = make_graph(n)
            t0 = time.perf_counter()
            r = c.post("/api/sync", json={"nodes": {"upsert": g["nodes"]}, "edges": {"upsert": g["edges"]}})
            t1 = time.perf_counter()
            r.raise_for_status()
            s = c.get("/api/state").json()
            t2 = time.perf_counter()
            gr = c.get("/api/graph").json()
            t3 = time.perf_counter()
        print(f"Узлов: {len(s['nodes'])}, связей: {len(s['edges'])}")
        print(f"Запись через API:          {(t1 - t0) * 1000:7.0f} мс")
        print(f"Чтение /api/state:          {(t2 - t1) * 1000:7.0f} мс")
        print(f"Чтение /api/graph:          {(t3 - t2) * 1000:7.0f} мс  ({len(gr['nodes'])} узлов)")


if __name__ == "__main__":
    main()
