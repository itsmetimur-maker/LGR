"""Работа с данными: чтение/запись узлов и связей, проверки целостности, пакетная синхронизация."""
from __future__ import annotations

import datetime as dt
import json
import math
import secrets
import sqlite3
import time
from collections import deque
from typing import Any

from .catalog import CHECK_RESULTS, EDGE_TYPES, ELEMENT_NATURES, JOURNAL_TYPES, NODE_COLUMNS, NODE_TYPES, STATUSES

LOG_LIMIT = 400


class ValidationError(ValueError):
    """Ошибка данных — уходит клиенту как HTTP 400 с понятным текстом."""


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(5)}"


# ---------------------------------------------------------------- узлы
def validate_semantic_history(history: Any) -> None:
    """Снимки явно зафиксированных пользователем смысловых изменений."""
    if not isinstance(history, list):
        raise ValidationError("История смысловых изменений должна быть списком")
    ids = set()
    for item in history:
        if not isinstance(item, dict):
            raise ValidationError("Некорректная запись смыслового изменения")
        ident = item.get("id")
        if not isinstance(ident, str) or not ident or len(ident) > 64 or ident in ids:
            raise ValidationError("Некорректный или повторяющийся идентификатор изменения")
        ids.add(ident)
        date = item.get("date")
        try:
            if not isinstance(date, str) or dt.date.fromisoformat(date).isoformat() != date:
                raise ValueError()
        except ValueError:
            raise ValidationError("Некорректная дата смыслового изменения") from None
        if type(item.get("t")) is not int or item["t"] <= 0:
            raise ValidationError("Некорректное время фиксации изменения")
        for key, limit in (("before", 20000), ("after", 20000), ("reason", 4000)):
            if not isinstance(item.get(key), str) or len(item[key]) > limit:
                raise ValidationError("Некорректный текст смыслового изменения")
        if not item["after"].strip() or item["before"].strip() == item["after"].strip():
            raise ValidationError("Новое описание должно отличаться от предыдущего")
        if "source" in item:
            src = item["source"]
            try:
                if not isinstance(src, dict) or not isinstance(src.get("date"), str) or dt.date.fromisoformat(src["date"]).isoformat() != src["date"] or not isinstance(src.get("text"), str):
                    raise ValueError()
            except ValueError:
                raise ValidationError("Некорректный снимок записи журнала") from None


def node_to_row(n: dict) -> dict:
    if not isinstance(n, dict):
        raise ValidationError("Узел должен быть объектом")
    nid = n.get("id")
    if not isinstance(nid, str) or not nid or len(nid) > 64:
        raise ValidationError("У узла нет корректного id")
    if n.get("type") not in NODE_TYPES:
        raise ValidationError(f"Неизвестный тип узла: {n.get('type')!r}")
    if n["type"] == "element" and n.get("nature") not in (None, "", *ELEMENT_NATURES):
        raise ValidationError("Неизвестная природа элемента")
    title = n.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValidationError(f"У узла {nid} пустое название")
    status = n.get("status")
    if status is not None and status not in STATUSES:
        raise ValidationError(f"Неизвестный статус {status!r} у узла «{title}»")
    imp = n.get("importance")
    if imp is not None and (not isinstance(imp, (int, float)) or not 1 <= imp <= 5):
        raise ValidationError(f"Важность должна быть от 1 до 5 (узел «{title}»)")
    tags = n.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValidationError(f"Теги узла «{title}» должны быть списком строк")
    if "semanticHistory" in n:
        validate_semantic_history(n["semanticHistory"])
    pos = n.get("pos") or {}
    props = {k: v for k, v in n.items() if k not in NODE_COLUMNS}
    return {
        "id": nid, "type": n["type"], "title": title.strip(), "description": n.get("desc") or "",
        "tags": json.dumps(tags, ensure_ascii=False), "importance": imp, "status": status,
        "archived": 1 if n.get("archived") else 0, "created": n.get("created") or now_ms(),
        "updated": n.get("updated") or now_ms(), "pos_x": pos.get("x"), "pos_y": pos.get("y"),
        "props": json.dumps(props, ensure_ascii=False),
    }


