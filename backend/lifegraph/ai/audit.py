"""Read-only audit: deterministic data preparation and bounded non-thinking LLM passes."""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict
from .. import db, repo
from .assistant import TYPE_RU, prompt
from . import memory
from .ollama import OllamaCancelled, OllamaError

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
                    "from_id": source["id"], "to_id": target["id"],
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
                "target": node.get("target") if node.get("target") is not None else node.get("targetValue"),
                "better": node.get("better"), "aggregation": node.get("agg"),
                "samples": len(values),
                "first": {"date": rows[0]["date"], "value": values[0]} if rows else None,
                "last": {"date": rows[-1]["date"], "value": values[-1]} if rows else None,
                "min": min(values) if values else None, "max": max(values) if values else None,
                "mean": round(sum(values) / len(values), 3) if values else None,
            })
            metric = metric_summary[-1]
            target = metric["target"]
            if values and isinstance(target, (int, float)):
                aggregation = metric["aggregation"] or "last"
                observed = {
                    "sum": sum(values), "avg": sum(values) / len(values),
                    "mean": sum(values) / len(values), "last": values[-1],
                    "min": min(values), "max": max(values),
                }.get(aggregation)
                metric["observed_for_target"] = round(observed, 3) if observed is not None else None
                if observed is not None and metric["better"] in ("up", "down"):
                    reached = observed >= target if metric["better"] == "up" else observed <= target
                    metric["target_status"] = "достигнуто" if reached else "не достигнуто"
                else:
                    metric["target_status"] = "нельзя определить автоматически"
            else:
                metric["observed_for_target"] = None
                metric["target_status"] = "нет целевого значения или измерений"

        # Use the repository's journal decoder to remain compatible with the current schema.
        journal_rows = memory.journal_entries(conn, start.isoformat(), today.isoformat())

    counts = Counter(n["type"] for n in nodes)
    degree = Counter()
    edge_type_counts = Counter()
    uses_by_resource = defaultdict(lambda: {"title": "", "users": set()})
    for edge in edges:
        degree[edge["from_id"]] += 1
        degree[edge["to_id"]] += 1
        edge_type_counts[edge["relation"]] += 1
        if edge["relation"] == "uses":
            resource = uses_by_resource[edge["to_id"]]
            resource["title"] = edge["to"]
            resource["users"].add(edge["from"])
    isolated_nodes = sorted(n["title"] for n in nodes if degree[n["id"]] == 0)
    shared_resources = [
        {"resource": item["title"], "users": sorted(item["users"]),
         "users_count": len(item["users"])}
        for item in uses_by_resource.values() if len(item["users"]) > 1
    ]
    shared_resources.sort(key=lambda item: item["resource"])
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
        tags = row.get("tags") or []
        journal.append({
            "date": row["date"], "type": row.get("type") or "entry",
            "tags": tags[:8] if isinstance(tags, list) else [],
            "text": str(row.get("text") or "")[:420],
        })

    payload = {
        "period": {"from": start.isoformat(), "to": today.isoformat(), "days": days},
        "inventory": {
            "nodes_by_type": dict(sorted(counts.items())),
            "nodes_total": len(nodes), "edges_total": len(edges),
            "checks_total": sum(x["total"] for x in check_summary),
            "check_elements_total": len(check_summary),
            "metric_series": len(metric_summary),
            "metric_samples_total": sum(x["samples"] for x in metric_summary),
            "journal_entries": len(journal),
        },
        "nodes": compact_nodes,
        "semantic_edges": edges,
        "structural_facts": {
            "isolated_nodes": isolated_nodes,
            "isolated_nodes_count": len(isolated_nodes),
            "edge_type_counts": dict(sorted(edge_type_counts.items())),
            "shared_resources": shared_resources,
        },
        "habit_action_check_summary": check_summary,
        "metric_statistics": metric_summary,
        "metric_target_evaluations": [
            {"name": m["name"], "unit": m["unit"], "target": m["target"],
             "observed": m["observed_for_target"], "aggregation": m["aggregation"],
             "samples": m["samples"], "status": m["target_status"]}
            for m in metric_summary if m.get("target") is not None
        ],
        "journal": journal,
        "data_quality_rules": [
            "Inventory counts, structural_facts, metric_statistics and metric_target_evaluations are authoritative backend calculations; quote them, do not recalculate.",
            "isolated_nodes lists only nodes with zero incident edges; a node with any listed edge is not isolated.",
            "A target_status is calculated using the metric aggregation and better direction; do not contradict it.",
            "A barrier influences a node is not by itself a contradiction; resource competition is supported only when multiple actions use the same resource.",
            "A missing node or event means only that it is absent from this LifeGraph snapshot, not necessarily from real life.",
            "Check totals count recorded events, not scheduled opportunities or completion percentages.",
            "Metric first/last compare chronological observations; do not call this a trend when sample size is insufficient.",
        ],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str), start, today


