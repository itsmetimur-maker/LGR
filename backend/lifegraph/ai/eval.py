"""Проверка качества ИИ на эталонных фразах (критерий ТЗ: ≥ 90% верно, ответ ≤ 5 с).

    python -m lifegraph.ai.eval                     # модель из настроек (по умолчанию qwen3:8b)
    python -m lifegraph.ai.eval --model qwen3:4b-instruct
    python -m lifegraph.ai.eval --only 1-10         # часть фраз
Запускать из папки backend при активированном .venv. Работает на временной базе с тестовым графом —
ваши данные не затрагиваются. Отчёт сохраняется в data/ai_eval_<модель>_<дата>.txt.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import tempfile
import time
from pathlib import Path

from .. import db, device, repo
from ..config import Config, PROJECT_ROOT
from .assistant import Assistant, norm
from .ollama import OllamaError

PHRASES = Path(__file__).parent / "eval_phrases.json"

FIXTURE = [  # (id, type, title, extra, parent)
    ("health", "sphere", "Здоровье", {}, None), ("work", "sphere", "Работа", {}, None),
    ("family", "sphere", "Семья", {}, None), ("growth", "sphere", "Развитие", {}, None),
    ("g10", "goal", "Пробежать 10 км", {"importance": 5, "deadline": "2027-04-01"}, "health"),
    ("gsleep", "goal", "Спать в среднем 7,5 часа", {"importance": 4}, "health"),
    ("gnc", "goal", "Запустить электронный учёт несоответствий", {"importance": 5}, "work"),
    ("gcert", "goal", "Пройти аттестацию НК II уровня", {"importance": 4}, "work"),
    ("gvac", "goal", "Летний отпуск всей семьёй", {"importance": 4}, "family"),
    ("gbooks", "goal", "Прочитать 24 книги за год", {"importance": 3}, "growth"),
    ("geng", "goal", "Английский до уровня B2", {"importance": 3, "status": "paused"}, "growth"),
    ("hrun", "habit", "Пробежка", {}, "g10"), ("hbed", "habit", "Отбой до 23:00", {}, "gsleep"),
    ("hread", "habit", "Чтение 30 минут", {}, "gbooks"), ("heng", "habit", "Английский 20 минут", {}, None),
    ("hdin", "habit", "Ужин без телефонов", {}, "family"),
    ("send", "skill", "Выносливость", {}, None), ("sdel", "skill", "Делегирование", {}, None), ("ssys", "skill", "Системное мышление", {}, None),
    ("msleep", "metric", "Сон", {"unit": "ч"}, None), ("mmood", "metric", "Настроение", {"unit": "балл"}, None),
    ("mprod", "metric", "Продуктивность", {"unit": "балл"}, None), ("msteps", "metric", "Шаги", {"unit": "шаг"}, None),
    ("mdist", "metric", "Дистанция пробежки", {"unit": "км"}, None),
    ("bmorn", "barrier", "Нет времени утром", {}, None), ("bmeet", "barrier", "Много оперативных совещаний", {}, None),
    ("rtime", "resource", "Свободное время", {"capacity": 10, "unit": "ч/нед"}, None),
    ("ashoes", "action", "Купить беговые кроссовки", {}, "g10"), ("aplace", "action", "Выбрать место отпуска", {}, "gvac"),
    ("agarage", "action", "Разобрать гараж", {}, None),
]
ANALYTICS = {
    "goals": [{"id": "g10", "title": "Пробежать 10 км", "progress": 0.36, "forecast": "успеваю"},
              {"id": "gbooks", "title": "Прочитать 24 книги за год", "progress": 0.6, "forecast": "не успеваю: ожидаемо 10 января, срок 31 декабря"},
              {"id": "gcert", "title": "Пройти аттестацию НК II уровня", "progress": None, "forecast": "нет данных"}],
    "diagnostics": [{"title": "Цель без действий: «Пройти аттестацию НК II уровня»", "text": "К цели не ведёт ни одно действие"},
                    {"title": "Ресурс перегружен: «Свободное время»", "text": "Запланировано 12,5 ч/нед при доступных 10"}],
    "habits": [{"title": "Пробежка", "rate": 0.8}, {"title": "Английский 20 минут", "rate": 0.1}],
    "balance": [{"sphere": "Работа", "actual": 0.15, "desired": 0.35}, {"sphere": "Здоровье", "actual": 0.45, "desired": 0.3}],
}


def build_fixture(cfg: Config) -> None:
    db.migrate(cfg)
    with db.session(cfg) as conn:
        for nid, t, title, extra, parent in FIXTURE:
            n = {"id": nid, "type": t, "title": title, **({} if t == "sphere" else {"status": "active", "importance": 3}), **extra}
            repo.upsert_node(conn, n)
            if parent:
                repo.upsert_edge(conn, {"id": f"p_{nid}", "source": nid, "target": parent, "type": "part", "weight": 1})


def check(case: dict, res: dict, titles: dict, today: dt.date) -> list[str]:
    cmds = res["commands"]; errs = []
    exp = case["expect"]
    if not exp:
        if cmds:
            errs.append(f"ожидался только ответ, а предложено команд: {len(cmds)}")
        for w in case.get("replyHas", []):
            if w not in norm(res["reply"]):
                errs.append(f"в ответе нет «{w}»")
        return errs
    title = lambda x: titles.get(x, x)
    for e in exp:
        ok = False
        for i, c in enumerate(cmds):
            if c["op"] != e["op"]:
                continue
            if e["op"] == "create_node":
                if c["type"] != e["type"] or e["title~"] not in norm(c["title"]):
                    continue
                if "parent" in e and title(c.get("parent")) != e["parent"]:
                    continue
            elif e["op"] == "link":
                src_ok = c["source"].startswith("$") if e["source"] == "$new" else title(c["source"]) == e["source"]
                if not src_ok or title(c["target"]) != e["target"] or c["type"] != e["type"]:
                    continue
                if e.get("sign") and (c["weight"] > 0) != (e["sign"] > 0):
                    continue
            elif e["op"] == "update_node":
                if title(c["id"]) != e["id"] or any(c["patch"].get(k) != e[k] for k in ("status", "importance") if k in e):
                    continue
            elif e["op"] in ("archive_node", "check", "set_metric"):
                if title(c["id"]) != e["id"]:
                    continue
                if e["op"] == "set_metric" and abs(c["value"] - e["value"]) > 1e-6:
                    continue
                if e.get("date") == "today" and c.get("date") != today.isoformat():
                    continue
                if e.get("date") == "yesterday" and c.get("date") != (today - dt.timedelta(days=1)).isoformat():
                    continue
            ok = True
            break
        if not ok:
            errs.append(f"нет ожидаемой команды {e['op']} ({', '.join(f'{k}={v}' for k, v in e.items() if k != 'op')})")
    return errs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model"); ap.add_argument("--only", help="диапазон фраз, например 1-10")
    args = ap.parse_args()
    cases = json.loads(PHRASES.read_text(encoding="utf-8"))
    if args.only:
        a, _, b = args.only.partition("-"); cases = cases[int(a) - 1:int(b or a)]
    real = Config(PROJECT_ROOT / "data")
    settings = device.load(real)["ai"]
    if args.model:
        settings["model"] = args.model
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Config(Path(tmp))
        device.save(cfg, {"ai": {**settings, "mode": "on"}})
        build_fixture(cfg)
        ai = Assistant(cfg)
        st = ai.status()
        if not st["enabled"]:
            print("ИИ недоступен:", st["error"]); return
        titles = {nid: title for nid, _, title, _, _ in FIXTURE}
        today = dt.date.today()
        print(f"Модель: {settings['model']}. Фраз: {len(cases)}. Первый ответ дольше — модель загружается в видеопамять.\n")
        w = ai.chat("assistant", "Привет", ANALYTICS, save=False)   # прогрев
        print(f"Прогрев: {w['stats']['ms'] / 1000:.1f} с (загрузка модели {w['stats'].get('loadMs', 0) / 1000:.1f} с)\n")
        rows, times, passed, reloads = [], [], 0, 0
        for i, case in enumerate(cases, 1):
            t0 = time.perf_counter()
            try:
                res = ai.chat("assistant", case["text"], ANALYTICS, save=False)
                errs = check(case, res, titles, today)
            except (OllamaError, ValueError) as e:
                res, errs = {"commands": [], "reply": ""}, [f"ошибка: {e}"]
            sec = time.perf_counter() - t0; times.append(sec)
            passed += not errs
            st = res.get("stats") or {}
            if (st.get("loadMs") or 0) > 1000:
                reloads += 1
            mark = "OK " if not errs else "ОШ "
            detail = f"[чтение {st.get('promptTokens', 0)} ток за {(st.get('promptMs') or 0) / 1000:.1f} с, ответ {st.get('evalTokens', 0)} ток, {st.get('tokensPerSec') or 0} ток/с" + (f", ПЕРЕЗАГРУЗКА МОДЕЛИ {(st.get('loadMs') or 0) / 1000:.1f} с" if (st.get('loadMs') or 0) > 1000 else "") + "]"
            print(f"{i:>2}. {mark} {sec:5.1f} с  {case['text']}   {detail}")
            for n in res.get("notes") or []:
                print(f"           · {n}")
            for e in errs:
                print(f"           - {e}")
            if errs:
                print(f"           ответ ИИ: {json.dumps({'reply': res['reply'][:160], 'commands': res['commands']}, ensure_ascii=False)[:400]}")
            rows.append((i, case["text"], not errs, sec, errs, detail + (" ответ ИИ: " + json.dumps({"reply": res["reply"][:160], "commands": res["commands"]}, ensure_ascii=False)[:400] if errs else "")))
        acc = 100 * passed / len(cases)
        p90 = sorted(times)[max(0, int(len(times) * 0.9) - 1)]
        summary = (f"\nИТОГ: верно {passed} из {len(cases)} = {acc:.0f}%  (цель ТЗ ≥ 90%)\n"
                   f"Время ответа: среднее {statistics.mean(times):.1f} с, 90% ответов быстрее {p90:.1f} с  (цель ТЗ ≤ 5 с)"
                   + (f"\nВНИМАНИЕ: модель перезагружалась {reloads} раз — не хватает видеопамяти (закройте программы, использующие видеокарту)." if reloads else ""))
        print(summary)
    real.ensure()
    rep = real.data_dir / f"ai_eval_{settings['model'].replace(':', '-')}_{dt.datetime.now():%Y-%m-%d_%H%M}.txt"
    rep.write_text("\n".join(f"{i}\t{'OK' if ok else 'ОШИБКА'}\t{sec:.1f} с\t{t}\t{'; '.join(e)}\t{d}" for i, t, ok, sec, e, d in rows) + "\n" + summary, encoding="utf-8")
    print(f"Отчёт: {rep}")


if __name__ == "__main__":
    main()