def row_to_node(r: sqlite3.Row) -> dict:
    n: dict[str, Any] = json.loads(r["props"] or "{}")
    n.update({"id": r["id"], "type": r["type"], "title": r["title"], "desc": r["description"],
              "tags": json.loads(r["tags"] or "[]"), "created": r["created"], "updated": r["updated"]})
    if r["importance"] is not None:
        n["importance"] = r["importance"]
    if r["status"] is not None:
        n["status"] = r["status"]
    if r["archived"]:
        n["archived"] = True
    if r["pos_x"] is not None and r["pos_y"] is not None:
        n["pos"] = {"x": r["pos_x"], "y": r["pos_y"]}
    return n


NODE_SQL_COLS = ["id", "type", "title", "description", "tags", "importance", "status", "archived", "created", "updated", "pos_x", "pos_y", "props"]


def upsert_node(conn: sqlite3.Connection, n: dict) -> None:
    row = node_to_row(n)
    cols = ", ".join(NODE_SQL_COLS)
    marks = ", ".join(f":{c}" for c in NODE_SQL_COLS)
    upd = ", ".join(f"{c}=excluded.{c}" for c in NODE_SQL_COLS if c != "id")
    conn.execute(f"INSERT INTO nodes ({cols}) VALUES ({marks}) ON CONFLICT(id) DO UPDATE SET {upd}", row)


def get_node(conn: sqlite3.Connection, nid: str) -> dict | None:
    r = conn.execute("SELECT * FROM nodes WHERE id = ?", (nid,)).fetchone()
    return row_to_node(r) if r else None


def list_nodes(conn: sqlite3.Connection, type_: str | None = None, archived: bool = True) -> list[dict]:
    sql, args = "SELECT * FROM nodes WHERE 1=1", []
    if type_:
        sql += " AND type = ?"; args.append(type_)
    if not archived:
        sql += " AND archived = 0"
    return [row_to_node(r) for r in conn.execute(sql + " ORDER BY created, id", args)]


# ---------------------------------------------------------------- связи
def edge_from_row(r: sqlite3.Row) -> dict:
    e = {"id": r["id"], "source": r["source"], "target": r["target"], "type": r["type"], "weight": r["weight"], "origin": r["origin"]}
    if r["comment"]:
        e["comment"] = r["comment"]
    return e


def validate_edge_weight(etype: str, weight: Any) -> float:
    """Проверка веса с учётом его фактического использования в аналитике."""
    try:
        w = float(weight)
    except (TypeError, ValueError):
        raise ValidationError("Вес связи должен быть числом") from None
    if not math.isfinite(w):
        raise ValidationError("Вес связи должен быть конечным числом")
    if etype == "influences" and not -1 <= w <= 1:
        raise ValidationError("Вес связи «влияет» должен быть от −1 до +1")
    if etype == "part" and w <= 0:
        raise ValidationError("Вес связи «часть» должен быть больше нуля")
    if etype == "uses" and w < 0:
        raise ValidationError("Расход ресурса в связи «использует» не может быть отрицательным")
    return 1.0 if etype == "relates" else w


def validate_edge_types(source_type: str, target_type: str, etype: str) -> None:
    """Семантические ограничения типов связей — общий контракт для API и ИИ."""
    if etype not in EDGE_TYPES:
        raise ValidationError(f"Неизвестный тип связи: {etype!r}")
    if etype == "part":
        if target_type not in ("goal", "sphere"):
            raise ValidationError("«Часть» может вести только к цели или сфере")
        if source_type in ("sphere", "metric", "resource"):
            raise ValidationError("Сфера, метрика и ресурс не входят в иерархию")
    if etype == "measures" and source_type != "metric":
        raise ValidationError("«Измеряет» начинается с метрики")
    if etype == "uses" and target_type != "resource":
        raise ValidationError("«Использует» ведёт к ресурсу")
    if etype == "influences" and target_type == "sphere":
        raise ValidationError("Для сферы используйте связь «часть»")


def edge_basic_check(conn: sqlite3.Connection, e: dict) -> dict:
    if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not e["id"]:
        raise ValidationError("У связи нет корректного id")
    if e.get("type") not in EDGE_TYPES:
        raise ValidationError(f"Неизвестный тип связи: {e.get('type')!r}")
    if e.get("source") == e.get("target"):
        raise ValidationError("Нельзя связать узел с самим собой")
    for k in ("source", "target"):
        if not conn.execute("SELECT 1 FROM nodes WHERE id = ?", (e.get(k),)).fetchone():
            raise ValidationError(f"Связь {e['id']}: узел {e.get(k)!r} не найден")
    w = validate_edge_weight(e["type"], e.get("weight", 1))
    return {"id": e["id"], "source": e["source"], "target": e["target"], "type": e["type"], "weight": w,
            "comment": e.get("comment") or "", "origin": e.get("origin") or "user", "created": e.get("created") or now_ms()}