def review_evidence(ai, days: int) -> list[str]:
    """Return compact, deterministic audit facts for the period review.

    Reuses the read-only audit collector so review and audit share the same
    inventory, edge, check, and metric calculations.
    """
    data, start, today = _collect(ai, days)
    source = json.loads(data)
    inventory = source["inventory"]
    facts = source["structural_facts"]
    lines = [
        f"Период структурных расчётов: {start.isoformat()} — {today.isoformat()} ({days} дней).",
        f"Инвентаризация: {inventory['nodes_total']} узлов, {inventory['edges_total']} связей; "
        f"{inventory['checks_total']} записанных отметок по {inventory['check_elements_total']} действиям/привычкам; "
        f"{inventory['metric_series']} рядов метрик и {inventory['metric_samples_total']} измерений; "
        f"{inventory['journal_entries']} записей дневника.",
    ]
    type_names = {
        "sphere": "сферы", "goal": "цели", "action": "действия", "habit": "привычки",
        "skill": "навыки", "metric": "метрики", "barrier": "барьеры", "resource": "ресурсы", "element": "элементы",
    }
    counts = [f"{type_names.get(kind, kind)}: {count}"
              for kind, count in sorted(inventory["nodes_by_type"].items())]
    if counts:
        lines.append("Состав узлов: " + "; ".join(counts) + ".")
    spheres = [node["title"] for node in source["nodes"] if node["type"] == "сфера"]
    if spheres:
        lines.append("Представленные сферы: " + "; ".join(spheres) + ".")
    isolated = facts.get("isolated_nodes") or []
    lines.append(
        "Изолированные узлы (нет входящих и исходящих связей): "
        + (", ".join(isolated[:12]) if isolated else "не обнаружены")
        + ("; показаны первые 12" if len(isolated) > 12 else "")
        + "."
    )
    edge_counts = facts.get("edge_type_counts") or {}
    if edge_counts:
        lines.append("Количество связей по типам: " + "; ".join(
            f"{kind}: {count}" for kind, count in sorted(edge_counts.items())
        ) + ".")
    shared = facts.get("shared_resources") or []
    if shared:
        lines.append("Общие ресурсы (несколько действий используют один ресурс): " + "; ".join(
            f"{item['resource']} — {', '.join(item['users'])}" for item in shared[:8]
        ) + ". Само совместное использование не доказывает перегрузку или конфликт.")
    checks = source.get("habit_action_check_summary") or []
    if checks:
        lines.append("Записанные отметки по действиям и привычкам (это не процент выполнения расписания):")
        for item in checks[:16]:
            results = ", ".join(f"{key}: {value}" for key, value in sorted(item["results"].items()))
            lines.append(f"- {item['element']}: {item['total']} ({results})")
    metrics = source.get("metric_statistics") or []
    if metrics:
        lines.append("Измерения метрик; первая и последняя точки показывают только изменение между ними, не устойчивый тренд:")
        for item in metrics[:12]:
            first, last = item.get("first"), item.get("last")
            if first and last:
                change = f"{first['date']}: {first['value']} → {last['date']}: {last['value']}"
            else:
                change = "нет измерений"
            status = item.get("target_status") or "не определён"
            lines.append(
                f"- {item['name']} ({item.get('unit') or 'без единицы'}): {change}; "
                f"измерений: {item['samples']}; цель: {status}."
            )
        if len(metrics) > 12:
            lines.append(f"Показаны первые 12 из {len(metrics)} рядов метрик; общее число рядов указано в инвентаризации.")
    return lines


