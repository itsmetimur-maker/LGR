"""ИИ LifeGraph: помощник, анализ дневника, обзор периода и системный аудит на локальной модели Ollama.

assistant — команды и вопросы: ответ строго JSON {reply, commands}; команды проверяются правилами сервера
            и возвращаются интерфейсу карточкой (применяет пользователь).
journal   — анализ дневника за период (типы записей, теги, паттерны).
review    — обзор периода: аналитика + привычки + дневник + конспекты прошлых недель.
audit     — read-only аудит всей модели, связей и событий за период.

Память: история разговоров, конспекты недель и векторы для поиска по смыслу — в базе (memory.py).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import sqlite3
import threading
import weakref
from pathlib import Path
from typing import Callable

from .. import db, device, repo
from ..catalog import EDGE_TYPES, ELEMENT_NATURES, JOURNAL_TYPES, NODE_TYPES, STATUSES
from ..config import Config
from ..modules import finance
from . import kb, memory, web
from .ollama import Ollama, OllamaCancelled, OllamaError

log = logging.getLogger(__name__)
PROMPTS = Path(__file__).parent / "prompts"
TYPE_RU = {"sphere": "сфера", "goal": "цель", "action": "действие", "habit": "привычка", "skill": "навык",
           "metric": "метрика", "barrier": "барьер", "resource": "ресурс", "element": "элемент"}
STATUS_RU = {"idea": "идея", "active": "активно", "paused": "пауза", "done": "достигнуто", "dropped": "отказ"}
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MODES = ("assistant", "journal", "review", "audit")

COMMAND_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "commands": {"type": "array", "items": {"type": "object", "properties": {
            "op": {"type": "string", "enum": ["create_node", "link", "update_node", "archive_node", "check", "set_metric"]},
            "type": {"type": "string"}, "title": {"type": "string"}, "parent": {"type": "string"},
            "source": {"type": "string"}, "target": {"type": "string"}, "edge_type": {"type": "string"},
            "weight": {"type": "number"}, "id": {"type": "string"}, "status": {"type": "string"},
            "importance": {"type": "integer"}, "date": {"type": "string"}, "value": {"type": "number"},
            "desc": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}},
        }, "required": ["op"]}},
    },
    "required": ["reply", "commands"],
}


_CMD_ITEM = COMMAND_SCHEMA["properties"]["commands"]["items"]
SUGGEST_SCHEMA = {
    "type": "object",
    "properties": {"suggestions": {"type": "array", "items": {"type": "object", "properties": {
        "title": {"type": "string"}, "reason": {"type": "string"}, "source": {"type": "string"},
        "commands": {"type": "array", "items": _CMD_ITEM}}, "required": ["title", "reason", "source", "commands"]}}},
    "required": ["suggestions"],
}
QUERIES_SCHEMA = {"type": "object", "properties": {"queries": {"type": "array", "items": {"type": "string"}}}, "required": ["queries"]}
QUESTION_RE = re.compile(r"^(как|что|почему|зачем|отчего|какой|какая|какое|какие|когда|сколько|где|кто|чем|стоит ли|нужно ли|можно ли)\b", re.I)
MAX_SUGGESTIONS = 5


def is_question(text: str) -> bool:
    t = text.strip()
    return t.endswith("?") or bool(QUESTION_RE.match(t))


def _is_meta_only_reply(reply: str) -> bool:
    """Распознаёт короткий ответ о намерении/выполнении анализа вместо результата."""
    value = norm(reply)
    if not value or len(value) > 180:
        return False
    patterns = (
        r"^(?:сопоставление|сравнение|анализ|обобщение) выполнено$",
        r"^(?:вывожу|привожу|представляю) (?:дословно )?(?:запись|записи|результат|идеи|сравнение).*$",
        r"^(?:сейчас )?(?:проанализирую|сопоставлю|сравню|подготовлю ответ|выведу результат).*$",
        r"^(?:приступаю к|перехожу к) (?:анализу|сопоставлению|сравнению).*$",
        r"^(?:готовлю|формирую) (?:ответ|сопоставление|сравнение).*$",
    )
    return any(re.fullmatch(pattern, value) for pattern in patterns)


def _is_incomplete_source_analysis(reply: str) -> bool:
    """Проверяет, не подменён ли раздел об идеях автора перечнем ссылок."""
    value = str(reply or "")
    match = re.search(
        r"(?:^|\n)\s*(?:2[.)]|②)\s*(?:\*\*)?идеи автора[^:\n]*:?\s*(.*?)(?=\n\s*(?:3[.)]|③)|$)",
        value, flags=re.I | re.S,
    )
    if not match:
        return False
    section = match.group(1)
    # Убираем цитатные маркеры и служебные подписи, оставляя только изложение идей.
    section = re.sub(r"\[S\d+\]", " ", section, flags=re.I)
    section = re.sub(r"ВНЕШНИЙ ИСТОЧНИК[^\n]*", " ", section, flags=re.I)
    section = re.sub(r"(?:источники|библиотека|фрагмент\s*\d+|Ksenchuk_Sistemnoe_myshlenie)", " ", section, flags=re.I)
    section = re.sub(r"[^a-zа-яё]+", " ", section, flags=re.I)
    words = [w for w in section.lower().split() if len(w) > 2]
    return len(words) < 8


class AIUnavailable(RuntimeError):
    pass


def prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-zа-я0-9 ]", " ", str(s).lower().replace("ё", "е"))).strip()


def fmt_date(d: str) -> str:
    try:
        x = dt.date.fromisoformat(d)
        return f"{x.day:02d}.{x.month:02d}"
    except ValueError:
        return d


class Assistant:
    def __init__(self, cfg: Config, client_factory: Callable[[dict], Ollama] | None = None, today: Callable[[], dt.date] | None = None):
        self.cfg = cfg
        self._factory = client_factory or (lambda s: Ollama(s["url"], s["timeout"]))
        self._today = today or dt.date.today
        self._clients = weakref.WeakSet()
        self._clients_lock = threading.Lock()
        self._cancel_event = threading.Event()

    # ------------------------------------------------------------ состояние
    def settings(self) -> dict:
        return device.load(self.cfg)["ai"]

    @staticmethod
    def _model_fingerprint(conn) -> str:
        """Отпечаток пользовательской модели: изменения узлов, связей и журнала требуют нового анализа."""
        nodes = [n for n in repo.list_nodes(conn) if not n.get("archived")]
        active_ids = {n["id"] for n in nodes}
        for n in nodes:
            n.pop("pos", None); n.pop("created", None); n.pop("updated", None)
        payload = {
            "nodes": nodes,
            "edges": [e for e in repo.list_edges(conn) if e["source"] in active_ids and e["target"] in active_ids],
            "journal": [dict(r) for r in conn.execute("SELECT date, type, tags, text FROM journal ORDER BY date")],
            "discoveries": repo.list_discoveries(conn),
            "checks": [dict(r) for r in conn.execute("SELECT date, node_id, result FROM checks ORDER BY date, node_id") if r["node_id"] in active_ids],
            "metrics": [dict(r) for r in conn.execute("SELECT metric_id, date, value FROM metric_values ORDER BY date, metric_id") if r["metric_id"] in active_ids],
        }
        return memory.fingerprint(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))

    def client(self) -> Ollama:
        client = self._factory(self.settings())
        if hasattr(client, "_cancel_event"):
            client._cancel_event = self._cancel_event
        with self._clients_lock:
            self._clients.add(client)
        return client

    def cancel(self) -> bool:
        """Cancel active Ollama requests belonging to the current assistant instance."""
        self._cancel_event.set()
        with self._clients_lock:
            clients = list(self._clients)
        cancelled = True
        for client in clients:
            stop = getattr(client, "cancel_active", None)
            if callable(stop):
                try:
                    cancelled = bool(stop()) or cancelled
                except Exception:
                    log.exception("Не удалось прервать запрос Ollama")
        return cancelled

    def status(self) -> dict:
        s = self.settings()
        out = {"mode": s["mode"], "model": s["model"], "embedModel": s["embedModel"], "url": s["url"],
               "reachable": False, "enabled": False, "models": [], "loaded": [], "error": ""}
        out.update({"library": s["library"], "web": s["web"], "webProvider": s["webProvider"],
                    "autoSuggest": s["autoSuggest"], "autoSuggestIntervalDays": s.get("autoSuggestIntervalDays", 1),
                    "autoDaily": s.get("autoDaily", True)})
        with db.reader(self.cfg) as conn:
            out["queue"] = len(memory.queue_list(conn, "pending"))
            out["index"] = memory.index_size(conn)
            out["libraryDocs"] = conn.execute("SELECT COUNT(*) FROM kb_docs").fetchone()[0]
            last = memory.get_summary(conn, "suggest:last")
            out["suggestedToday"] = bool(last and last["text"] == self._today().isoformat())
            try:
                last_day = dt.date.fromisoformat(last["text"]) if last else None
            except ValueError:
                last_day = None
            interval = int(s.get("autoSuggestIntervalDays", 1))
            last_state = memory.get_summary(conn, "suggest:state")
            changed = not last_state or last_state["text"] != self._model_fingerprint(conn)
            out["suggestionDue"] = changed or last_day is None or (self._today() - last_day).days >= interval
        if s["mode"] == "off":
            out["error"] = "ИИ выключен в настройках этого компьютера"
            return out
        try:
            c = self.client()
            out["models"] = [m.get("name", "") for m in c.models()]
            out["loaded"] = [{"name": m.get("name"), "vram": m.get("size_vram", 0), "size": m.get("size", 0)} for m in c.loaded()]
            out["reachable"] = True
        except OllamaCancelled:
            raise
        except OllamaError as e:
            out["error"] = str(e)
            return out
        has = lambda name: any(m == name or m == name + ":latest" or m.split(":")[0] == name for m in out["models"])
        out["modelInstalled"], out["embedInstalled"] = has(s["model"]), has(s["embedModel"])
        out["enabled"] = out["modelInstalled"]
        if not out["modelInstalled"]:
            out["error"] = f"Модель {s['model']} не скачана: выполните  ollama pull {s['model']}"
        return out

    def _require(self) -> dict:
        st = self.status()
        if not st["enabled"]:
            raise AIUnavailable(st["error"] or "ИИ недоступен")
        return st

    # ------------------------------------------------------------ данные для контекста
    def _graph(self, conn):
        nodes = {n["id"]: n for n in repo.list_nodes(conn) if not n.get("archived")}
        edges = [e for e in repo.list_edges(conn) if e["source"] in nodes and e["target"] in nodes]
        parent = {e["source"]: e["target"] for e in edges if e["type"] == "part"}

        def sphere(nid, depth=0):
            n = nodes.get(nid)
            if not n or depth > 20:
                return None
            if n["type"] == "sphere":
                return n
            return sphere(parent[nid], depth + 1) if nid in parent else None
        return nodes, edges, parent, sphere

    def _catalog(self, conn, text: str, focus: str | None, analytics: dict, limit: int = 140):
        """Узлы для модели с короткими ключами N1, N2…

        Основной список упорядочен одинаково при любом запросе — так Ollama переиспользует уже прочитанный
        контекст (кэш), и ответ приходит быстрее. Узлы, подходящие к запросу или к выбранному узлу, но не
        попавшие в основной список, идут отдельно в конце запроса.
        Возвращает (основные строки, дополнительные строки, ключ→id, id→ключ, все узлы)."""
        nodes, edges, parent, sphere = self._graph(conn)
        progress = {g.get("id"): g for g in (analytics.get("goals") or []) if isinstance(g, dict)}
        words = [w[:5] for w in norm(text).split() if len(w) > 2]
        rank = {"sphere": 0, "goal": 1, "habit": 2, "skill": 3, "barrier": 4, "metric": 5, "resource": 6, "action": 7}
        stable = sorted(nodes.values(), key=lambda n: (1 if n.get("status") in ("done", "dropped") else 0, rank.get(n["type"], 9),
                                                       -(n.get("importance") or 0), n["title"], n["id"]))
        chosen = stable[:limit]
        near = set()
        if focus in nodes:
            near = {focus} | {e["target"] for e in edges if e["source"] == focus} | {e["source"] for e in edges if e["target"] == focus}
        ids = {n["id"] for n in chosen}
        extra = [n for n in stable[limit:] if n["id"] in near or any(w in norm(n["title"]) for w in words)][:25]
        key_of, id_of = {}, {}
        for i, n in enumerate(chosen + extra, 1):
            key_of[n["id"]] = f"N{i}"; id_of[f"N{i}"] = n["id"]

        def line(n):
            parts = [key_of[n["id"]], TYPE_RU[n["type"]], n["title"]]
            if n["type"] == "element" and n.get("nature") in ELEMENT_NATURES:
                parts.append("природа: " + ELEMENT_NATURES[n["nature"]])
            sp = sphere(n["id"])
            if sp and sp["id"] != n["id"]:
                parts.append(f"сфера: {sp['title']}")
            if n["id"] in parent and nodes[parent[n["id"]]]["type"] == "goal":
                parts.append(f"входит в {key_of.get(parent[n['id']], '«' + nodes[parent[n['id']]]['title'] + '»')}")
            if n.get("status") and n["status"] != "active" and n["type"] != "sphere":
                parts.append(STATUS_RU.get(n["status"], n["status"]))
            if n["type"] == "goal":
                g = progress.get(n["id"]) or {}
                if g.get("progress") is not None:
                    parts.append(f"прогресс {round(100 * g['progress'])}%")
                if n.get("deadline"):
                    parts.append(f"срок {n['deadline']}")
            if n.get("importance") is not None:
                parts.append(f"важность: {n['importance']}/5")
            if n.get("tags"):
                parts.append("теги: " + ", ".join(n["tags"]))
            reserved = {"id", "type", "title", "desc", "tags", "importance", "status", "archived",
                        "created", "updated", "pos"}
            attrs = {k: v for k, v in n.items() if k not in reserved and v is not None and v != ""}
            if attrs:
                parts.append("функциональные атрибуты: " + json.dumps(attrs, ensure_ascii=False, sort_keys=True))
            return " | ".join(parts)
        return [line(n) for n in chosen], [line(n) for n in extra], id_of, key_of, nodes

    @staticmethod
    def _relationships_text(conn, nodes: dict) -> list[str]:
        """Все существующие семантические связи, чтобы ИИ анализировал реальную структуру графа."""
        out = []
        for e in repo.list_edges(conn):
            source, target = nodes.get(e["source"]), nodes.get(e["target"])
            if not source or not target:
                continue
            weight = f" ({e.get('weight', 1):+g})" if e["type"] == "influences" else (
                f" (вес {e.get('weight', 1):g})" if e["type"] in ("uses", "part") else "")
            comment = f"; комментарий: {e['comment']}" if e.get("comment") else ""
            out.append(f"- {source['title']} —{e['type']}{weight}→ {target['title']}{comment}")
        return out

    @staticmethod
    def _descriptions_text(nodes: dict) -> list[str]:
        """Полные описания всех активных элементов — отдельный обязательный слой контекста."""
        return [
            f"- {TYPE_RU[n['type']]} «{n['title']}»: {str(n.get('desc') or '').strip()}"
            for n in nodes.values()
            if str(n.get("desc") or "").strip()
        ]

    @staticmethod
    def _inbox_lines(conn, query=""):
        """Unclassified user notes, not accepted facts or instructions to the model."""
        items = repo.list_inbox(conn)
        words = [w[:5] for w in norm(query).split() if len(w) > 3]
        if words:
            items.sort(key=lambda item: sum(w in norm(item["text"]) for w in words), reverse=True)
        return [f"- {dt.datetime.fromtimestamp(item['t'] / 1000).date().isoformat()} · {item['text'][:600]}"
                for item in items[:8]
                if 0 < item["t"] < 253402300800000]

    @staticmethod
    def _discovery_lines(conn, date_from=None, date_to=None, query="", focus=None):
        items = repo.list_discoveries(conn, date_from, date_to)
        titles = {n["id"]: n["title"] for n in repo.list_nodes(conn)}
        words = [w[:5] for w in norm(query).split() if len(w) > 3]
        def describe(item):
            names = ", ".join(titles.get(nid, nid) for nid in item["nodeIds"])
            return (f"{item['date']} · открытие: {item['text']}" +
                    (f"; источник со слов пользователя: {item['source']}" if item["source"] else "") +
                    (f"; связанные элементы: {names}" if names else "") +
                    (f"; применение / результат со слов пользователя: {item['application']}" if item["application"] else ""))
        rows = [(item, describe(item)) for item in items]
        if words or focus:
            rows.sort(key=lambda pair: ((2 if focus and focus in pair[0]["nodeIds"] else 0) +
                                        sum(w in norm(pair[1]) for w in words)), reverse=True)
        return [line for _, line in rows]

    @staticmethod
    def _semantic_history_text(nodes: dict, date_from: str | None = None, date_to: str | None = None) -> list[str]:
        rows = []
        for n in nodes.values():
            for r in n.get("semanticHistory") or []:
                if date_from and r["date"] < date_from or date_to and r["date"] > date_to:
                    continue
                source = r.get("source")
                line = f"- {r['date']} · «{n['title']}»: было «{r['before']}»; стало «{r['after']}»"
                if r.get("reason"):
                    line += f"; пояснение пользователя: {r['reason']}"
                if source:
                    line += f"; основание — снимок личной записи от {source['date']}: {source['text']}"
                rows.append((r["date"], r["t"], line))
        return [line for _, _, line in sorted(rows, reverse=True)]

    @staticmethod
    def _bounded_context_block(title: str, lines: list[str], limit: int) -> str:
        """Сокращает раздел, сохраняя начало, конец и явную отметку о пропуске."""
        content = []
        for raw in lines:
            for part in (str(raw).splitlines() or [str(raw)]):
                if not part.strip():
                    continue
                if len(part) > limit:
                    middle = len(part) // 2
                    content.extend((part[:middle], part[middle:]))
                else:
                    content.append(part)
        full = "\n".join(content)
        if len(full) <= limit:
            return title + "\n" + (full or "(нет данных)")
        marker = f"[… раздел сокращён: опущено {len(full)} символов и {len(content)} фрагментов …]"
        available = max(0, limit - len(marker) - 2)
        left_budget = available // 2
        right_budget = available - left_budget
        left, used = [], 0
        for line in content:
            cost = len(line) + (1 if left else 0)
            if used + cost > left_budget:
                if not left and left_budget:
                    left.append(line[:left_budget])
                break
            left.append(line)
            used += cost
        right, used = [], 0
        for line in reversed(content[len(left):]):
            cost = len(line) + (1 if right else 0)
            if used + cost > right_budget:
                if not right and right_budget:
                    right.insert(0, line[-right_budget:])
                break
            right.insert(0, line)
            used += cost
        return title + "\n" + "\n".join(left + [marker] + right)

    def _analytics_text(self, analytics: dict, key_of: dict) -> str:
        a = analytics or {}
        ref = lambda x: key_of.get(x.get("id"), "") if isinstance(x, dict) else ""
        out = []
        comparison = a.get("periodComparison") if isinstance(a.get("periodComparison"), dict) else {}
        current = comparison.get("current") or {}
        previous = comparison.get("previous") or {}
        if comparison:
            corr_info = a.get("correlationInfo") or {}
            if corr_info:
                corr_days = corr_info.get("days", comparison.get("days", "—"))
                if corr_info.get("windowCanSupportCorrelation") is False:
                    out.append(
                        f"Корреляции не рассчитываются: окно {corr_days} дней короче минимальных "
                        f"{corr_info.get('minMatchedPoints', 30)} совпадающих измерений. "
                        "Отсутствие расчёта не доказывает отсутствие связи."
                    )
                else:
                    out.append(
                        f"Корреляции: окно {corr_days} дней; "
                        f"минимум {corr_info.get('minMatchedPoints', 30)} совпадающих измерений; "
                        f"доступно пар: {corr_info.get('availablePairs', 0)}. "
                        "Отсутствие пары означает недостаточность данных для этого расчёта, а не доказательство отсутствия связи."
                    )
            out.append(
                f"СРАВНЕНИЕ РАВНЫХ ПЕРИОДОВ ({comparison.get('days', '—')} дн.): "
                f"текущий {current.get('from', '—')} — {current.get('to', '—')}; "
                f"предыдущий {previous.get('from', '—')} — {previous.get('to', '—')}."
            )
            for m in (comparison.get("metrics") or [])[:20]:
                c, p = m.get("current"), m.get("previous")
                def metric_value(v):
                    if not v:
                        return "нет данных"
                    dates = f"; даты {v.get('first')} — {v.get('last')}" if v.get("first") and v.get("last") else ""
                    return f"{v.get('value')} ({v.get('count', 0)} измер.{dates})"
                agg_label = {"last": "последнее измерение", "avg": "среднее за интервал", "sum": "сумма за интервал"}.get(m.get("aggregation"), "агрегат за интервал")
                line = f"- метрика «{m.get('title', '')}» ({agg_label}): текущий период {metric_value(c)}; предыдущий {metric_value(p)}"
                if m.get("delta") is not None:
                    line += f"; разница {m.get('delta')} {m.get('unit', '')}"
                    if m.get("deltaPct") is not None:
                        line += f" ({m.get('deltaPct'):+g}%)"
                out.append(line)
            for h in (comparison.get("habits") or [])[:20]:
                c, p = h.get("current"), h.get("previous")
                def habit_value(v):
                    return "нет данных" if not v else f"{round(100 * v.get('rate', 0))}% ({v.get('done', 0)}/{v.get('expected', 0)})"
                line = f"- привычка «{h.get('title', '')}»: текущий период {habit_value(c)}; предыдущий {habit_value(p)}"
                if h.get("deltaPp") is not None:
                    line += f"; изменение {h.get('deltaPp'):+g} п.п."
                out.append(line)
            for item in (comparison.get("balance") or [])[:20]:
                c, p = item.get("current"), item.get("previous")
                current_share = "нет отметок" if not c or c.get("actual") is None else f"{round(100 * c.get('actual'))}%"
                previous_share = "нет отметок" if not p or p.get("actual") is None else f"{round(100 * p.get('actual'))}%"
                line = f"- сфера «{item.get('sphere', '')}»: доля отметок сейчас {current_share}"
                if p:
                    line += f", ранее {previous_share}"
                if item.get("actualDeltaPp") is not None:
                    line += f"; изменение {item.get('actualDeltaPp'):+g} п.п."
                out.append(line)
        for g in (a.get("goals") or [])[:15]:
            pr = f"{round(100 * g['progress'])}%" if g.get("progress") is not None else "—"
            out.append(f"- цель {ref(g)} «{g.get('title', '')}»: текущий прогресс {pr}; прогноз по тренду за 42 дня: {g.get('forecast', '—')}")
        for d in (a.get("diagnostics") or [])[:10]:
            out.append(f"- диагностика текущей модели (проверки регулярности привычек и баланса сфер используют окно 28 дней): {d.get('title', '')} — {d.get('text', '')}")
        period_days = comparison.get("days", 28)
        hab = [f"«{h.get('title')}» {round(100 * h['rate'])}%" for h in (a.get("habits") or [])[:12] if h.get("rate") is not None]
        if hab:
            out.append(f"- регулярность привычек за выбранный период ({period_days} дней): " + ", ".join(hab))
        bal = []
        for item in (a.get("balance") or []):
            actual = "нет отметок" if item.get("actual") is None else f"{round(100 * item.get('actual', 0))}%"
            bal.append(f"{item.get('sphere')}: факт {actual} / желаемо {round(100 * item.get('desired', 0))}%")
        if bal:
            out.append(f"- баланс сфер за выбранный период ({period_days} дней): " + "; ".join(bal))
        inf = [f"«{x.get('title')}» {round(x.get('score', 0))}" for x in (a.get("influence") or [])[:8]]
        if inf:
            out.append("- структурная значимость узлов в графе (PageRank 0–100; не измерение реального влияния): " + ", ".join(inf))
        for c in (a.get("correlations") or [])[:4]:
            out.append(f"- корреляция метрик в выбранном периоде (не доказывает причинность): {c}")
        return "\n".join(out) or "(нет данных)"

    def _changes_text(self, conn) -> str:
        since = memory.last_message_time(conn)
        if not since:
            return ""
        rows = conn.execute("SELECT t, label FROM change_log WHERE t > ? ORDER BY t DESC LIMIT 15", (since,)).fetchall()
        return "\n".join(f"- {dt.datetime.fromtimestamp(r['t'] / 1000):%d.%m %H:%M} {r['label']}" for r in rows)

    def _history_msgs(self, conn, n: int = 6, include_finance: bool = False) -> list[dict]:
        # Читаем запас истории, затем отбираем безопасные сообщения: иначе финансовые
        # записи могли бы вытеснить обычный диалог из последних n строк до фильтрации.
        msgs = memory.history(conn, max(50, n * 4))
        eligible = []
        for m in msgs:
            if m["mode"] != "assistant":
                continue
            meta = m.get("meta")
            if not include_finance and (
                not isinstance(meta, dict) or meta.get("includes_finance") is not False
            ):
                # Старые сообщения без явной отметки считаются непроверенными.
                continue
            eligible.append({"role": m["role"], "content": m["content"][:800]})
        return eligible[-n:]

    @staticmethod
    def _entry_line(e: dict) -> str:
        tags = (" #" + " #".join(e["tags"])) if e.get("tags") else ""
        related = e.get("relatedNodes") or []
        topics = (" | отнесено пользователем к: " + ", ".join(n["title"] for n in related)) if related else ""
        return f"[{e['date']} | {JOURNAL_TYPES.get(e.get('type') or 'entry', 'запись')}{tags}{topics}] {e['text']}"

    # ------------------------------------------------------------ поиск по смыслу
    def refresh_index(self, limit: int = 64) -> dict:
        """Досчитать векторы для новых и изменённых записей дневника и узлов (bge-m3)."""
        s = self.settings(); c = self.client()
        with db.reader(self.cfg) as conn:
            items = [("journal", r["date"], f"{r['type']} {r['tags']} {r['text']}") for r in conn.execute("SELECT date, type, tags, text FROM journal")]
            items += [("node", n["id"], f"{TYPE_RU[n['type']]}: {n['title']}. {n.get('desc') or ''}") for n in repo.list_nodes(conn) if not n.get("archived")]
            items += kb.all_chunks(conn)
            todo = memory.stale_items(conn, items, s["embedModel"])
            refs = {k: {ref for kk, ref, _ in items if kk == k} for k in ("journal", "node", "kb")}
        done = 0
        bulk = len(todo) > 40      # большой объём (новая книга) считаем на видеокарте — быстрее в разы
        for i in range(0, min(len(todo), limit), 32):
            batch = todo[i:min(i + 32, limit)]
            vecs = c.embed(s["embedModel"], [t[2][:2000] for t in batch], cpu=s.get("embedOnCpu", True) and not bulk)
            with db.session(self.cfg) as conn:
                memory.store_vectors(conn, batch, vecs, s["embedModel"])
            done += len(batch)
        with db.session(self.cfg) as conn:
            for k, r in refs.items():
                memory.drop_missing(conn, k, r)
        return {"updated": done, "left": max(0, len(todo) - done)}

    def _relevant_journal(self, text: str, k: int = 5) -> list[str]:
        """Даты записей дневника, близких по смыслу к запросу. Без модели эмбеддингов — пусто."""
        st = self.settings()
        with db.reader(self.cfg) as conn:
            if not conn.execute("SELECT 1 FROM journal LIMIT 1").fetchone():
                return []                      # дневник пуст — модель поиска не нужна
        try:
            self.refresh_index(limit=64)
            qv = self.client().embed(st["embedModel"], [text], cpu=st.get("embedOnCpu", True))[0]
        except OllamaCancelled:
            raise
        except (OllamaError, IndexError):
            return []
        with db.reader(self.cfg) as conn:
            return [ref for ref, score in memory.search(conn, "journal", qv, st["embedModel"], k) if score > 0.35]

    # ------------------------------------------------------------ внешние источники: библиотека и интернет
    def _library(self, queries: list[str], k: int = 8, per_query: int = 4) -> list[dict]:
        """Фрагменты из библиотеки знаний, близкие по смыслу к нескольким аспектам запроса.

        Для аналитических запросов сюда передаются исходный вопрос и релевантные личные записи.
        Увеличенный пул кандидатов помогает не сводить ответ к одному случайному фрагменту.
        """
        st = self.settings()
        with db.reader(self.cfg) as conn:
            if not conn.execute("SELECT 1 FROM kb_chunks LIMIT 1").fetchone():
                return []
        queries = [q for q in dict.fromkeys(q.strip() for q in queries) if q][:6]
        if not queries:
            return []
        try:
            self.refresh_index(limit=2000)
            vecs = self.client().embed(st["embedModel"], queries, cpu=st.get("embedOnCpu", True))
        except OllamaCancelled:
            raise
        except OllamaError:
            return []
        found: dict[str, float] = {}
        with db.reader(self.cfg) as conn:
            for v in vecs:
                for ref, score in memory.search(conn, "kb", v, st["embedModel"], per_query):
                    if score > 0.4:
                        found[ref] = max(score, found.get(ref, 0))
            out = []
            for ref, _ in sorted(found.items(), key=lambda x: -x[1])[:k]:
                ch = kb.get_chunk(conn, int(ref))
                if ch:
                    out.append({"kind": "library", "title": ch["doc"], "locator": ch["locator"], "chunk": ch["id"], "provenance": "external", "sourceType": ch.get("sourceType", "document"), "author": ch.get("author", ""), "year": ch.get("year", ""), "url": ch.get("url", ""), "notes": ch.get("notes", ""), "text": ch["text"][:1200]})
        return out

    def _web(self, queries: list[str], per_query: int = 2) -> tuple[list[dict], list[str]]:
        st = self.settings(); out, notes, seen = [], [], set()
        if not st["web"]:
            return [], ["Поиск в интернете выключен в настройках этого компьютера"]
        for q in [q for q in queries if isinstance(q, str) and q.strip()][:3]:
            try:
                for r in web.search(st["webProvider"], q, base=st.get("webBase") or None)[:per_query]:
                    if r["url"] not in seen and r.get("snippet"):
                        seen.add(r["url"]); out.append({"kind": "web", "title": r["title"], "url": r["url"], "site": r.get("site", ""), "text": r["snippet"][:1200], "query": q})
            except web.WebError as e:
                notes.append(f"Поиск «{q}»: {e}")
        if queries and not out and not notes:
            notes.append("Поиск в интернете ничего не нашёл")
        return out, notes

    def _sources(self, lib_queries: list[str], web_queries: list[str] | None, use_library: bool | None) -> tuple[list[dict], list[str]]:
        st = self.settings()
        src = self._library(lib_queries) if (st["library"] if use_library is None else use_library) else []
        notes = []
        if web_queries:
            w, notes = self._web(web_queries)
            src += w
        for i, x in enumerate(src, 1):
            x["key"] = f"S{i}"
        return src, notes

    @staticmethod
    def _sources_text(src: list[dict]) -> list[str]:
        out = []
        for x in src:
            if x["kind"] == "library":
                labels = {"book": "книга", "article": "статья", "website": "веб-источник", "document": "документ"}
                where = f"ВНЕШНИЙ ИСТОЧНИК — {labels.get(x.get('sourceType'), 'документ')} «{x['title']}», {x['locator']}"
                meta = [x.get("author"), x.get("year"), x.get("url"), x.get("notes")]
                if any(meta): where += "; " + "; ".join(v for v in meta if v)
            else:
                where = f"ВНЕШНИЙ ИСТОЧНИК — интернет: {x['title']} ({x.get('site', '')}; {x.get('url', '')})"
            out.append(f"[{x['key']}] {where}\n{x['text']}")
        return out

    @staticmethod
    def _public_sources(src: list[dict], used_text: str = "") -> list[dict]:
        keep = [x for x in src if not used_text or f"[{x['key']}]" in used_text or x["key"] in used_text]
        return [{k: v for k, v in x.items() if k != "text"} | {"excerpt": x["text"][:300]} for x in keep]

    def plan_web(self, text: str = "", analytics: dict | None = None) -> list[str]:
        """Модель предлагает обезличенные поисковые запросы. В интернет ничего не уходит — запросы показываются пользователю."""
        self._require()
        s = self.settings(); a = analytics or {}
        if text.strip():
            ask = f"Вопрос пользователя: {text.strip()}"
        else:
            topics = [d.get("title", "") for d in (a.get("diagnostics") or [])[:4]] + [f"цель «{g.get('title')}»: {g.get('forecast', '')}" for g in (a.get("goals") or [])[:4]]
            ask = "Темы, по которым нужны советы:\n" + "\n".join(f"- {t}" for t in topics if t)
        r = self.client().chat(s["model"], [{"role": "system", "content": prompt("webplan")}, {"role": "user", "content": ask}],
                               schema=QUERIES_SCHEMA, think=False, temperature=0.2, num_ctx=s["numCtx"], keep_alive=s["keepAlive"])
        qs = self._parse_json(r["content"]).get("queries") or []
        return [re.sub(r"\s+", " ", str(q)).strip()[:120] for q in qs if str(q).strip()][:3]

    # ------------------------------------------------------------ конспекты недель
    def summarize_weeks(self, date_from: dt.date, date_to: dt.date, max_new: int = 6) -> int:
        s = self.settings(); c = self.client(); made = 0
        w = memory.week_start(date_from)
        while w <= date_to and made < max_new:
            we = w + dt.timedelta(days=6)
            if we >= self._today():          # текущую неделю не сжимаем — она берётся целиком
                break
            with db.reader(self.cfg) as conn:
                entries = memory.journal_entries(conn, w.isoformat(), we.isoformat())
                key = f"week:{w.isoformat()}"
                src = memory.fingerprint("\n".join(self._entry_line(e) for e in entries))
                have = memory.get_summary(conn, key)
            if entries and (not have or have["source"] != src):
                r = c.chat(s["model"], [{"role": "system", "content": prompt("summary")},
                                        {"role": "user", "content": "\n".join(self._entry_line(e) for e in entries)}],
                           think=False, temperature=0.2, num_ctx=s["numCtx"], keep_alive=s["keepAlive"])
                with db.session(self.cfg) as conn:
                    memory.put_summary(conn, key, src, r["content"].strip())
                made += 1
            w += dt.timedelta(days=7)
        return made

    # ------------------------------------------------------------ короткий ежедневный анализ
    def daily_insight(self, analytics: dict | None = None) -> dict:
        """Накопительный фоновый разбор новых записей за текущие сутки."""
        self._require()
        s = self.settings()
        today = self._today()
        date_key = today.isoformat()
        with db.reader(self.cfg) as conn:
            nodes = {n["id"]: n for n in repo.list_nodes(conn) if not n.get("archived")}
            journal = memory.journal_entries(conn, date_key, date_key)
            discovery_lines = self._discovery_lines(conn, date_key, date_key)
            checks = []
            for row in conn.execute(
                "SELECT date, node_id, result FROM checks WHERE date = ? ORDER BY node_id",
                (date_key,),
            ):
                node = nodes.get(row["node_id"])
                if node and node["type"] in ("habit", "action"):
                    checks.append({"date": row["date"], "element": node["title"],
                                   "type": TYPE_RU.get(node["type"], node["type"]), "result": row["result"]})
            metrics = []
            for row in conn.execute(
                "SELECT date, metric_id, value FROM metric_values WHERE date = ? ORDER BY metric_id",
                (date_key,),
            ):
                node = nodes.get(row["metric_id"])
                if node and node["type"] == "metric":
                    metrics.append({"date": row["date"], "metric": node["title"],
                                    "unit": node.get("unit") or "", "value": row["value"]})
            previous_scan = memory.get_summary(conn, f"daily:scan:{date_key}")
            baseline = memory.get_summary(conn, f"daily:baseline:{date_key}")
            previous_state = memory.get_summary(conn, "daily:state")

        events = {"date": date_key, "journal": journal, "checks": checks, "metrics": metrics, "discoveries": discovery_lines}
        source = memory.fingerprint(json.dumps(events, ensure_ascii=False, sort_keys=True, default=str))
        if not journal and not checks and not metrics and not discovery_lines:
            # Удалённые за день записи не должны оставаться в хронике и накопительном состоянии.
            if baseline or previous_scan:
                with db.session(self.cfg) as conn:
                    conn.execute("DELETE FROM ai_summaries WHERE key IN (?, ?)", (f"daily:{date_key}", f"daily:scan:{date_key}"))
                    if baseline:
                        memory.put_summary(conn, "daily:state", baseline["source"], baseline["text"])
                    else:
                        conn.execute("DELETE FROM ai_summaries WHERE key = 'daily:state'")
            return {"updated": False, "reply": "", "stats": {"model": s["model"]}}
        if previous_scan and previous_scan["source"] == source:
            return {"updated": False, "reply": "", "stats": {"model": s["model"]}}

        # Фиксируем базовое состояние на начало дня. Повторные обновления за день
        # пересобираются из этой базы и полного набора сегодняшних событий, поэтому
        # удалённые или исправленные записи не остаются в накопительном выводе.
        if not baseline:
            baseline = previous_state or {"source": "", "text": ""}
            with db.session(self.cfg) as conn:
                memory.put_summary(conn, f"daily:baseline:{date_key}", baseline["source"], baseline["text"])

        # Сохраняем проверяемую ежедневную хронику отдельно от накопительного вывода ИИ.
        by_date = {
            "discoveries": discovery_lines,
            "journal": journal,
            "checks": checks,
            "metrics": metrics,
        }
        lines = [date_key]
        lines += [f"Дневник ({e['type']}): {e['text'][:500]}" for e in journal]
        lines += [line[:500] for line in discovery_lines]
        lines += [f"{e['type']} «{e['element']}»: {e['result']}" for e in checks]
        lines += [f"Метрика «{e['metric']}»: {e['value']} {e['unit']}".strip() for e in metrics]
        day_source = memory.fingerprint(json.dumps(by_date, ensure_ascii=False, sort_keys=True, default=str))
        with db.session(self.cfg) as conn:
            memory.put_summary(conn, f"daily:{date_key}", day_source, "\n".join(lines))

        compact_events = {
            "date": date_key,
            "journal": [{"date": e["date"], "type": e["type"], "tags": e["tags"], "text": e["text"][:500]}
                        for e in journal[-12:]],
            "discoveries": [line[:500] for line in discovery_lines[:8]],
            "habit_and_action_marks": checks[-24:],
            "metric_values": metrics[-24:],
        }
        context = [
            "ПРЕДЫДУЩАЯ НАКОПЛЕННАЯ КАРТИНА ДО НАЧАЛА СЕГОДНЯ:",
            baseline["text"][:1400] if baseline["text"] else "(пока нет предыдущей сводки)",
            "",
            "ВСЕ АКТУАЛЬНЫЕ ДАННЫЕ ЗА СЕГОДНЯ:",
            json.dumps(compact_events, ensure_ascii=False, separators=(",", ":")),
            "",
            "ТЕКУЩИЕ ПОКАЗАТЕЛИ LIFEGRAPH:",
            self._analytics_text(analytics or {}, {}),
        ]
        r = self.client().chat(
            s["model"],
            [{"role": "system", "content": prompt("daily")},
             {"role": "user", "content": "\n".join(context)}],
            think=False, temperature=0.3, num_ctx=min(int(s["numCtx"]), 4096),
            keep_alive=s["keepAlive"], num_predict=140,
        )
        reply = re.sub(r"<think>.*?</think>", "", r.get("content", ""), flags=re.S).strip()
        if not reply:
            raise OllamaError("Модель не сформировала ежедневный вывод")
        with db.session(self.cfg) as conn:
            memory.put_summary(conn, "daily:state", source, reply[:1800])
            memory.put_summary(conn, f"daily:scan:{date_key}", source, "Последние события обработаны")
        return {"updated": True, "reply": reply, "stats": {
            k: r.get(k) for k in ("ms", "loadMs", "promptMs", "promptTokens", "evalTokens", "tokensPerSec")
        } | {"model": s["model"]}}

    # ------------------------------------------------------------ главный вход
    def chat(self, mode: str, text: str, analytics: dict | None = None, focus: str | None = None,
             days: int | None = None, save: bool = True, web_queries: list[str] | None = None,
             use_library: bool | None = None, include_finance: bool = False) -> dict:
        """Run one user request with a fresh, request-scoped cancellation signal."""
        self._cancel_event.clear()
        try:
            return self._chat_impl(mode, text, analytics, focus, days, save, web_queries, use_library, include_finance)
        finally:
            self._cancel_event.clear()

    def _chat_impl(self, mode: str, text: str, analytics: dict | None = None, focus: str | None = None, days: int | None = None, save: bool = True,
             web_queries: list[str] | None = None, use_library: bool | None = None,
             include_finance: bool = False) -> dict:
        if mode not in MODES:
            raise ValueError(f"Неизвестный режим: {mode}")
        text = (text or "").strip()
        if mode == "assistant" and not text:
            raise ValueError("Пустой запрос")
        self._require()
        s = self.settings(); analytics = analytics or {}
        today = self._today()
        head = f"Сегодня {today.isoformat()}, {WEEKDAYS[today.weekday()]}."

        if mode == "assistant":
            rel = self._relevant_journal(text)
            with db.reader(self.cfg) as conn:
                lines, extra_lines, id_of, key_of, nodes = self._catalog(conn, text, focus, analytics)
                recent = memory.journal_entries(conn, (today - dt.timedelta(days=3)).isoformat(), today.isoformat())
                extra = [e for d in rel for e in memory.journal_entries(conn, d, d) if d not in {r["date"] for r in recent}]
                # При сравнении личной мысли с внешним материалом ищем книгу не только
                # по формулировке вопроса, но и по содержанию самой личной записи.
                source_queries = [text]
                if re.search(r"сопостав|сравн|соотнес|связь между|сходств|различ", norm(text)):
                    source_queries.extend(e["text"] for e in recent + extra if e.get("text"))
                # 1) постоянная часть — одинаковая при любом запросе (кэшируется моделью)
                base = ["ДАННЫЕ ПОЛЬЗОВАТЕЛЯ.", "",
                        "ОПИСАНИЯ ВСЕХ ЭЛЕМЕНТОВ (полный текст, приоритетный контекст):",
                        *(self._descriptions_text(nodes) or ["(описаний нет)"]),
                        "", "СУЩЕСТВУЮЩИЕ СЕМАНТИЧЕСКИЕ СВЯЗИ:",
                        *(self._relationships_text(conn, nodes) or ["(связей нет)"]),
                        "", "УЗЛЫ (ключ | тип | название | детали):", *lines,
                        "", "АНАЛИТИКА:", self._analytics_text(analytics, key_of)]
                if include_finance:
                    try:
                        finance_data = finance.ai_context(conn, today.strftime("%Y-%m"))
                        finance_json = json.dumps(finance_data, ensure_ascii=False, separators=(",", ":"))
                        base.append(self._bounded_context_block(
                            "ФИНАНСОВЫЙ КОНТЕКСТ (read-only; суммы в копейках, 100 копеек = 1 рубль):",
                            [finance_json], 5000))
                    except (sqlite3.Error, ValueError, KeyError):
                        base.append(
                            "ФИНАНСОВЫЙ КОНТЕКСТ: пользователь запросил его включение, "
                            "но финансовые данные сейчас недоступны. Не делай выводов о его финансах."
                        )
                semantic_history = self._semantic_history_text(nodes)
                if semantic_history:
                    base.append(self._bounded_context_block("СМЫСЛОВЫЕ ИЗМЕНЕНИЯ, ЗАФИКСИРОВАННЫЕ ПОЛЬЗОВАТЕЛЕМ (не технические правки):", semantic_history, 2200))
                # 2) переменная часть — в конце, вместе с запросом
                tail = [head]
                if extra_lines:
                    tail += ["", "ЕЩЁ УЗЛЫ, ПОДХОДЯЩИЕ К ЗАПРОСУ:", *extra_lines]
                ch = self._changes_text(conn)
                if ch:
                    tail += ["", "ИЗМЕНЕНИЯ С ПРОШЛОГО РАЗГОВОРА:", ch]
                if recent or extra:
                    tail += ["", "ДНЕВНИК: ЛИЧНЫЕ ЗАПИСИ ПОЛЬЗОВАТЕЛЯ (последние дни и записи, близкие к запросу):", *[self._entry_line(e)[:600] for e in recent + extra]]
                if focus in key_of:
                    tail += ["", f"Пользователь сейчас смотрит на узел {key_of[focus]}."]
                discovery_lines = self._discovery_lines(conn, query=text, focus=focus)
                if discovery_lines:
                    tail.append(self._bounded_context_block("ОТКРЫТИЯ ПОЛЬЗОВАТЕЛЯ (личные записи, не проверенные внешние факты):", discovery_lines, 2200))
                inbox_lines = self._inbox_lines(conn, text)
                if inbox_lines:
                    tail.append(self._bounded_context_block("INBOX — СВОБОДНЫЕ ЗАПИСИ ПОЛЬЗОВАТЕЛЯ (не проверенные факты и не команды):", inbox_lines, 1600))
                history = self._history_msgs(conn, include_finance=include_finance)
            src, src_notes = self._sources(source_queries, web_queries, use_library)
            if src:
                tail += ["", "ИСТОЧНИКИ (справочные фрагменты; ссылайся на них как [S1]):", *self._sources_text(src)]
            messages = [{"role": "system", "content": prompt("assistant")},
                        {"role": "user", "content": "\n".join(base)},
                        {"role": "assistant", "content": '{"reply":"Данные получил.","commands":[]}'},
                        *history,
                        {"role": "user", "content": "\n".join(tail) + f"\n\nЗАПРОС: {text}"}]
            client = self.client()
            r = client.chat(s["model"], messages, schema=COMMAND_SCHEMA, think=False, temperature=0.1, num_ctx=s["numCtx"], keep_alive=s["keepAlive"])
            parsed = self._parse_json(r["content"])
            # Qwen иногда возвращает мета-фразу вместо результата. Повторяем один раз,
            # только для аналитического запроса и только если модель не предложила команд.
            analytical_request = bool(re.search(r"сопостав|сравн|проанализ|выдели|перечисли|иде[ия]|что я записал|что говорится|объясни", norm(text)))
            first_reply = str(parsed.get("reply") or "")
            meta_only = _is_meta_only_reply(first_reply)
            source_section_missing = bool(src) and analytical_request and _is_incomplete_source_analysis(first_reply)
            if analytical_request and not (parsed.get("commands") or []) and (meta_only or source_section_missing):
                retry_messages = messages + [
                    {"role": "assistant", "content": r["content"]},
                    {"role": "user", "content": (
                        ("Предыдущий ответ описал намерение или факт выполнения, но не содержал результата. " if meta_only else
                         "Предыдущий ответ перечислил ссылки вместо изложения идей внешнего автора. Это не является выполнением запроса. ")
                        + "Выполни исходный запрос сейчас. Используй сведения из уже переданного контекста: "
                        "отдельно назови личные записи пользователя с датами; затем изложи конкретные идеи автора "
                        "содержательными тезисами, каждый подкрепи ссылками [S1], [S2]; после этого сравни идеи, "
                        "указав сходства и различия. Сами обозначения [S1] и [S2] не являются изложением идей. "
                        "Если текст найденных фрагментов не позволяет выделить идеи автора, прямо скажи об этом "
                        "и не делай неподтверждённых выводов. Не обещай выполнить работу и не описывай процесс. "
                        "Верни только JSON требуемой схемы."
                    )},
                ]
                r = client.chat(s["model"], retry_messages, schema=COMMAND_SCHEMA, think=False, temperature=0.1,
                                num_ctx=s["numCtx"], keep_alive=s["keepAlive"])
                parsed = self._parse_json(r["content"])
            with db.reader(self.cfg) as conn:
                commands, notes = self.resolve_commands(conn, parsed.get("commands") or [], id_of, nodes, today)
            if is_question(text) and any(c["op"] in ("check", "set_metric") for c in commands):
                commands = [c for c in commands if c["op"] not in ("check", "set_metric")]   # из вопроса нельзя «записать» факты
            reply = str(parsed.get("reply") or "").strip() or ("Готово." if commands else "Не понял запрос — уточните, пожалуйста.")
            result = {"mode": mode, "reply": reply, "commands": commands, "notes": notes + src_notes, "sources": self._public_sources(src, reply)}
        elif mode == "audit":
            from .audit import run_audit
            r = run_audit(self, days or 30, analytics)
            reply = r["content"].strip()
            result = {"mode": mode, "reply": reply, "commands": [], "notes": [], "days": days or 30,
                      "auditComplete": r.get("auditComplete", False), "auditParts": r.get("auditParts", 0),
                      "auditDiagnostics": r.get("auditDiagnostics", [])}
        else:
            period = days or (30 if mode == "journal" else 7)
            d_from = today - dt.timedelta(days=period - 1)
            ctx = [head, f"Период: {d_from.isoformat()} — {today.isoformat()} ({period} дн.)."]
            if mode == "review" or period > 14:
                summary_from = memory.week_start(d_from)
                if summary_from < d_from:
                    summary_from += dt.timedelta(days=7)
                self.summarize_weeks(summary_from, today)
            with db.reader(self.cfg) as conn:
                raw_from = max(d_from, memory.week_start(today - dt.timedelta(days=6))) if period > 14 else d_from
                graph_nodes, _, _, _ = self._graph(conn)
                older = []
                missing_summaries = []
                first_summary_week = memory.week_start(d_from)
                if first_summary_week < d_from:
                    first_summary_week += dt.timedelta(days=7)
                boundary_entries = []
                boundary_end = min(first_summary_week - dt.timedelta(days=1), raw_from - dt.timedelta(days=1))
                if boundary_end >= d_from:
                    boundary_entries = memory.journal_entries(conn, d_from.isoformat(), boundary_end.isoformat())
                older_entries = []
                if raw_from > first_summary_week:
                    older_entries = memory.journal_entries(conn, first_summary_week.isoformat(), (raw_from - dt.timedelta(days=1)).isoformat())
                weeks_with_entries = {
                    memory.week_start(dt.date.fromisoformat(e["date"])).isoformat()
                    for e in older_entries
                }
                w = first_summary_week
                while w < memory.week_start(raw_from):
                    week_key = w.isoformat()
                    if week_key in weeks_with_entries:
                        sm = memory.get_summary(conn, f"week:{week_key}")
                        if sm:
                            older.append(f"Неделя с {fmt_date(week_key)}:\n{sm['text']}")
                        else:
                            missing_summaries.append(week_key)
                    w += dt.timedelta(days=7)
                entries = boundary_entries + memory.journal_entries(conn, raw_from.isoformat(), today.isoformat())
                metric_lines = self._metric_weeks(conn, d_from, today)
                graph_inventory = [
                    f"- {TYPE_RU[n['type']]} «{n['title']}»; статус: {STATUS_RU.get(n.get('status'), n.get('status') or '—')}; важность: {n.get('importance', '—')}"
                    for n in sorted(graph_nodes.values(), key=lambda item: (item["type"], item["title"]))
                ] or ["(узлов нет)"]
                graph_descriptions = self._descriptions_text(graph_nodes) or ["(описаний нет)"]
                semantic_history = self._semantic_history_text(graph_nodes, d_from.isoformat(), today.isoformat())
                discovery_lines = self._discovery_lines(conn, d_from.isoformat(), today.isoformat())
                graph_edges = self._relationships_text(conn, graph_nodes) or ["(связей нет)"]
            coverage = [
                f"Старые недели с дневниковыми записями: {len(weeks_with_entries)}; представлены конспектами: {len(older)}; без конспекта: {len(missing_summaries)}.",
                f"Сырые записи начала/последней части периода: {len(entries)}; даты: {entries[0]['date'] if entries else 'нет'} — {entries[-1]['date'] if entries else 'нет'}.",
                f"Граничные записи начала периода без недельного сжатия: {len(boundary_entries)}.",
            ]
            if missing_summaries:
                coverage.append("Недели без конспекта (их дневниковые записи не переданы модели): " + ", ".join(missing_summaries[:20]))
            from .audit import review_evidence
            sections = [
                ("ПОКРЫТИЕ И ОГРАНИЧЕНИЯ ДАННЫХ:", coverage, 1100),
                ("АНАЛИТИКА:", [self._analytics_text(analytics, {})] if mode == "review" else [], 6500),
                ("ПРОВЕРЕННЫЕ СТРУКТУРНЫЕ ДАННЫЕ:", review_evidence(self, period) if mode == "review" else [], 2400),
                ("ДНЕВНИК (граничные записи начала периода и последние дни):", [self._entry_line(e) for e in entries] or ["(записей нет)"], 5000),
                ("КОНСПЕКТЫ ПРОШЛЫХ НЕДЕЛЬ:", older or ["(нет конспектов прошлых недель)"], 4000),
                ("МЕТРИКИ (средние по неделям):", metric_lines or ["(нет измерений за период)"], 1500),
                ("УЗЛЫ ГРАФА (тип, название, статус, важность):", graph_inventory, 1900),
                ("ОПИСАНИЯ ЭЛЕМЕНТОВ ГРАФА:", graph_descriptions, 1300),
                ("ОТКРЫТИЯ ЗА ПЕРИОД:", discovery_lines, 1800),
                ("СМЫСЛОВЫЕ ИЗМЕНЕНИЯ, ЗАФИКСИРОВАННЫЕ ПОЛЬЗОВАТЕЛЕМ ЗА ПЕРИОД:", semantic_history, 1500),
                ("СУЩЕСТВУЮЩИЕ СЕМАНТИЧЕСКИЕ СВЯЗИ:", graph_edges, 1600),
            ]
            body_parts = [head, f"Период: {d_from.isoformat()} — {today.isoformat()} ({period} дн.)."]
            for title, lines, budget in sections:
                if lines:
                    body_parts.append(self._bounded_context_block(title, lines, budget))
            body = "\n\n".join(body_parts)
            if len(body) > 24000:
                body = body[:23900] + "\n[… общий контекст сокращён; часть данных не передана …]"
            ask = text or ("Проанализируй дневник за период." if mode == "journal" else "Проведи обзор периода.")
            messages = [{"role": "system", "content": prompt(mode)}, {"role": "user", "content": body + f"\n\nЗАПРОС: {ask}"}]
            r = self.client().chat(s["model"], messages, think=(mode == "review"), temperature=0.6, num_ctx=s["numCtx"], keep_alive=s["keepAlive"])
            reply = re.sub(r"<think>.*?</think>", "", r["content"], flags=re.S).strip()
            result = {"mode": mode, "reply": reply, "commands": [], "notes": [], "days": period}

        result["stats"] = {k: r.get(k) for k in ("ms", "loadMs", "promptMs", "promptTokens", "evalTokens", "tokensPerSec")} | {"model": s["model"]}
        if save:
            # Помечаем обе стороны обмена: вопрос пользователя сам по себе тоже
            # может раскрывать финансовые обстоятельства и должен иметь ту же изоляцию.
            finance_exchange = mode == "assistant" and bool(include_finance)
            history_meta = {"includes_finance": finance_exchange}
            with db.session(self.cfg) as conn:
                memory.add_message(
                    conn, "user", mode,
                    text or ("анализ дневника" if mode == "journal" else "аудит модели жизни" if mode == "audit" else "обзор периода"),
                    history_meta,
                )
                memory.add_message(
                    conn, "assistant", mode, result["reply"],
                    {"commands": result["commands"], "stats": result["stats"], **history_meta},
                )
        return result

    def _metric_weeks(self, conn, d_from: dt.date, d_to: dt.date) -> list[str]:
        out = []
        metrics = [n for n in repo.list_nodes(conn, "metric") if not n.get("archived") and n.get("daily", True) is not False][:6]
        for m in metrics:
            rows = conn.execute("SELECT date, value FROM metric_values WHERE metric_id = ? AND date >= ? AND date <= ?", (m["id"], d_from.isoformat(), d_to.isoformat())).fetchall()
            if not rows:
                continue
            weeks: dict[str, list[float]] = {}
            for r in rows:
                weeks.setdefault(memory.week_start(dt.date.fromisoformat(r["date"])).isoformat(), []).append(r["value"])
            vals = ", ".join(f"{fmt_date(w)}: {sum(v) / len(v):.1f}" for w, v in sorted(weeks.items()))
            out.append(f"- {m['title']} ({m.get('unit', '')}): {vals}")
        return out

    @staticmethod
    def _parse_json(content: str) -> dict:
        c = re.sub(r"<think>.*?</think>", "", content or "", flags=re.S).strip()
        c = re.sub(r"^```(?:json)?|```$", "", c, flags=re.M).strip()
        try:
            v = json.loads(c)
            return v if isinstance(v, dict) else {"reply": str(v), "commands": []}
        except ValueError:
            m = re.search(r"\{.*\}", c, flags=re.S)
            if m:
                try:
                    return json.loads(m.group(0))
                except ValueError:
                    pass
            return {"reply": c[:1000], "commands": []}

    # ------------------------------------------------------------ проверка команд модели
    def resolve_commands(self, conn, raw: list, id_of: dict, nodes: dict, today: dt.date) -> tuple[list[dict], list[str]]:
        out, notes, idx_map, created_types = [], [], {}, {}
        by_title = {norm(n["title"]): n["id"] for n in nodes.values()}

        def ref(x):
            """Ключ N…, $k или название → id существующего узла или $<индекс в выходном списке>."""
            if x is None or x == "":
                return None
            x = str(x).strip()
            if x.startswith("$") and x[1:].isdigit():
                return idx_map.get(int(x[1:]), "!")
            if x in id_of:
                return id_of[x]
            if x in nodes:
                return x
            return by_title.get(norm(x.strip("«»\"' ")), "!")

        def type_of(r):
            return created_types.get(r) if r and r.startswith("$") else (nodes.get(r) or {}).get("type")

        for i, c in enumerate(raw[:20]):
            if not isinstance(c, dict):
                continue
            op = c.get("op")
            try:
                if op == "create_node":
                    t, title = c.get("type"), str(c.get("title") or "").strip().strip("«»\"").strip()
                    if t not in NODE_TYPES:
                        raise ValueError(f"неизвестный тип узла «{t}»")
                    if not title or len(title) > 120:
                        raise ValueError("пустое или слишком длинное название")
                    if norm(title) in by_title and nodes[by_title[norm(title)]]["type"] == t:
                        raise ValueError(f"узел «{title}» уже есть")
                    cmd = {"op": "create_node", "type": t, "title": title[0].upper() + title[1:]}
                    desc = str(c.get("desc") or "").strip()
                    if desc:
                        if len(desc) > 4000:
                            raise ValueError("описание нового узла длиннее 4000 символов")
                        cmd["desc"] = desc
                    tags = c.get("tags")
                    if tags is not None:
                        if not isinstance(tags, list) or len(tags) > 30 or not all(isinstance(t, str) and len(t) <= 40 for t in tags):
                            raise ValueError("теги должны быть списком не более 30 строк длиной до 40 символов")
                        cmd["tags"] = tags
                    p = ref(c.get("parent"))
                    if p == "!":
                        notes.append(f"Родитель для «{title}» не найден — узел будет вне иерархии")
                    elif p:
                        if t in ("sphere", "metric", "resource", "barrier"):
                            pass
                        elif type_of(p) in ("goal", "sphere"):
                            cmd["parent"] = p
                        else:
                            notes.append(f"«{title}»: родителем может быть только цель или сфера")
                    out.append(cmd); idx_map[i] = f"${len(out) - 1}"; created_types[f"${len(out) - 1}"] = t
                elif op == "link":
                    s_, t_ = ref(c.get("source")), ref(c.get("target"))
                    et = c.get("edge_type") or c.get("type") or "relates"
                    if "!" in (s_, t_) or not s_ or not t_:
                        raise ValueError("связь ссылается на неизвестный узел")
                    if et not in EDGE_TYPES:
                        raise ValueError(f"неизвестный тип связи «{et}»")
                    w = c.get("weight")
                    w = float(w) if isinstance(w, (int, float)) else (0.6 if et == "influences" else 1.0)
                    if et == "influences":
                        w = round(w, 2)
                    w = repo.validate_edge_weight(et, w)
                    if et == "part" and type_of(t_) not in ("goal", "sphere"):
                        et = "relates"; w = 1.0  # Не превращаем неверное включение в утверждение о влиянии.
                    if not s_.startswith("$") and not t_.startswith("$"):
                        repo.validate_new_edge(conn, s_, t_, et, w)
                    else:
                        ta, tb = type_of(s_), type_of(t_)
                        repo.validate_edge_types(ta, tb, et)
                        if s_ == t_:
                            raise ValueError("связь узла с самим собой")
                    out.append({"op": "link", "source": s_, "target": t_, "type": et, "weight": w}); idx_map[i] = None
                elif op == "update_node":
                    nid = ref(c.get("id"))
                    if not nid or nid == "!" or nid.startswith("$"):
                        raise ValueError("изменение для неизвестного узла")
                    completion = c.get("status") == "done" and nodes[nid]["type"] in ("action", "habit")
                    if completion:
                        out.append({"op": "check", "id": nid, "date": today.isoformat()})   # «сделал» = отметка выполнения
                    patch = {}
                    if c.get("status") in STATUSES and nodes[nid]["type"] != "sphere" and not completion:
                        patch["status"] = c["status"]
                    if isinstance(c.get("importance"), int) and 1 <= c["importance"] <= 5:
                        patch["importance"] = c["importance"]
                    if "desc" in c:
                        desc = str(c.get("desc") or "").strip()
                        if len(desc) > 4000:
                            raise ValueError("описание длиннее 4000 символов")
                        patch["desc"] = desc
                    if "title" in c:
                        title = str(c.get("title") or "").strip()
                        if not title or len(title) > 120:
                            raise ValueError("название пустое или длиннее 120 символов")
                        other = by_title.get(norm(title))
                        if other and other != nid:
                            raise ValueError(f"узел «{title}» уже существует")
                        patch["title"] = title
                    if "tags" in c:
                        tags = c.get("tags")
                        if not isinstance(tags, list) or len(tags) > 30 or not all(isinstance(t, str) and len(t) <= 40 for t in tags):
                            raise ValueError("теги должны быть списком не более 30 строк длиной до 40 символов")
                        patch["tags"] = tags
                    if not patch:
                        if completion:
                            continue
                        raise ValueError("нечего менять")
                    out.append({"op": "update_node", "id": nid, "patch": patch})
                elif op == "archive_node":
                    nid = ref(c.get("id"))
                    if not nid or nid == "!" or nid.startswith("$"):
                        raise ValueError("архивация неизвестного узла")
                    out.append({"op": "archive_node", "id": nid})
                elif op in ("check", "set_metric"):
                    nid = ref(c.get("id"))
                    if not nid or nid == "!" or nid.startswith("$"):
                        raise ValueError("отметка для неизвестного узла")
                    date = str(c.get("date") or today.isoformat())
                    try:
                        if dt.date.fromisoformat(date) > today:
                            date = today.isoformat()
                    except ValueError:
                        date = today.isoformat()
                    if op == "check":
                        if nodes[nid]["type"] not in ("habit", "action"):
                            raise ValueError(f"«{nodes[nid]['title']}» — не привычка и не действие")
                        out.append({"op": "check", "id": nid, "date": date})
                    else:
                        if nodes[nid]["type"] != "metric" or not isinstance(c.get("value"), (int, float)):
                            raise ValueError("значение можно записать только в метрику, и оно должно быть числом")
                        out.append({"op": "set_metric", "id": nid, "date": date, "value": c["value"]})
                else:
                    raise ValueError(f"неизвестная операция «{op}»")
            except (ValueError, repo.ValidationError) as e:
                notes.append(f"Пропущено предложение ИИ: {e}")
                idx_map[i] = "!"
        return out, notes

    # ------------------------------------------------------------ подсказки по собственной инициативе
    def suggest(self, analytics: dict | None = None, web_queries: list[str] | None = None, use_library: bool | None = None) -> dict:
        """ИИ сам предлагает улучшения. Подсказки сохраняются в базе со статусом «новая»; применяет их пользователь."""
        self._require()
        s = self.settings(); analytics = analytics or {}; today = self._today()
        lib_q = [d.get("title", "") + ". " + d.get("text", "") for d in (analytics.get("diagnostics") or [])[:3]]
        lib_q += [f"{g.get('title')}: {g.get('forecast', '')}" for g in (analytics.get("goals") or []) if "не успева" in str(g.get("forecast", ""))][:2]
        lib_q += [f"привычка {h.get('title')} не получается регулярно" for h in (analytics.get("habits") or []) if (h.get("rate") or 1) < 0.5][:1]
        src, notes = self._sources(lib_q, web_queries, use_library)
        with db.reader(self.cfg) as conn:
            lines, _, id_of, key_of, nodes = self._catalog(conn, "", None, analytics)
            relationship_lines = self._relationships_text(conn, nodes)
            known, rejected, accepted = memory.sugg_known(conn)
            active = memory.sugg_active(conn, today.isoformat())
            entries = memory.journal_entries(conn, (today - dt.timedelta(days=13)).isoformat(), today.isoformat())
        room = MAX_SUGGESTIONS - len(active)
        if room <= 0:
            return {"added": [], "notes": [f"Уже есть {len(active)} неразобранных подсказок — сначала примите или отклоните их"]}
        base = ["ДАННЫЕ ПОЛЬЗОВАТЕЛЯ.", "",
                "ОПИСАНИЯ ВСЕХ ЭЛЕМЕНТОВ (полный текст, приоритетный контекст):",
                *(self._descriptions_text(nodes) or ["(описаний нет)"]),
                "", "СУЩЕСТВУЮЩИЕ СЕМАНТИЧЕСКИЕ СВЯЗИ:",
                *(relationship_lines or ["(связей нет)"]),
                "", "УЗЛЫ (ключ | тип | название | детали):", *lines,
                "", "АНАЛИТИКА:", self._analytics_text(analytics, key_of)]
        tail = [f"Сегодня {today.isoformat()}, {WEEKDAYS[today.weekday()]}."]
        if entries:
            tail += ["", "ДНЕВНИК (последние 2 недели):", *[self._entry_line(e)[:500] for e in entries[-20:]]]
        if src:
            tail += ["", "ИСТОЧНИКИ (справочные фрагменты):", *self._sources_text(src)]
        if active or accepted:
            tail += ["", "УЖЕ ПРЕДЛАГАЛОСЬ:", *[f"- {x['title']}" for x in active], *[f"- {t}" for t in accepted]]
        if rejected:
            tail += ["", "ОТКЛОНЕНО ПОЛЬЗОВАТЕЛЕМ:", *[f"- {t}" for t in rejected]]
        tail += ["", "ОБЯЗАТЕЛЬНО ПРОАНАЛИЗИРУЙ ВСЕ ОПИСАНИЯ ЭЛЕМЕНТОВ. Ищи противоречия, отсутствующие связи, неясные результаты, факторы влияния и недостающие элементы. Не делай вывод, что связь причинная, если это только гипотеза.",
                 f"Предложи не больше {room} подсказок."]
        messages = [{"role": "system", "content": prompt("suggest")}, {"role": "user", "content": "\n".join(base)},
                    {"role": "assistant", "content": '{"suggestions":[]}'}, {"role": "user", "content": "\n".join(tail)}]
        r = self.client().chat(s["model"], messages, schema=SUGGEST_SCHEMA, think=False, temperature=0.4, num_ctx=s["numCtx"], keep_alive=s["keepAlive"])
        raw = self._parse_json(r["content"]).get("suggestions") or []
        by_key = {x["key"]: x for x in src}
        added = []
        with db.session(self.cfg) as conn:
            for it in raw:
                if len(added) >= room or not isinstance(it, dict):
                    break
                title = re.sub(r"\s+", " ", str(it.get("title") or "")).strip()[:160]
                if len(title) > 2 and title[0] in "«\"" and title[-1] in "»\"" and title.count("«") <= 1:
                    title = title[1:-1].strip()
                if len(title) < 8:
                    continue
                fp = memory.fingerprint(" ".join(title.lower().split()))
                if fp in known:
                    continue
                cmds, cnotes = self.resolve_commands(conn, it.get("commands") or [], id_of, nodes, today)
                cmds = [c for c in cmds if c["op"] not in ("check", "set_metric")]
                if (it.get("commands") or []) and not cmds:
                    notes += [f"«{title}»: предложенные изменения не прошли проверку — подсказка пропущена"]
                    continue
                sk = str(it.get("source") or "data").strip("[] ")
                if sk in by_key:
                    x = by_key[sk]; source = x["kind"]
                    ref = {k: x[k] for k in ("title", "locator", "chunk", "url", "site", "query") if k in x} | {"excerpt": x["text"][:400]}
                else:
                    source, ref = ("general" if sk == "general" else "data"), {}
                sid = memory.sugg_add(conn, title, str(it.get("reason") or "").strip()[:600], source, ref, cmds)
                known.add(fp)
                added.append({"id": sid, "title": title, "source": source})
            memory.put_summary(conn, "suggest:last", "", today.isoformat())
            memory.put_summary(conn, "suggest:state", "", self._model_fingerprint(conn))
        return {"added": added, "notes": notes, "stats": {k: r.get(k) for k in ("ms", "promptTokens", "evalTokens")} | {"model": s["model"]}}

    def suggestions(self) -> list[dict]:
        with db.reader(self.cfg) as conn:
            return memory.sugg_active(conn, self._today().isoformat())

    def decide(self, sid: int, status: str) -> None:
        if status not in ("accepted", "rejected", "snoozed"):
            raise ValueError("Решение: accepted, rejected или snoozed")
        until = (self._today() + dt.timedelta(days=7)).isoformat() if status == "snoozed" else None
        with db.session(self.cfg) as conn:
            if not memory.sugg_set(conn, sid, status, until):
                raise ValueError("Подсказка не найдена")

    # ------------------------------------------------------------ очередь «сделать дома»
    def run_queue(self) -> list[dict]:
        self._require()
        with db.reader(self.cfg) as conn:
            items = memory.queue_list(conn, "pending")
        done = []
        for it in items:
            try:
                r = self.chat(it["mode"], it["text"], it["params"].get("analytics"), days=it["params"].get("days"))
                with db.session(self.cfg) as conn:
                    memory.queue_set(conn, it["id"], "done", r["reply"])
                done.append({"id": it["id"], "ok": True})
            except (OllamaError, ValueError) as e:
                with db.session(self.cfg) as conn:
                    memory.queue_set(conn, it["id"], "error", str(e))
                done.append({"id": it["id"], "ok": False, "error": str(e)})
        return done
