"""Read-only audit: deterministic data preparation, one compact non-thinking LLM pass."""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict
from .. import db, repo
from .assistant import TYPE_RU

HEADINGS = (
    "Полнота модели", "Согласованность", "Результативность", "Динамика",
    "Системные противоречия", "Пробелы", "Пять наиболее важных наблюдений",
)


def _collect(ai, days: int) -> tuple[str, dt.date, dt.date]:
    """Calculate inventory and time-series facts in Python; send only compact evidence to the LLM."""
    today = ai._today()
    start = today - dt.timedelta(days=days - 1)
    with db.reader(ai.cfg) as conn:
        nodes = [n for n in repo.list_nodes(conn) if not n.get("archived")]
        by_id = {n["id"]: n for n in nodes}
        edges = []
        for edge in repo.list_edges(conn):
            source, target = by_id.get(edge["source"]), by_id.get(edge["target"])
            if source and target:
                edges.append({
                    "from": source["title"], "from_type": TYPE_RU.get(source["type"], source["type"]),
                    "relation": edge["type"], "weight": edge.get("weight", 1),
                    "to": target["title"], "to_type": TYPE_RU.get(target["type"], target["type"]),
                    "comment": (edge.get("comment") or "")[:160],
                })

        checks = conn.execute(
            "SELECT date, node_id, result FROM checks WHERE date >= ? AND date <= ? ORDER BY date, node_id",
            (start.isoformat(), today.isoformat()),
        ).fetchall()
        check_groups = defaultdict(Counter)
        for row in checks:
            node = by_id.get(row["node_id"])
            if node and node["type"] in ("habit", "action"):
                check_groups[node["title"]][row["result"]] += 1
        check_summary = [
            {"element": title, "total": sum(counts.values()), "results": dict(counts)}
            for title, counts in sorted(check_groups.items())
        ]

        metric_summary = []
        for node in nodes:
            if node["type"] != "metric":
                continue
            rows = conn.execute(
                "SELECT date, value FROM metric_values WHERE metric_id = ? AND date >= ? AND date <= ? ORDER BY date",
                (node["id"], start.isoformat(), today.isoformat()),
            ).fetchall()
            values = [float(row["value"]) for row in rows]
            metric_summary.append({
                "name": node["title"], "unit": node.get("unit") or "",
                "target": node.get("targetValue"), "aggregation": node.get("agg"),
                "samples": len(values),
                "first": {"date": rows[0]["date"], "value": values[0]} if rows else None,
                "last": {"date": rows[-1]["date"], "value": values[-1]} if rows else None,
                "min": min(values) if values else None, "max": max(values) if values else None,
                "mean": round(sum(values) / len(values), 3) if values else None,
            })

        journal_rows = memory_rows = []
        # Keep the journal bounded and date-labelled; no embeddings or external sources are involved.
        journal_rows = conn.execute(
            "SELECT date, type, tags, text FROM journal WHERE date >= ? AND date <= ? ORDER BY date",
            (start.isoformat(), today.isoformat()),
        ).fetchall()

    counts = Counter(n["type"] for n in nodes)
    compact_nodes = []
    for node in nodes:
        item = {
            "type": TYPE_RU.get(node["type"], node["type"]),
            "title": node["title"],
            "status": node.get("status"),
            "importance": node.get("importance"),
        }
        desc = str(node.get("desc") or "").strip()
        if desc:
            item["description"] = desc[:420]
        tags = node.get("tags") or []
        if tags:
            item["tags"] = tags[:8]
        # Preserve functional fields that affect interpretation, but exclude UI/internal metadata.
        reserved = {"id", "type", "title", "desc", "tags", "importance", "status", "archived",
                    "created", "updated", "pos"}
        attrs = {k: v for k, v in node.items()
                 if k not in reserved and v is not None and v != "" and v != [] and v != {}}
        if attrs:
            item["attributes"] = attrs
        compact_nodes.append(item)

    journal = []
    for row in journal_rows:
        try:
            tags = json.loads(row["tags"] or "[]")
        except (TypeError, ValueError):
            tags = []
        journal.append({
            "date": row["date"], "type": row["type"] or "entry",
            "tags": tags[:8] if isinstance(tags, list) else [],
            "text": str(row["text"] or "")[:420],
        })

    payload = {
        "period": {"from": start.isoformat(), "to": today.isoformat(), "days": days},
        "inventory": {
            "nodes_by_type": dict(sorted(counts.items())),
            "nodes_total": len(nodes), "edges_total": len(edges),
            "checks_total": len(check_summary),
            "check_events_total": sum(x["total"] for x in check_summary),
            "metric_series": len(metric_summary),
            "metric_samples_total": sum(x["samples"] for x in metric_summary),
            "journal_entries": len(journal),
        },
        "nodes": compact_nodes,
        "semantic_edges": edges,
        "habit_action_check_summary": check_summary,
        "metric_statistics": metric_summary,
        "journal": journal,
        "data_quality_rules": [
            "Inventory counts and computed statistics are authoritative backend calculations; quote them, do not recalculate.",
            "A missing node or event means only that it is absent from this LifeGraph snapshot, not necessarily from real life.",
            "Check totals count recorded events, not scheduled opportunities or completion percentages.",
            "Metric first/last compare chronological observations; do not call this a trend when sample size is insufficient.",
        ],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str), start, today


def _complete(text: str) -> bool:
    value = str(text or "").lower()
    positions, heading_ends = [], []
    for index, heading in enumerate(HEADINGS, 1):
        match = re.search(
            r"(?:^|\n)\s*(?:#{1,3}\s*)?(?:\*\*)?\s*" + str(index)
            + r"[.)]\s*(?:\*\*)?" + re.escape(heading.lower()), value,
        )
        if not match:
            return False
        positions.append(match.start())
        heading_ends.append(match.end())
    if positions != sorted(positions):
        return False
    final_section = value[heading_ends[-1]:]
    findings = re.findall(r"(?m)^\s*(?:[-*]\s+|\d+[.)]\s+)", final_section)
    return len(findings) == 5


def run_audit(ai, days: int = 30, analytics: dict | None = None) -> dict:
    """One bounded, read-only LLM request over backend-calculated compact evidence."""
    days = max(1, min(int(days or 30), 365))
    data, start, today = _collect(ai, days)
    system = prompt("audit")
    user = (
        f"Период: {start.isoformat()} — {today.isoformat()} ({days} дней).\n"
        "Ниже компактный снимок LifeGraph. Числа в inventory и статистиках рассчитаны backend "
        "и являются контрольными фактами. Не пересчитывай их и не заменяй другими числами. "
        "Используй только этот снимок; отделяй факты, гипотезы и пробелы данных.\n\n" + data
    )
    settings = ai.settings()
    result = ai.client().chat(
        settings["model"], [{"role": "system", "content": system}, {"role": "user", "content": user}],
        think=False, temperature=0.15, num_ctx=min(int(settings["numCtx"]), 16384),
        num_predict=1400, keep_alive=settings["keepAlive"],
    )
    content = re.sub(r"<think>.*?</think>", "", result.get("content", ""), flags=re.S).strip()
    if not _complete(content):
        content = (
            "Аудит не завершён: модель вернула неполный структурированный ответ. "
            "Данные LifeGraph не изменены. Сократите период или проверьте модель.\n\n"
            + content[:6000]
        )
    return result | {"content": content, "auditPeriod": {"from": start.isoformat(), "to": today.isoformat()},
                     "auditData": json.loads(data)["inventory"]}