def _heading_rows(text: str) -> list[tuple[int, int]]:
    """Return (line number, section number) for exact section headings."""
    rows = []
    for line_no, line in enumerate(str(text or "").splitlines()):
        match = re.match(r"^\s*(?:#{1,3}\s*)?(?:\*\*)?([1-7])[.)]\s*(.*?)\s*$", line)
        if not match:
            continue
        number = int(match.group(1))
        title = match.group(2).strip().strip("*_ \t")
        if title.casefold() == HEADINGS[number - 1].casefold():
            rows.append((line_no, number))
    return rows


def _section_body_has_content(lines: list[str]) -> bool:
    for line in lines:
        value = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", "", line).strip(" *_#\t")
        if len(re.sub(r"\s+", "", value)) >= 5:
            return True
    return False


def _missing_headings(text: str, first: int, last: int) -> list[str]:
    """Validate exact, unique, ordered headings and non-empty bodies in the assigned range."""
    lines = str(text or "").splitlines()
    rows = _heading_rows(text)
    errors = []
    if rows and any(line.strip() for line in lines[:rows[0][0]]):
        errors.append("Перед первым разделом обнаружен посторонний текст")
    for number in range(first, last + 1):
        found = [line_no for line_no, section_no in rows if section_no == number]
        if not found:
            errors.append(f"Отсутствует раздел {number}. {HEADINGS[number - 1]}")
        elif len(found) > 1:
            errors.append(f"Повторяется заголовок раздела {number}. {HEADINGS[number - 1]}")
    unexpected = [number for _, number in rows if number < first or number > last]
    if unexpected:
        errors.append("Получены незапрошенные разделы: " + ", ".join(map(str, unexpected)))
    ordered = [number for _, number in rows]
    if ordered != sorted(ordered) or len(ordered) != len(set(ordered)):
        errors.append("Нарушен порядок или уникальность заголовков")
    for index, (line_no, number) in enumerate(rows):
        if number < first or number > last:
            continue
        next_line = rows[index + 1][0] if index + 1 < len(rows) else len(lines)
        if not _section_body_has_content(lines[line_no + 1:next_line]):
            errors.append(f"Раздел {number} не содержит содержательного текста")
    if first <= 7 <= last:
        final_rows = [line_no for line_no, number in rows if number == 7]
        if len(final_rows) == 1:
            findings = []
            for line in lines[final_rows[0] + 1:]:
                match = re.match(r"^\s*([1-5])[.)]\s+(.+?)\s*$", line)
                if match and len(re.sub(r"\s+", "", match.group(2))) >= 8:
                    findings.append(int(match.group(1)))
            if findings != [1, 2, 3, 4, 5]:
                errors.append("Раздел 7 должен содержать ровно пять содержательных наблюдений с нумерацией 1–5")
    return errors


def _section_complete(text: str, first: int, last: int) -> bool:
    return not _missing_headings(text, first, last)


def _complete(text: str) -> bool:
    return _section_complete(text, 1, 7)


def _response_schema(first: int, last: int) -> dict:
    """Constrain each Ollama pass to exactly its assigned section fields."""
    properties = {}
    required = []
    for number in range(first, last + 1):
        key = f"section_{number}"
        required.append(key)
        if number == 7:
            finding_names = [f"finding_{index}" for index in range(1, 6)]
            properties[key] = {
                "type": "object",
                "properties": {name: {"type": "string", "minLength": 8, "maxLength": 180} for name in finding_names},
                "required": finding_names,
                "additionalProperties": False,
            }
        else:
            properties[key] = {"type": "string", "minLength": 40, "maxLength": 420}
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _repairable_response(raw: str, first: int, last: int) -> bool:
    """Return True only when JSON shape is sound and a retry can address content validation errors."""
    try:
        payload = json.loads(str(raw or "").strip())
    except (TypeError, ValueError):
        return False
    if not isinstance(payload, dict):
        return False
    expected = {f"section_{number}" for number in range(first, last + 1)}
    if set(payload) != expected:
        return False
    for number in range(first, last + 1):
        value = payload.get(f"section_{number}")
        if number == 7:
            finding_names = [f"finding_{index}" for index in range(1, 6)]
            if not isinstance(value, dict) or set(value) != set(finding_names):
                return False
            if any(not isinstance(value[name], str) for name in finding_names):
                return False
        elif not isinstance(value, str):
            return False
    return True


