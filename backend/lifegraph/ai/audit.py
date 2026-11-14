"""Read-only semantic audit for a LifeGraph model."""
from __future__ import annotations
import datetime as dt
import json
import re
from .. import db, repo
from . import memory
from .assistant import TYPE_RU, prompt

HEADINGS = (
    "Полнота модели", "Согласованность", "Результативность", "Динамика",
    "Системные противоречия", "Пробелы", "Пять наиболее важных наблюдений",
)

def _collect(ai, days: int, analytics: dict) -> tuple[str, dt.date, dt.date]:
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
                    "comment": edge.get("comment") or "",
                })
        checks = [
            {"date": row["date"], "node": by_id[row["node_id"]]["title"], "result": row["result"]}
            for row in conn.execute(
                "SELECT date, node_id, result FROM checks WHERE date >= ? AND date <= ? ORDER BY date, node_id",
                (start.isoformat(), today.isoformat()),
            ) if row["node_id"] in by_id
        ]
        metrics = []
        for node in nodes:
            if node["type"] != "metric":
                continue
            rows = conn.execute(
                "SELECT date, value FROM metric_values WHERE metric_id = ? AND date >= ? AND date <= ? ORDER BY date",
                (node["id"], start.isoformat(), today.isoformat()),
            ).fetchall()
            metrics.append({
                "name": node["title"], "unit": node.get("unit") or "",
                "target": node.get("targetValue"), "aggregation": node.get("agg"),
                "values": [[row["date"], row["value"]] for row in rows],
            })
        journal = [
            {"date": entry["date"], "type": entry.get("type") or "entry",
             "tags": entry.get("tags") or [], "text": entry["text"]}
            for entry in memory.journal_entries(conn, start.isoformat(), today.isoformat())
        ]
    compact_nodes = []
    for node in nodes:
        compact_nodes.append({
            key: value for key, value in node.items()
            if key not in ("pos", "created", "updated", "archived")
            and value is not None and value != "" and value != [] and value != {}
        })
    counts = {}
    for node in nodes:
        counts[node["type"]] = counts.get(node["type"], 0) + 1
    payload = {
        "period": {"from": start.isoformat(), "to": today.isoformat(), "days": days},
        "inventory": {"nodes_by_type": counts, "nodes_total": len(nodes), "edges_total": len(edges),
                      "checks_total": len(checks), "metric_series": len(metrics), "journal_entries": len(journal)},
        "nodes": compact_nodes, "semantic_edges": edges,
        "habit_and_action_checks": checks, "metric_values": metrics, "journal": journal,
        "calculated_analytics": ai._analytics_text(analytics or {}, {}),
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str), start, today

def _complete(text: str) -> bool:
    value = str(text or "").lower()
    positions = []
    heading_ends = []
    for index, heading in enumerate(HEADINGS, 1):
        match = re.search(r"(?:^|\n)\s*(?:#{1,3}\s*)?(?:\*\*)?\s*" + str(index) + r"[.)]\s*(?:\*\*)?" + re.escape(heading.lower()), value)
        if not match:
            return False
        positions.append(match.start())
        heading_ends.append(match.end())
    if positions != sorted(positions):
        return False
    # Start after the seventh heading: the heading itself is numbered and
    # must not be counted as one of the five findings.
    final_section = value[heading_ends[-1]:]
    findings = re.findall(r"(?m)^\s*(?:[-*]\s+|\d+[.)]\s+)", final_section)
    return len(findings) == 5

def run_audit(ai, days: int = 30, analytics: dict | None = None) -> dict:
    """Run an audit without mutating the database or proposing commands."""
    days = max(1, min(int(days or 30), 365))
    data, start, today = _collect(ai, days, analytics or {})
    system = prompt("audit")
    user = (
        f"Период анализа: {start.isoformat()} — {today.isoformat()} ({days} дней).\n"
        "Ниже полный снимок активной модели, связей и событий за период. "
        "Это единственный источник фактов. Не придумывай недостающие данные.\n\n" + data
    )
    settings = ai.settings()
    client = ai.client()
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    result = client.chat(
        settings["model"], messages, think=True, temperature=0.2,
        num_ctx=settings["numCtx"], num_predict=1800, keep_alive=settings["keepAlive"],
    )
    content = re.sub(r"<think>.*?</think>", "", result.get("content", ""), flags=re.S).strip()
    if not _complete(content):
        retry_messages = messages + [
            {"role": "assistant", "content": content or "(пустой ответ)"},
            {"role": "user", "content": (
                "Предыдущий ответ не выполнил структуру аудита. Повтори анализ по тому же набору данных. "
                "Обязательно выведи все семь разделов с точными заголовками и в указанном порядке. "
                "В каждом разделе дай конкретные выводы со ссылками на названия узлов, даты или значения. "
                "Не заменяй анализ вступлением о том, что аудит проведён. В разделе 7 перечисли ровно пять "
                "наблюдений и объясни значимость каждого. Если данных недостаточно, прямо укажи это. "
                "Не создавай команды и не предлагай автоматически изменять модель. Верни только текст аудита."
            )},
        ]
        result = client.chat(
            settings["model"], retry_messages, think=True, temperature=0.15,
            num_ctx=settings["numCtx"], num_predict=1800, keep_alive=settings["keepAlive"],
        )
        content = re.sub(r"<think>.*?</think>", "", result.get("content", ""), flags=re.S).strip()
    if not _complete(content):
        content = (
            "Аудит не удалось завершить: модель дважды вернула ответ без всех обязательных разделов. "
            "Данные LifeGraph не изменены. Попробуйте меньший период или модель с большим контекстным окном.\n\n"
            + content[:6000]
        )
    return result | {"content": content}
