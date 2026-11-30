"""Память ИИ в базе: история разговоров, конспекты недель, векторы для поиска по смыслу, очередь «сделать дома»."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import sqlite3
from array import array

from ..repo import now_ms


def fingerprint(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- разговоры
def add_message(conn: sqlite3.Connection, role: str, mode: str, content: str, meta: dict | None = None, conv: str = "main", t: int | None = None) -> None:
    conn.execute("INSERT INTO ai_messages (t, conv, role, mode, content, meta) VALUES (?, ?, ?, ?, ?, ?)",
                 (t or now_ms(), conv, role, mode, content, json.dumps(meta or {}, ensure_ascii=False)))


def history(conn: sqlite3.Connection, limit: int = 50, conv: str = "main") -> list[dict]:
    rows = conn.execute("SELECT * FROM ai_messages WHERE conv = ? ORDER BY id DESC LIMIT ?", (conv, limit)).fetchall()
    return [{"id": r["id"], "t": r["t"], "role": r["role"], "mode": r["mode"], "content": r["content"], "meta": json.loads(r["meta"])} for r in reversed(rows)]


def last_message_time(conn: sqlite3.Connection, conv: str = "main") -> int | None:
    r = conn.execute("SELECT MAX(t) FROM ai_messages WHERE conv = ? AND role = 'assistant'", (conv,)).fetchone()
    return r[0] if r and r[0] else None


# ---------------------------------------------------------------- конспекты
def week_start(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def get_summary(conn: sqlite3.Connection, key: str) -> dict | None:
    r = conn.execute("SELECT * FROM ai_summaries WHERE key = ?", (key,)).fetchone()
    return {"key": r["key"], "t": r["t"], "source": r["source"], "text": r["text"]} if r else None


def put_summary(conn: sqlite3.Connection, key: str, source: str, text: str) -> None:
    conn.execute("INSERT OR REPLACE INTO ai_summaries (key, t, source, text) VALUES (?, ?, ?, ?)", (key, now_ms(), source, text))


def journal_entries(conn: sqlite3.Connection, date_from: str, date_to: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM journal WHERE date >= ? AND date <= ? ORDER BY date", (date_from, date_to)).fetchall()
    links = {}
    for link in conn.execute(
        "SELECT j.date, n.id, n.title FROM journal_nodes j JOIN nodes n ON n.id = j.node_id "
        "WHERE j.date >= ? AND j.date <= ? ORDER BY n.id", (date_from, date_to)
    ):
        links.setdefault(link["date"], []).append({"id": link["id"], "title": link["title"]})
    return [{"date": r["date"], "type": r["type"] or "entry", "tags": json.loads(r["tags"] or "[]"),
             "text": r["text"], **({"relatedNodes": links[r["date"]]} if r["date"] in links else {})}
            for r in rows]


# ---------------------------------------------------------------- векторы
def _pack(vec: list[float]) -> bytes:
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return array("f", (x / n for x in vec)).tobytes()   # храним нормированными: косинус = скалярное произведение


def _unpack(blob: bytes) -> array:
    a = array("f"); a.frombytes(blob); return a


def stale_items(conn: sqlite3.Connection, items: list[tuple[str, str, str]], model: str) -> list[tuple[str, str, str, str]]:
    """items: (kind, ref, text) → те, у кого нет вектора или текст изменился: (kind, ref, text, hash)."""
    have = {(r["kind"], r["ref"]): (r["hash"], r["model"]) for r in conn.execute("SELECT kind, ref, hash, model FROM ai_embeddings")}
    out = []
    for kind, ref, text in items:
        h = fingerprint(text)
        if have.get((kind, ref)) != (h, model):
            out.append((kind, ref, text, h))
    return out


def store_vectors(conn: sqlite3.Connection, rows: list[tuple[str, str, str, str]], vectors: list[list[float]], model: str) -> None:
    for (kind, ref, _text, h), vec in zip(rows, vectors):
        conn.execute("INSERT OR REPLACE INTO ai_embeddings (kind, ref, model, hash, vec) VALUES (?, ?, ?, ?, ?)", (kind, ref, model, h, _pack(vec)))


def drop_missing(conn: sqlite3.Connection, kind: str, refs: set[str]) -> None:
    for (ref,) in conn.execute("SELECT ref FROM ai_embeddings WHERE kind = ?", (kind,)).fetchall():
        if ref not in refs:
            conn.execute("DELETE FROM ai_embeddings WHERE kind = ? AND ref = ?", (kind, ref))


def search(conn: sqlite3.Connection, kind: str, query_vec: list[float], model: str, k: int = 5) -> list[tuple[str, float]]:
    q = _unpack(_pack(query_vec))
    scored = []
    for r in conn.execute("SELECT ref, vec FROM ai_embeddings WHERE kind = ? AND model = ?", (kind, model)):
        v = _unpack(r["vec"])
        if len(v) == len(q):
            scored.append((r["ref"], sum(a * b for a, b in zip(q, v))))
    return sorted(scored, key=lambda x: -x[1])[:k]


def index_size(conn: sqlite3.Connection) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT kind, COUNT(*) FROM ai_embeddings GROUP BY kind")}


# ---------------------------------------------------------------- очередь «сделать дома»
def queue_add(conn: sqlite3.Connection, mode: str, text: str, params: dict | None = None) -> int:
    cur = conn.execute("INSERT INTO ai_queue (t, mode, text, params) VALUES (?, ?, ?, ?)", (now_ms(), mode, text, json.dumps(params or {}, ensure_ascii=False)))
    return cur.lastrowid


def queue_list(conn: sqlite3.Connection, status: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM ai_queue", []
    if status:
        sql += " WHERE status = ?"; args.append(status)
    return [{"id": r["id"], "t": r["t"], "mode": r["mode"], "text": r["text"], "params": json.loads(r["params"]), "status": r["status"], "result": r["result"]}
            for r in conn.execute(sql + " ORDER BY id", args)]


def queue_set(conn: sqlite3.Connection, qid: int, status: str, result: str = "") -> None:
    conn.execute("UPDATE ai_queue SET status = ?, result = ? WHERE id = ?", (status, result, qid))


# ---------------------------------------------------------------- подсказки ИИ
def _sugg(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "t": r["t"], "title": r["title"], "reason": r["reason"], "source": r["source"], "src": json.loads(r["src"]),
            "commands": json.loads(r["commands"]), "status": r["status"], "until": r["until"]}


def sugg_add(conn: sqlite3.Connection, title: str, reason: str, source: str, src: dict, commands: list) -> int:
    cur = conn.execute("INSERT INTO ai_suggestions (t, key, title, reason, source, src, commands) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (now_ms(), fingerprint(" ".join(title.lower().split())), title, reason, source,
                        json.dumps(src, ensure_ascii=False), json.dumps(commands, ensure_ascii=False)))
    return cur.lastrowid


def sugg_active(conn: sqlite3.Connection, today: str) -> list[dict]:
    """Новые подсказки и отложенные, у которых подошёл срок."""
    rows = conn.execute("SELECT * FROM ai_suggestions WHERE status = 'new' OR (status = 'snoozed' AND until <= ?) ORDER BY id", (today,))
    return [_sugg(r) for r in rows]


def sugg_known(conn: sqlite3.Connection) -> tuple[set[str], list[str], list[str]]:
    """(отпечатки всех прежних подсказок, заголовки отклонённых, заголовки принятых) — чтобы не повторяться."""
    rows = conn.execute("SELECT key, title, status FROM ai_suggestions ORDER BY id DESC LIMIT 300").fetchall()
    return ({r["key"] for r in rows}, [r["title"] for r in rows if r["status"] == "rejected"][:25], [r["title"] for r in rows if r["status"] == "accepted"][:15])


def sugg_set(conn: sqlite3.Connection, sid: int, status: str, until: str | None = None) -> bool:
    cur = conn.execute("UPDATE ai_suggestions SET status = ?, until = ?, decided = ? WHERE id = ?", (status, until, now_ms(), sid))
    return cur.rowcount > 0


def sugg_stats(conn: sqlite3.Connection) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM ai_suggestions GROUP BY status")}