def _decode_sections(raw: str, first: int, last: int) -> tuple[str, list[str]]:
    """Decode schema-constrained JSON and render trusted section headings server-side."""
    try:
        payload = json.loads(str(raw or "").strip())
    except (TypeError, ValueError):
        return "", ["Ответ модели не является полным корректным JSON"]
    if not isinstance(payload, dict):
        return "", ["Корень JSON-ответа должен быть объектом"]

    expected = {f"section_{number}" for number in range(first, last + 1)}
    errors = []
    if set(payload) != expected:
        missing = sorted(expected - set(payload))
        extra = sorted(set(payload) - expected)
        if missing:
            errors.append("Отсутствуют обязательные поля: " + ", ".join(missing))
        if extra:
            errors.append("Получены незапрошенные поля: " + ", ".join(extra))

    rendered = []
    for number in range(first, last + 1):
        key = f"section_{number}"
        value = payload.get(key)
        if number == 7:
            finding_names = [f"finding_{index}" for index in range(1, 6)]
            if not isinstance(value, dict) or set(value) != set(finding_names):
                errors.append("Поле section_7 должно содержать ровно пять полей finding_1–finding_5")
                continue
            findings = [value[name].strip() for name in finding_names
                        if isinstance(value[name], str) and len(value[name].strip()) >= 8]
            if len(findings) != 5 or any(len(value[name].strip()) > 180 for name in finding_names):
                errors.append("Каждое наблюдение должно содержать не более 20 слов и от 8 до 180 символов")
                continue
            if any(len(re.findall(r"\b[\wЁё-]+\b", item)) > 20 for item in findings):
                errors.append("Каждое наблюдение в section_7 должно содержать не более 20 слов")
                continue
            body = "\n".join(f"{index}. {item}" for index, item in enumerate(findings, 1))
        else:
            if not isinstance(value, str) or len(value.strip()) < 40:
                errors.append(f"Поле {key} должно содержать не менее 40 символов содержательного текста")
                continue
            word_count = len(re.findall(r"\b[\wЁё-]+\b", value))
            if word_count < 8:
                errors.append(f"Поле {key} слишком краткое: требуется не менее 8 слов с предметным содержанием")
                continue
            if word_count > 40 or len(value) > 420:
                errors.append(f"Поле {key} превышает лимит 40 слов или 420 символов")
                continue
            if re.search(r"(?m)^\s*(?:#{1,3}\s|[-*+]\s)", value):
                errors.append(f"Поле {key} должно быть обычным текстом без Markdown-заголовков и списков")
                continue
            body = value.strip()
        rendered.append(f"{number}. {HEADINGS[number - 1]}\n{body}")

    if errors:
        return "", errors
    return "\n\n".join(rendered), []


def _request(ai, settings: dict, system: str, user: str, first: int, last: int,
             max_tokens: int = 900, repair: tuple[str, list[str]] | None = None) -> dict:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if repair is not None:
        previous_response, errors = repair
        messages.extend([
            {"role": "assistant", "content": previous_response[:4000]},
            {"role": "user", "content": (
                "Предыдущий JSON-ответ не прошёл проверку содержательности. "
                "Исправь его, сохранив все назначенные поля и факты из исходного снимка. "
                "Ошибки проверки: " + "; ".join(errors) + ". "
                "Верни заново полный JSON-объект по той же схеме. "
                "Не повторяй короткие заголовки вместо анализа и не добавляй новых фактов."
            )},
        ])
    return ai.client().chat(
        settings["model"], messages,
        schema=_response_schema(first, last), think=False, temperature=0.15,
        num_ctx=min(int(settings["numCtx"]), 16384),
        num_predict=max_tokens, keep_alive=settings["keepAlive"],
    )