def validate_graph(conn: sqlite3.Connection) -> None:
    """Проверяет целостность итогового состояния графа, независимо от способа записи."""
    nodes = {n["id"]: n for n in list_nodes(conn)}
    seen_edges: set[tuple[str, str, str]] = set()
    parents: dict[str, str] = {}
    adjacency = {"part": {}, "requires": {}}
    indegree = {"part": {}, "requires": {}}

    for e in list_edges(conn):
        source, target, etype = e["source"], e["target"], e["type"]
        if source not in nodes or target not in nodes:
            raise ValidationError(f"Связь {e['id']}: отсутствует исходный или целевой узел")
        validate_edge_types(nodes[source]["type"], nodes[target]["type"], etype)
        validate_edge_weight(etype, e.get("weight", 1))
        key = (source, target, etype)
        if key in seen_edges:
            raise ValidationError("Такая связь уже есть")
        seen_edges.add(key)
        if etype == "part":
            if source in parents:
                raise ValidationError(f"У узла {source!r} может быть только один родитель по связи «часть»")
            parents[source] = target
        if etype in adjacency:
            adjacency[etype].setdefault(source, []).append(target)
            indegree[etype][target] = indegree[etype].get(target, 0) + 1
            indegree[etype].setdefault(source, indegree[etype].get(source, 0))

    for etype, adj in adjacency.items():
        degree = indegree[etype]
        queue = deque(nid for nid in set(degree) | set(adj) if degree.get(nid, 0) == 0)
        visited = 0
        while queue:
            nid = queue.popleft()
            visited += 1
            for target in adj.get(nid, []):
                degree[target] -= 1
                if degree[target] == 0:
                    queue.append(target)
        if visited != len(set(degree) | set(adj)):
            label = "иерархии" if etype == "part" else "зависимостей"
            raise ValidationError(f"Получится цикл в {label}")

    invalid_check = conn.execute(
        """SELECT c.node_id FROM checks c JOIN nodes n ON n.id=c.node_id
           WHERE n.type NOT IN ('action', 'habit') LIMIT 1"""
    ).fetchone()
    if invalid_check:
        raise ValidationError(f"Отметки выполнения допустимы только для действий и привычек: {invalid_check[0]}")
    invalid_metric = conn.execute(
        """SELECT m.metric_id FROM metric_values m JOIN nodes n ON n.id=m.metric_id
           WHERE n.type != 'metric' LIMIT 1"""
    ).fetchone()
    if invalid_metric:
        raise ValidationError(f"Значения можно записывать только для узлов типа «метрика»: {invalid_metric[0]}")


def upsert_edge(conn: sqlite3.Connection, e: dict) -> None:
    row = edge_basic_check(conn, e)
    conn.execute("""INSERT INTO edges (id, source, target, type, weight, comment, origin, created)
                    VALUES (:id, :source, :target, :type, :weight, :comment, :origin, :created)
                    ON CONFLICT(id) DO UPDATE SET source=excluded.source, target=excluded.target, type=excluded.type,
                    weight=excluded.weight, comment=excluded.comment, origin=excluded.origin""", row)


def _reach(conn: sqlite3.Connection, start: str, goal: str, etype: str) -> bool:
    adj: dict[str, list[str]] = {}
    for r in conn.execute("""SELECT e.source, e.target FROM edges e JOIN nodes a ON a.id = e.source JOIN nodes b ON b.id = e.target
                             WHERE e.type = ? AND a.archived = 0 AND b.archived = 0""", (etype,)):
        adj.setdefault(r[0], []).append(r[1])
    seen, q = set(), deque([start])
    while q:
        x = q.popleft()
        if x == goal:
            return True
        if x in seen:
            continue
        seen.add(x)
        q.extend(adj.get(x, []))
    return False