def _first_pass_evidence(data: str) -> str:
    """Keep only evidence needed for model completeness and graph consistency."""
    source = json.loads(data)
    nodes = []
    for node in source["nodes"]:
        item = {key: node[key] for key in ("type", "title", "status", "importance")
                if key in node}
        nodes.append(item)
    edge_fields = ("from_id", "to_id", "from", "from_type", "relation", "weight", "to", "to_type")
    edges = [{key: edge[key] for key in edge_fields if key in edge}
             for edge in source["semantic_edges"]]
    compact = {
        "period": source["period"],
        "inventory": source["inventory"],
        "nodes": nodes,
        "semantic_edges": edges,
        "structural_facts": source.get("structural_facts", {}),
    }
    return json.dumps(compact, ensure_ascii=False, separators=(",", ":"), default=str)


def _second_pass_evidence(data: str) -> str:
    """Keep structural evidence for later passes while removing redundant descriptive context."""
    source = json.loads(data)
    nodes = []
    for node in source["nodes"]:
        item = {key: node[key] for key in ("type", "title", "status", "importance", "tags", "attributes")
                if key in node}
        description = node.get("description")
        if description:
            item["description"] = description[:180]
        nodes.append(item)
    journal = [
        {"date": row["date"], "type": row["type"], "tags": row["tags"], "text": row["text"][:180]}
        for row in source["journal"][-8:]
    ]
    compact = {
        "period": source["period"],
        "inventory": source["inventory"],
        "nodes": nodes,
        "semantic_edges": source["semantic_edges"],
        "structural_facts": source.get("structural_facts", {}),
        "habit_action_check_summary": source["habit_action_check_summary"],
        "metric_statistics": source["metric_statistics"],
        "metric_target_evaluations": source.get("metric_target_evaluations", []),
        "journal": journal,
        "data_quality_rules": source["data_quality_rules"],
    }
    return json.dumps(compact, ensure_ascii=False, separators=(",", ":"), default=str)


def run_audit(ai, days: int = 30, analytics: dict | None = None) -> dict:
    """Read-only audit in three bounded LLM passes to avoid truncating a seven-section report."""
    days = max(1, min(int(days or 30), 365))
    data, start, today = _collect(ai, days)
    settings = ai.settings()
    system = prompt("audit")
    first_pass_system = (
        "Ты — системный аналитик LifeGraph. Выполни только разделы 1 «Полнота модели» и 2 «Согласованность». "
        "Используй исключительно переданный снимок; не выдумывай узлы, связи, числа и причины. "
        "Для semantic_edges направление всегда от from к to: uses — источник использует цель, "
        "requires — источник требует цель, measures — метрика-источник измеряет цель, "
        "influences — источник влияет на цель, part — источник является частью цели. "
        "Изолированными считай только узлы из structural_facts.isolated_nodes. "
        "Не называй influences противоречием без конкретно несовместимых требований или ограничений. "
        "Отсутствие элемента в снимке не доказывает его отсутствие в реальной жизни. "
        "Раздел 1: назови представленные типы и сферы по фактическим узлам. "
        "Раздел 2: оцени согласованность по конкретным узлам, связям и структурным фактам. "
        "Верни только JSON по переданной схеме: для каждого поля 1–2 предложения, 8–40 слов, 40–420 символов. "
        "Не добавляй вступление, Markdown или сведения вне назначенных полей."
    )
    common = (
        f"Период: {start.isoformat()} — {today.isoformat()} ({days} дней).\n"
        "Ниже компактный снимок LifeGraph. Числа в inventory и статистиках рассчитаны backend "
        "и являются контрольными фактами. Не пересчитывай их и не заменяй другими числами. "
        "Используй только этот снимок; отделяй факты, гипотезы и пробелы данных.\n\n"
    )
    tasks = (
        (
            1, 2,
            "Заполни поля section_1 и section_2. В каждом поле дай краткий, предметный анализ с проверяемыми примерами. "
            "Не включай заголовки разделов в значения полей: заголовки добавит сервер. "
            "Не добавляй вступление, заключение или сведения вне назначенных полей.\n",
            1600,
        ),
        (
            3, 4,
            "Заполни поля section_3 и section_4. В каждом поле дай краткий, предметный анализ с проверяемыми примерами. "
            "Не включай заголовки разделов в значения полей: заголовки добавит сервер. "
            "Не добавляй вступление, заключение или сведения вне назначенных полей.\n",
            1200,
        ),
        (
            5, 7,
            "Заполни поля section_5, section_6 и section_7. В section_5 и section_6 дай по два коротких предложения без списков и нумерации. "
            "section_7 должен содержать поля finding_1–finding_5; каждое — одно предложение не более 20 слов. "
            "Не включай заголовки разделов и нумерацию в значения finding-полей: сервер добавит нумерацию. "
            "Не повторяй предыдущие разделы и не добавляй вступление или заключение.\n",
            900,
        ),
    )
    parts, results, diagnostics = [], [], []
    for first, last, task, max_tokens in tasks:
        evidence = _first_pass_evidence(data) if first == 1 else _second_pass_evidence(data)
        pass_common = common if first == 1 else (
            f"Период: {start.isoformat()} — {today.isoformat()} ({days} дней).\n"
            "Это сокращённый снимок LifeGraph для назначенных разделов. Числа inventory и статистики — факты backend. "
            "Не выдумывай причинность и не делай выводов о реальной жизни без подтверждения.\n\n"
        )
        try:
            pass_system = first_pass_system if first == 1 else system
            result = _request(ai, settings, pass_system, pass_common + task + evidence,
                              first=first, last=last, max_tokens=max_tokens)
        except OllamaCancelled:
            raise
        except OllamaError as exc:
            diagnostics.append({
                "pass": f"{first}-{last}",
                "complete": False,
                "failureType": "ollama_error",
                "error": str(exc)[:400],
                "contentChars": 0,
                "thinkingChars": 0,
                "promptTokens": 0,
                "evalTokens": 0,
                "numPredict": max_tokens,
            })
            break
        initial_result = result
        results.append(result)
        raw_content = str(result.get("content") or "")
        initial_errors = []
        repair_result = None
        content, schema_errors = _decode_sections(raw_content, first, last)
        if schema_errors and _repairable_response(raw_content, first, last):
            initial_errors = schema_errors
            try:
                repair_result = _request(
                    ai, settings, system, pass_common + task + evidence,
                    first=first, last=last, max_tokens=max_tokens,
                    repair=(raw_content, initial_errors),
                )
            except OllamaCancelled:
                raise
            except OllamaError as exc:
                diagnostics.append({
                    "pass": f"{first}-{last}",
                    "complete": False,
                    "failureType": "ollama_error",
                    "error": str(exc)[:400],
                    "repairAttempted": True,
                    "validationError": "Первый ответ отклонён: " + "; ".join(initial_errors),
                    "contentChars": len(raw_content),
                    "thinkingChars": len(str(result.get("thinking") or "")),
                    "promptTokens": int(result.get("promptTokens") or 0),
                    "evalTokens": int(result.get("evalTokens") or 0),
                    "numPredict": max_tokens,
                })
                break
            results.append(repair_result)
            result = repair_result
            raw_content = str(result.get("content") or "")
            content, schema_errors = _decode_sections(raw_content, first, last)

        thinking = str(result.get("thinking") or "")
        missing_headings = _missing_headings(content, first, last) if not schema_errors else []
        validation_errors = schema_errors + missing_headings
        section_ok = not validation_errors
        diagnostic = {
            "pass": f"{first}-{last}",
            "complete": section_ok,
            "doneReason": result.get("doneReason"),
            "contentChars": len(raw_content),
            "thinkingChars": len(thinking),
            "promptTokens": sum(int(item.get("promptTokens") or 0) for item in (initial_result, repair_result) if item),
            "evalTokens": sum(int(item.get("evalTokens") or 0) for item in (initial_result, repair_result) if item),
            "numPredict": max_tokens * (2 if repair_result is not None else 1),
            "numPredictPerAttempt": max_tokens,
            "requestedNumPredict": initial_result.get("requestedNumPredict", max_tokens),
            "requestedNumPredictPerAttempt": [
                int(item.get("requestedNumPredict", max_tokens) or max_tokens)
                for item in (initial_result, repair_result) if item
            ],
            "evalTokensPerAttempt": [
                int(item.get("evalTokens") or 0) for item in (initial_result, repair_result) if item
            ],
            "responseModel": result.get("responseModel"),
            "evalCountExceedsNumPredict": any(
                int(item.get("evalTokens") or 0) > max_tokens
                for item in (initial_result, repair_result) if item
            ),
        }
        if repair_result is not None:
            diagnostic["repairAttempted"] = True
            diagnostic["initialValidationError"] = "; ".join(initial_errors)
            diagnostic["repairDoneReason"] = repair_result.get("doneReason")
        if not section_ok:
            diagnostic["validationError"] = "Не пройдена проверка структурированного ответа: " + "; ".join(validation_errors)
            diagnostic["responseExcerpt"] = raw_content[:600]
        diagnostics.append(diagnostic)
        if not section_ok:
            break
        parts.append(content)

    complete = len(parts) == 3
    combined = "\n\n".join(parts)
    if complete and not _complete(combined):
        complete = False
        final_text = parts[-1] if parts else ""
        final_section = final_text.lower().split(HEADINGS[-1].lower(), 1)[-1]
        finding_count = len(re.findall(r"(?m)^\s*(?:[-*]\s+|\d+[.)]\s+)", final_section))
        diagnostics[-1]["validationError"] = (
            f"В заключительном разделе ожидалось ровно 5 наблюдений, найдено: {finding_count}."
        )
        diagnostics[-1]["responseExcerpt"] = final_text[:600]
    if not complete:
        prefix = (
            "Аудит не завершён: одна из частей структурированного ответа неполна. "
            "Данные LifeGraph не изменены.\n\n"
        )
        failed = diagnostics[-1] if diagnostics else {}
        if failed.get("failureType") == "ollama_error":
            reason = f"ошибка Ollama: {failed.get('error', 'подробности не сообщены')}"
        else:
            reason = failed.get("doneReason") or "не сообщена Ollama"
        detail = (
            f"Диагностика: проход {failed.get('pass', 'неизвестен')}; "
            f"причина завершения — {reason}; символов ответа — {failed.get('contentChars', 0)}; "
            f"prompt-токенов — {failed.get('promptTokens', 0)}; "
            f"токенов генерации — {failed.get('evalTokens', 0)}; "
            f"лимит генерации — {failed.get('numPredict', 0)}; "
            f"лимит на один запрос — {failed.get('numPredictPerAttempt', failed.get('numPredict', 0))}; "
            f"передано Ollama — {failed.get('requestedNumPredict', 'не зафиксировано')}; "
            f"превышение суммарного лимита — {failed.get('evalCountExceedsNumPredict', 'не определено')}; "
            f"thinking — {failed.get('thinkingChars', 0)} символов."
        )
        combined = prefix + (combined or "Модель не вернула ни одной полной части аудита.") + "\n\n" + detail
    total_eval = sum(int(x.get("evalTokens") or 0) for x in results)
    generation_seconds = sum(
        (int(x.get("evalTokens") or 0) / float(x["tokensPerSec"]))
        for x in results if x.get("tokensPerSec")
    )
    return {
        "content": combined,
        "auditComplete": complete,
        "auditParts": len(parts),
        "auditPeriod": {"from": start.isoformat(), "to": today.isoformat()},
        "auditData": json.loads(data)["inventory"],
        "ms": sum(int(x.get("ms") or 0) for x in results),
        "loadMs": sum(int(x.get("loadMs") or 0) for x in results),
        "promptMs": sum(int(x.get("promptMs") or 0) for x in results),
        "promptTokens": sum(int(x.get("promptTokens") or 0) for x in results),
        "evalTokens": total_eval,
        "tokensPerSec": round(total_eval / generation_seconds, 1) if generation_seconds else None,
        "auditDiagnostics": diagnostics,
    }