def validate_new_edge(conn: sqlite3.Connection, source: str, target: str, etype: str, weight: Any = 1) -> None:
    """Проверяет новую связь против действующего графа; окончательная проверка — validate_graph."""
    a, b = get_node(conn, source), get_node(conn, target)
    if not a or not b:
        raise ValidationError("Узел не найден")
    if source == target:
        raise ValidationError("Нельзя связать узел с самим собой")
    validate_edge_types(a["type"], b["type"], etype)
    validate_edge_weight(etype, weight)
    if conn.execute("SELECT 1 FROM edges WHERE source=? AND target=? AND type=?", (source, target, etype)).fetchone():
        raise ValidationError("Такая связь уже есть")
    if etype == "part" and _reach(conn, target, source, "part"):
        raise ValidationError("Получится цикл в иерархии")
    if etype == "requires" and _reach(conn, target, source, "requires"):
        raise ValidationError("Получится цикл зависимостей")


def list_edges(conn: sqlite3.Connection) -> list[dict]:
    return [edge_from_row(r) for r in conn.execute("SELECT * FROM edges ORDER BY created, id")]


# ---------------------------------------------------------------- журнал изменений
def add_log(conn: sqlite3.Connection, label: str, ids: list[str] | None = None, origin: str = "user", t: int | None = None) -> None:
    conn.execute("INSERT INTO change_log (t, label, ids, origin) VALUES (?, ?, ?, ?)",
                 (t or now_ms(), str(label)[:500], json.dumps(ids or [], ensure_ascii=False), origin or "user"))


# ---------------------------------------------------------------- открытия дня
def list_discoveries(conn: sqlite3.Connection, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
    sql = "SELECT * FROM discoveries WHERE 1=1"
    params = []
    if date_from is not None:
        sql += " AND date >= ?"; params.append(date_from)
    if date_to is not None:
        sql += " AND date <= ?"; params.append(date_to)
    links = {}
    for r in conn.execute("SELECT discovery_id, node_id FROM discovery_nodes ORDER BY node_id"):
        links.setdefault(r["discovery_id"], []).append(r["node_id"])
    return [{"id": r["id"], "date": r["date"], "text": r["text"], "source": r["source"],
             "application": r["application"], "t": r["t"], "updated": r["updated"],
             "nodeIds": links.get(r["id"], [])}
            for r in conn.execute(sql + " ORDER BY date DESC, t DESC, id", params)]


def upsert_discovery(conn: sqlite3.Connection, item: dict) -> None:
    if not isinstance(item, dict):
        raise ValidationError("Открытие должно быть объектом")
    ident = item.get("id")
    if not isinstance(ident, str) or not ident or len(ident) > 64:
        raise ValidationError("Некорректный идентификатор открытия")
    date = item.get("date")
    try:
        if not isinstance(date, str) or dt.date.fromisoformat(date).isoformat() != date:
            raise ValueError()
    except ValueError:
        raise ValidationError("Некорректная дата открытия") from None
    content = {}
    for field, limit in (("text", 20000), ("source", 2000), ("application", 4000)):
        v = item.get(field, "")
        if not isinstance(v, str) or len(v) > limit:
            raise ValidationError("Некорректный текст открытия")
        content[field] = v.strip()
    if not content["text"]:
        raise ValidationError("Текст открытия не должен быть пустым")
    t, updated = item.get("t", now_ms()), item.get("updated", now_ms())
    if type(t) is not int or type(updated) is not int or not 0 < t <= updated <= 9223372036854775807:
        raise ValidationError("Некорректное время записи открытия")
    ids = item.get("nodeIds", [])
    if not isinstance(ids, list) or not all(isinstance(n, str) and n for n in ids):
        raise ValidationError("Связанные элементы открытия должны быть списком идентификаторов")
    for nid in set(ids):
        _require_node(conn, nid, "открытия")
    conn.execute(
        "INSERT INTO discoveries (id, date, text, source, application, t, updated) VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET date=excluded.date, text=excluded.text, source=excluded.source, "
        "application=excluded.application, updated=excluded.updated",
        (ident, date, content["text"], content["source"], content["application"], t, updated))
    conn.execute("DELETE FROM discovery_nodes WHERE discovery_id = ?", (ident,))
    conn.executemany("INSERT INTO discovery_nodes (discovery_id, node_id) VALUES (?, ?)",
                     [(ident, nid) for nid in sorted(set(ids))])


# ---------------------------------------------------------------- свободные входящие записи
def list_inbox(conn: sqlite3.Connection) -> list[dict]:
    links: dict[str, list[str]] = {}
    for row in conn.execute("SELECT inbox_id,node_id FROM inbox_nodes ORDER BY node_id"):
        links.setdefault(row["inbox_id"], []).append(row["node_id"])
    out = []
    for row in conn.execute("SELECT id,text,t,updated,date,type FROM inbox ORDER BY t DESC,id"):
        item = {k: row[k] for k in ("id","text","t","updated")}
        if row["date"] is not None:
            item["date"] = row["date"]
        if row["type"] is not None:
            item["type"] = row["type"]
        if row["id"] in links:
            item["nodeIds"] = links[row["id"]]
        out.append(item)
    return out


def apply_inbox(conn: sqlite3.Connection, changes: dict) -> int:
    if not isinstance(changes, dict):
        raise ValidationError("Изменения Inbox должны быть объектом")
    up, delete = changes.get("upsert", []), changes.get("delete", [])
    if not isinstance(up, list) or not isinstance(delete, list):
        raise ValidationError("Некорректный список входящих записей")
    def valid_id(value):
        return isinstance(value, str) and 0 < len(value) <= 64
    for ident in delete:
        if not valid_id(ident):
            raise ValidationError("Некорректный идентификатор входящей записи")
        conn.execute("DELETE FROM inbox WHERE id = ?", (ident,))
    for item in up:
        if not isinstance(item, dict) or not valid_id(item.get("id")):
            raise ValidationError("Некорректная входящая запись")
        text = item.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 20000:
            raise ValidationError("Введите непустую входящую запись до 20000 символов")
        t, updated = item.get("t"), item.get("updated")
        if type(t) is not int or type(updated) is not int or not 0 < t <= updated <= 9223372036854775807:
            raise ValidationError("Некорректное время входящей записи")
        previous = conn.execute("SELECT t,date,type FROM inbox WHERE id = ?", (item["id"],)).fetchone()
        if previous is not None and (previous["t"] != t):
            raise ValidationError("Время создания входящей записи нельзя изменить")
        date = item.get("date", previous["date"] if previous else None)
        if date is not None:
            try:
                if not isinstance(date, str) or dt.date.fromisoformat(date).isoformat() != date:
                    raise ValueError()
            except ValueError:
                raise ValidationError("Некорректная дата записи") from None
        kind = item.get("type", previous["type"] if previous else None)
        if kind is not None and (not isinstance(kind, str) or kind not in JOURNAL_TYPES):
            raise ValidationError("Неизвестная категория записи")
        ids = item.get("nodeIds")
        if "nodeIds" in item:
            if not isinstance(ids, list) or not all(isinstance(n,str) and n for n in ids):
                raise ValidationError("Связанные элементы должны быть списком идентификаторов")
            for nid in set(ids):
                _require_node(conn,nid,"записи")
        conn.execute(
            "INSERT INTO inbox (id,text,t,updated,date,type) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET text=excluded.text,updated=excluded.updated,date=excluded.date,type=excluded.type",
            (item["id"],text.strip(),t,updated,date,kind))
        if "nodeIds" in item:
            conn.execute("DELETE FROM inbox_nodes WHERE inbox_id=?",(item["id"],))
            conn.executemany("INSERT INTO inbox_nodes (inbox_id,node_id) VALUES (?,?)",
                             [(item["id"],nid) for nid in sorted(set(ids))])
    return len(up) + len(delete)


# ---------------------------------------------------------------- полное состояние (формат интерфейса)
def load_state(conn: sqlite3.Connection) -> dict:
    checks = {f"{r['date']}|{r['node_id']}": {"result": r["result"], "t": r["t"] or 0}
              for r in conn.execute("SELECT * FROM checks")}
    mv: dict[str, dict[str, float]] = {}
    for r in conn.execute("SELECT * FROM metric_values"):
        mv.setdefault(r["metric_id"], {})[r["date"]] = r["value"]
    journal = {}
    journal_nodes = {}
    for link in conn.execute("SELECT date, node_id FROM journal_nodes ORDER BY node_id"):
        journal_nodes.setdefault(link["date"], []).append(link["node_id"])
    for r in conn.execute("SELECT * FROM journal"):
        j = {"text": r["text"], "t": r["t"] or 0}
        if r["type"] and r["type"] != "entry":
            j["type"] = r["type"]
        tags = json.loads(r["tags"] or "[]")
        if tags:
            j["tags"] = tags
        if journal_nodes.get(r["date"]):
            j["nodeIds"] = journal_nodes[r["date"]]
        journal[r["date"]] = j
    reviews = {r["week"]: json.loads(r["data"]) for r in conn.execute("SELECT * FROM reviews")}
    log = [{"t": r["t"], "label": r["label"], "ids": json.loads(r["ids"]), "origin": r["origin"]}
           for r in conn.execute("SELECT * FROM change_log ORDER BY t DESC, id DESC LIMIT ?", (LOG_LIMIT,))]
    srow = conn.execute("SELECT value FROM settings WHERE key = 'app'").fetchone()
    app_settings = json.loads(srow["value"]) if srow else {}
    if isinstance(app_settings, dict):
        app_settings.pop("overviewLayout", None)
    return {"version": 1, "nodes": list_nodes(conn), "edges": list_edges(conn), "checks": checks,
            "metricValues": mv, "journal": journal, "discoveries": list_discoveries(conn), "inbox": list_inbox(conn), "reviews": reviews, "log": log,
            "settings": app_settings}


def apply_sync(conn: sqlite3.Connection, ops: dict) -> dict:
    """Пакет изменений от интерфейса. Выполняется целиком в одной транзакции (вызывающий открывает её)."""
    if not isinstance(ops, dict):
        raise ValidationError("Ожидался объект с изменениями")
    stats = {"nodes": 0, "edges": 0, "checks": 0, "metrics": 0, "journal": 0, "log": 0}
    nodes, edges = ops.get("nodes") or {}, ops.get("edges") or {}
    for n in nodes.get("upsert") or []:
        upsert_node(conn, n); stats["nodes"] += 1
    for eid in edges.get("delete") or []:
        conn.execute("DELETE FROM edges WHERE id = ?", (eid,)); stats["edges"] += 1
    for nid in nodes.get("delete") or []:
        conn.execute("DELETE FROM nodes WHERE id = ?", (nid,)); stats["nodes"] += 1
    for e in edges.get("upsert") or []:
        upsert_edge(conn, e); stats["edges"] += 1

    ch = ops.get("checks") or {}
    for key in ch.get("delete") or []:
        d, _, nid = str(key).partition("|")
        conn.execute("DELETE FROM checks WHERE date = ? AND node_id = ?", (d, nid)); stats["checks"] += 1
    for key, v in (ch.get("upsert") or {}).items():
        d, _, nid = str(key).partition("|")
        if v.get("result") not in CHECK_RESULTS:
            raise ValidationError(f"Неизвестный результат отметки: {v.get('result')!r}")
        _require_node(conn, nid, "отметки")
        conn.execute("INSERT OR REPLACE INTO checks (date, node_id, result, t) VALUES (?, ?, ?, ?)", (d, nid, v["result"], v.get("t") or 0))
        stats["checks"] += 1

    mv = ops.get("metricValues") or {}
    for mid, d in mv.get("delete") or []:
        conn.execute("DELETE FROM metric_values WHERE metric_id = ? AND date = ?", (mid, d)); stats["metrics"] += 1
    for mid, d, val in mv.get("upsert") or []:
        _require_node(conn, mid, "метрики")
        try:
            val = float(val)
        except (TypeError, ValueError):
            raise ValidationError("Значение метрики должно быть числом") from None
        conn.execute("INSERT OR REPLACE INTO metric_values (metric_id, date, value) VALUES (?, ?, ?)", (mid, d, val)); stats["metrics"] += 1

    jr = ops.get("journal") or {}
    for d in jr.get("delete") or []:
        conn.execute("DELETE FROM journal WHERE date = ?", (d,)); stats["journal"] += 1
    for d, v in (jr.get("upsert") or {}).items():
        jt = v.get("type") or "entry"
        if jt not in JOURNAL_TYPES:
            raise ValidationError(f"Неизвестный тип записи журнала: {jt!r}")
        tags = v.get("tags") or []
        if not isinstance(tags, list) or not all(isinstance(x, str) for x in tags):
            raise ValidationError("Теги записи журнала должны быть списком строк")
        node_ids = v.get("nodeIds", [])
        if not isinstance(node_ids, list) or not all(isinstance(n, str) and n for n in node_ids):
            raise ValidationError("Связанные элементы записи должны быть списком идентификаторов узлов")
        for nid in set(node_ids):
            _require_node(conn, nid, "записи журнала")
        conn.execute("INSERT OR REPLACE INTO journal (date, text, t, type, tags) VALUES (?, ?, ?, ?, ?)",
                     (d, str(v.get("text", "")), v.get("t") or now_ms(), jt, json.dumps(tags, ensure_ascii=False)))
        conn.executemany("INSERT INTO journal_nodes (date, node_id) VALUES (?, ?)",
                         [(d, nid) for nid in sorted(set(node_ids))])
        stats["journal"] += 1

    ds = ops.get("discoveries") or {}
    for ident in ds.get("delete") or []:
        conn.execute("DELETE FROM discoveries WHERE id = ?", (ident,))
    for item in ds.get("upsert") or []:
        upsert_discovery(conn, item)

    if "inbox" in ops:
        stats["inbox"] = apply_inbox(conn, ops["inbox"])

    rv = ops.get("reviews") or {}
    for w in rv.get("delete") or []:
        conn.execute("DELETE FROM reviews WHERE week = ?", (w,))
    for w, v in (rv.get("upsert") or {}).items():
        conn.execute("INSERT OR REPLACE INTO reviews (week, data) VALUES (?, ?)", (w, json.dumps(v, ensure_ascii=False)))

    if isinstance(ops.get("settings"), dict):
        app_settings = dict(ops["settings"])
        app_settings.pop("overviewLayout", None)
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('app', ?)", (json.dumps(app_settings, ensure_ascii=False, separators=(",", ":")),))

    for entry in ops.get("log") or []:
        add_log(conn, entry.get("label", ""), entry.get("ids"), entry.get("origin", "user"), entry.get("t")); stats["log"] += 1

    validate_graph(conn)
    return stats


def _require_node(conn: sqlite3.Connection, nid: str, what: str) -> None:
    if not conn.execute("SELECT 1 FROM nodes WHERE id = ?", (nid,)).fetchone():
        raise ValidationError(f"Для {what} указан несуществующий узел {nid!r}")


def replace_all(conn: sqlite3.Connection, state: dict) -> dict:
    """Полная замена данных (импорт JSON). Связи с отсутствующими узлами пропускаются."""
    if not isinstance(state.get("nodes"), list) or not isinstance(state.get("edges"), list):
        raise ValidationError("В файле нет списков nodes и edges")
    for t in ("change_log", "reviews", "inbox", "discoveries", "journal", "metric_values", "checks", "edges", "nodes", "settings"):
        conn.execute(f"DELETE FROM {t}")
    ids = {n.get("id") for n in state["nodes"]}
    skipped = sum(1 for e in state["edges"] if e.get("source") not in ids or e.get("target") not in ids)
    ops = {
        "nodes": {"upsert": state["nodes"]},
        "edges": {"upsert": [e for e in state["edges"] if e.get("source") in ids and e.get("target") in ids]},
        "checks": {"upsert": {k: v for k, v in (state.get("checks") or {}).items() if k.partition("|")[2] in ids}},
        "metricValues": {"upsert": [[m, d, v] for m, vals in (state.get("metricValues") or {}).items() if m in ids for d, v in vals.items()]},
        "journal": {"upsert": state.get("journal") or {}},
        "discoveries": {"upsert": state.get("discoveries") or []},
        "inbox": {"upsert": state.get("inbox", [])},
        "reviews": {"upsert": state.get("reviews") or {}},
        "settings": state.get("settings") or {},
        "log": list(reversed(state.get("log") or [])),
    }
    stats = apply_sync(conn, ops)
    stats["skippedEdges"] = skipped
    return stats


def counts(conn: sqlite3.Connection) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]
    return {"nodes": q("SELECT COUNT(*) FROM nodes WHERE archived = 0"), "archived": q("SELECT COUNT(*) FROM nodes WHERE archived = 1"),
            "edges": q("SELECT COUNT(*) FROM edges"), "checks": q("SELECT COUNT(*) FROM checks"),
            "metricValues": q("SELECT COUNT(*) FROM metric_values"), "journal": q("SELECT COUNT(*) FROM journal"),
            "log": q("SELECT COUNT(*) FROM change_log")}
