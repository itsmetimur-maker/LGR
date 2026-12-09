"""Тесты ИИ-модуля с подставной моделью (настоящая Ollama не нужна)."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient  # noqa: E402

from lifegraph import db, device  # noqa: E402
from lifegraph.ai import memory  # noqa: E402
from lifegraph.ai.assistant import Assistant  # noqa: E402
from lifegraph.ai.ollama import OllamaError  # noqa: E402
from lifegraph.app import create_app  # noqa: E402
from lifegraph.config import Config  # noqa: E402

TODAY = dt.date(2026, 11, 10)


class FakeOllama:
    """Подставная модель: отвечает заранее заданным текстом и запоминает запросы."""
    def __init__(self, replies=None, installed=("qwen3:8b", "bge-m3:latest"), up=True):
        self.replies = list(replies or [])
        self.installed, self.up = installed, up
        self.calls, self.embeds = [], []

    def models(self):
        if not self.up:
            raise OllamaError("Нет связи с Ollama")
        return [{"name": m} for m in self.installed]

    def loaded(self):
        return []

    def chat(self, model, messages, **kw):
        self.calls.append({"model": model, "messages": messages, **kw})
        content = self.replies.pop(0) if self.replies else '{"reply":"ok","commands":[]}'
        return {"content": content, "thinking": "", "ms": 5, "promptTokens": 100, "evalTokens": 20, "tokensPerSec": 40.0}

    def embed(self, model, texts, **kw):
        self.embeds.append(texts)
        def vec(t):  # «смысл» = частоты букв: похожие тексты — похожие векторы
            v = [0.0] * 33
            for ch in t.lower():
                if "а" <= ch <= "я":
                    v[ord(ch) - ord("а")] += 1
            return v
        return [vec(t) for t in texts]


@pytest.fixture()
def env(tmp_path):
    cfg = Config(tmp_path / "data")
    fake = FakeOllama()
    ai = Assistant(cfg, client_factory=lambda s: fake, today=lambda: TODAY)
    app = create_app(cfg, static_dir=tmp_path / "none", assistant=ai)
    with TestClient(app) as c:
        c.post("/api/sync", json={
            "nodes": {"upsert": [
                {"id": "sp", "type": "sphere", "title": "Здоровье"},
                {"id": "g10", "type": "goal", "title": "Пробежать 10 км", "status": "active", "importance": 5, "deadline": "2027-04-01"},
                {"id": "end", "type": "skill", "title": "Выносливость", "status": "active"},
                {"id": "run", "type": "habit", "title": "Пробежка", "status": "active"},
                {"id": "sleep", "type": "metric", "title": "Сон", "unit": "ч"},
                {"id": "res", "type": "resource", "title": "Свободное время"},
            ]},
            "edges": {"upsert": [{"id": "e1", "source": "g10", "target": "sp", "type": "part", "weight": 1},
                                  {"id": "e2", "source": "run", "target": "g10", "type": "part", "weight": 1}]},
            "journal": {"upsert": {
                "2026-11-09": {"text": "Пробежал 5 км, устал", "type": "eval", "tags": ["бег", "усталость"]},
                "2026-10-20": {"text": "Совещания весь день, стресс", "type": "error", "tags": ["работа", "стресс"]},
                "2026-10-21": {"text": "Опять лёг поздно", "tags": ["сон"]}}},
            "metricValues": {"upsert": [["sleep", "2026-11-08", 6.5], ["sleep", "2026-11-09", 7.2]]},
        })
        yield c, fake, cfg


def node_key(call, title):
    """Найти ключ узла N… в контексте, который получила модель."""
    ctx = "\n".join(m["content"] for m in call["messages"])
    for line in ctx.splitlines():
        if line.startswith("N") and f"| {title}" in line:
            return line.split(" | ")[0]
    raise AssertionError(f"узел {title} не найден в контексте")


def test_kb_external_source_metadata_is_preserved(env):
    c, _, _ = env
    payload = ("Это достаточно длинный текст внешнего источника для проверки сохранения метаданных и происхождения сведений. " * 3).encode("utf-8")
    r = c.post("/api/kb?name=book.txt&sourceType=book&author=Автор+Книги&year=2024&url=https%3A%2F%2Fexample.org%2Fbook&notes=Ключевая+глава", content=payload)
    assert r.status_code == 201, r.text
    docs = c.get("/api/kb").json()
    doc = next(x for x in docs if x["id"] == r.json()["id"])
    assert doc["provenance"] == "external"
    assert (doc["sourceType"], doc["author"], doc["year"], doc["url"], doc["notes"]) == ("book", "Автор Книги", "2024", "https://example.org/book", "Ключевая глава")
    chunk = c.get("/api/kb/chunk/1").json()
    assert chunk["provenance"] == "external" and chunk["sourceType"] == "book"


def test_assistant_marks_journal_as_personal_and_requires_substantive_answers(env):
    c, fake, _ = env
    c.post("/api/sync", json={"journal": {"upsert": {
        "2026-11-10": {"text": "Моя личная мысль о системном мышлении: важно видеть взаимосвязи.", "type": "idea", "tags": ["системное мышление"]}
    }}})
    fake.replies = ['{"reply":"В личной записи говорится о взаимосвязях.","commands":[]}']
    c.post("/api/ai/chat", json={"text": "Что я записал о системном мышлении?", "library": False})
    call = fake.calls[-1]
    assert "ДНЕВНИК: ЛИЧНЫЕ ЗАПИСИ ПОЛЬЗОВАТЕЛЯ" in call["messages"][-1]["content"]
    assert "СОДЕРЖАТЕЛЬНЫЙ ОТВЕТ ОБЯЗАТЕЛЕН" in call["messages"][0]["content"]
    assert "не отвечай фразами о намерении" in call["messages"][0]["content"].lower()


def test_assistant_retries_meta_only_comparison_with_personal_and_external_context(env, monkeypatch):
    c, fake, _ = env
    personal = "Моя личная мысль: систему нужно рассматривать через взаимосвязи элементов."
    c.post("/api/sync", json={"journal": {"upsert": {
        "2026-11-10": {"text": personal, "type": "idea", "tags": ["системное мышление"]}
    }}})
    external = {
        "kind": "library", "title": "Ksenchuk_Sistemnoe_myshlenie", "locator": "фрагмент 12",
        "provenance": "external", "sourceType": "book", "author": "Автор книги", "year": "2020",
        "url": "", "notes": "", "text": "Организация представляет собой систему взаимосвязанных элементов.", "key": "S1",
    }
    monkeypatch.setattr(Assistant, "_sources", lambda self, *args: ([external], []))
    fake.replies = [
        json.dumps({"reply": "Сопоставление выполнено.", "commands": []}, ensure_ascii=False),
        json.dumps({"reply": "Личная запись от 10.11.2026: система рассматривается через взаимосвязи. "
                            "В книге организация также описана как система взаимосвязанных элементов [S1]. "
                            "Обе мысли сходятся в признании взаимосвязей; книга переносит этот принцип на организацию.",
                    "commands": []}, ensure_ascii=False),
    ]

    result = c.post("/api/ai/chat", json={
        "text": "Сопоставь мою личную мысль с идеями книги о системном мышлении",
        "library": True,
    }).json()

    assert result["reply"].startswith("Личная запись от 10.11.2026")
    assert len(fake.calls) == 2
    first_context = fake.calls[0]["messages"][-1]["content"]
    retry_messages = fake.calls[1]["messages"]
    retry_context = retry_messages[-3]["content"]
    assert personal in first_context and personal in retry_context
    assert "ВНЕШНИЙ ИСТОЧНИК — книга «Ksenchuk_Sistemnoe_myshlenie»" in first_context
    assert "Организация представляет собой систему взаимосвязанных элементов." in retry_context
    assert "Предыдущий ответ описал намерение" in retry_messages[-1]["content"]
    assert fake.calls[1]["schema"]["required"] == ["reply", "commands"]


def test_assistant_retries_when_author_section_contains_only_source_links(env, monkeypatch):
    c, fake, _ = env
    source = {
        "kind": "library", "title": "Ksenchuk_Sistemnoe_myshlenie", "locator": "фрагмент 546",
        "provenance": "external", "sourceType": "book", "author": "", "year": "",
        "url": "", "notes": "", "text": "Научные парадигмы принимаются экспертным сообществом и задают способы объяснения явлений.", "key": "S1",
    }
    monkeypatch.setattr(Assistant, "_sources", lambda self, *args: ([source], []))
    incomplete = (
        "1. Личные идеи пользователя: личная запись о пересмотре представлений.\n"
        "2. Идеи автора книги:\n"
        "[S1] ВНЕШНИЙ ИСТОЧНИК — книга «Ksenchuk_Sistemnoe_myshlenie», фрагмент 546.\n"
        "3. Сходства и различия: обе позиции связаны с пониманием реальности."
    )
    complete = (
        "1. Личные идеи пользователя: важность пересмотра собственных представлений.\n"
        "2. Идеи автора книги: научные парадигмы принимаются экспертным сообществом и задают способы объяснения явлений [S1].\n"
        "3. Сходства и различия: обе позиции признают, что понимание реальности зависит от используемой системы представлений."
    )
    fake.replies = [
        json.dumps({"reply": incomplete, "commands": []}, ensure_ascii=False),
        json.dumps({"reply": complete, "commands": []}, ensure_ascii=False),
    ]
    result = c.post("/api/ai/chat", json={
        "text": "Сопоставь мою мысль с идеями книги",
        "library": True,
    }).json()
    assert result["reply"] == complete
    assert len(fake.calls) == 2
    assert "перечислил ссылки вместо изложения идей" in fake.calls[1]["messages"][-1]["content"]


def test_assistant_does_not_retry_ordinary_short_answer(env):
    c, fake, _ = env
    fake.replies = [json.dumps({"reply": "Да.", "commands": []}, ensure_ascii=False)]
    result = c.post("/api/ai/chat", json={"text": "Ты согласен?"}).json()
    assert result["reply"] == "Да."
    assert len(fake.calls) == 1


def test_kb_rejects_unknown_source_category(env):
    c, _, _ = env
    r = c.post("/api/kb?name=book.txt&sourceType=personal", content=("Это достаточно длинный текст для теста неправильной категории внешнего источника. " * 3).encode("utf-8"))
    assert r.status_code == 400


# ------------------------------------------------------------- журнал: типы и теги
def test_journal_type_and_tags_roundtrip(env):
    c, _, _ = env
    j = c.get("/api/state").json()["journal"]
    assert j["2026-11-09"] == {"text": "Пробежал 5 км, устал", "t": j["2026-11-09"]["t"], "type": "eval", "tags": ["бег", "усталость"]}
    assert "type" not in j["2026-10-21"]       # тип по умолчанию «запись» не передаётся
    r = c.post("/api/sync", json={"journal": {"upsert": {"2026-11-01": {"text": "x", "type": "nonsense"}}}})
    assert r.status_code == 400


# ------------------------------------------------------------- состояние и настройки
def test_status_and_device_config(env):
    c, fake, cfg = env
    s = c.get("/api/ai/status").json()
    assert s["enabled"] and s["reachable"] and s["modelInstalled"] and s["embedInstalled"]
    c.put("/api/ai/config", json={"ai": {"mode": "off"}})
    s = c.get("/api/ai/status").json()
    assert not s["enabled"] and "выключен" in s["error"]
    assert device.load(cfg)["ai"]["mode"] == "off"
    assert c.post("/api/ai/chat", json={"text": "привет"}).status_code == 409
    assert c.put("/api/ai/config", json={"ai": {"mode": "maybe"}}).status_code == 400


def test_status_when_ollama_down_or_model_missing(env):
    c, fake, _ = env
    fake.up = False
    s = c.get("/api/ai/status").json()
    assert not s["reachable"] and not s["enabled"] and "Нет связи" in s["error"]
    fake.up, fake.installed = True, ("mistral:latest",)
    s = c.get("/api/ai/status").json()
    assert s["reachable"] and not s["enabled"] and "ollama pull qwen3:8b" in s["error"]


# ------------------------------------------------------------- режим «Помощник»
def test_assistant_resolves_keys_and_creates(env):
    c, fake, _ = env
    # первый вызов — только чтобы узнать ключи узлов в контексте
    c.post("/api/ai/chat", json={"text": "привет"})
    k_goal, k_skill, k_sp = node_key(fake.calls[-1], "Пробежать 10 км"), node_key(fake.calls[-1], "Выносливость"), node_key(fake.calls[-1], "Здоровье")
    fake.replies = [json.dumps({"reply": "Сделаю.", "commands": [
        {"op": "create_node", "type": "habit", "title": "растяжка 10 минут", "parent": k_sp},
        {"op": "link", "source": "$0", "target": k_skill, "edge_type": "influences", "weight": 0.7},
        {"op": "link", "source": k_skill, "target": k_goal, "edge_type": "influences", "weight": 3},
        {"op": "update_node", "id": k_goal, "importance": 4},
    ]}, ensure_ascii=False)]
    r = c.post("/api/ai/chat", json={"text": "добавь растяжку", "analytics": {"goals": [{"id": "g10", "title": "Пробежать 10 км", "progress": 0.36}]}}).json()
    assert r["reply"] == "Сделаю."
    assert r["commands"][0] == {"op": "create_node", "type": "habit", "title": "Растяжка 10 минут", "parent": "sp"}
    assert r["commands"][1] == {"op": "link", "source": "$0", "target": "end", "type": "influences", "weight": 0.7}
    # Некорректный вес не обрезается молча: команда связи отбрасывается.
    assert r["commands"][2] == {"op": "update_node", "id": "g10", "patch": {"importance": 4}}
    assert any("вес" in note.lower() for note in r["notes"])
    call = fake.calls[-1]
    assert call["schema"] and call["think"] is False and call["temperature"] == 0.1
    assert "прогресс 36%" in call["messages"][1]["content"]


def test_assistant_drops_invalid_commands(env):
    c, fake, _ = env
    c.post("/api/ai/chat", json={"text": "привет"})
    k_goal, k_sp, k_run = node_key(fake.calls[-1], "Пробежать 10 км"), node_key(fake.calls[-1], "Здоровье"), node_key(fake.calls[-1], "Пробежка")
    k_sleep = node_key(fake.calls[-1], "Сон")
    fake.replies = [json.dumps({"reply": "Вот.", "commands": [
        {"op": "link", "source": "N999", "target": k_goal, "edge_type": "influences"},           # неизвестный ключ
        {"op": "link", "source": k_sp, "target": k_goal, "edge_type": "part"},                   # сфера не может быть частью
        {"op": "create_node", "type": "unicorn", "title": "X"},                                  # неизвестный тип
        {"op": "link", "source": "$2", "target": k_goal, "edge_type": "influences"},              # ссылка на отброшенную команду
        {"op": "check", "id": k_goal},                                                          # цель нельзя «отметить»
        {"op": "check", "id": k_run, "date": "2030-01-01"},                                       # дата из будущего → сегодня
        {"op": "set_metric", "id": k_sleep, "value": 7.5},
        {"op": "create_node", "type": "goal", "title": "Пробежать 10 км"},                       # дубль
    ]}, ensure_ascii=False)]
    r = c.post("/api/ai/chat", json={"text": "сделай что-нибудь"}).json()
    assert r["commands"] == [{"op": "check", "id": "run", "date": "2026-11-10"},
                             {"op": "set_metric", "id": "sleep", "date": "2026-11-10", "value": 7.5}]
    assert len(r["notes"]) == 6 and all("Пропущено" in n for n in r["notes"])


def test_assistant_accepts_titles_and_bad_json(env):
    c, fake, _ = env
    fake.replies = ['```json\n{"reply":"Связал.","commands":[{"op":"link","source":"Пробежка","target":"«Выносливость»","edge_type":"influences","weight":0.5}]}\n```',
                    "Просто текст без JSON"]
    r = c.post("/api/ai/chat", json={"text": "свяжи пробежку с выносливостью"}).json()
    assert r["commands"] == [{"op": "link", "source": "run", "target": "end", "type": "influences", "weight": 0.5}]
    r = c.post("/api/ai/chat", json={"text": "что?"}).json()
    assert r["reply"] == "Просто текст без JSON" and r["commands"] == []


def test_memory_history_and_changes(env):
    c, fake, _ = env
    c.post("/api/ai/chat", json={"text": "первый вопрос"})
    c.post("/api/nodes", json={"type": "goal", "title": "Новая цель"})
    c.post("/api/ai/chat", json={"text": "второй вопрос"})
    msgs = fake.calls[-1]["messages"]
    assert [m["role"] for m in msgs[3:5]] == ["user", "assistant"] and msgs[3]["content"] == "первый вопрос"
    assert "УЗЛЫ" in msgs[1]["content"] and "ЗАПРОС: второй вопрос" in msgs[-1]["content"]
    assert "ИЗМЕНЕНИЯ С ПРОШЛОГО РАЗГОВОРА" in msgs[-1]["content"] and "Новая цель" in msgs[-1]["content"]
    h = c.get("/api/ai/history").json()
    assert len(h) == 4 and h[-1]["role"] == "assistant"
    c.delete("/api/ai/history")
    assert c.get("/api/ai/history").json() == []


def test_semantic_search_brings_old_journal(env):
    c, fake, _ = env
    c.post("/api/ai/chat", json={"text": "почему у меня стресс на работе и совещания"})
    ctx = fake.calls[-1]["messages"][-1]["content"]
    assert "Пробежал 5 км" in ctx                      # последние дни — всегда
    assert "Совещания весь день" in ctx                # старая запись — найдена по смыслу
    assert c.get("/api/ai/status").json()["index"]["journal"] == 3


def test_assistant_works_without_embed_model(env):
    c, fake, _ = env
    fake.installed = ("qwen3:8b",)
    def no_embed(model, texts, **kw):
        raise OllamaError("model not found")
    fake.embed = no_embed
    r = c.post("/api/ai/chat", json={"text": "привет"})
    assert r.status_code == 200


# ------------------------------------------------------------- дневник и обзор
def test_journal_mode_uses_types_tags_and_summaries(env):
    c, fake, _ = env
    fake.replies = ["- совещания и стресс\n- поздний отбой", "**1. Кратко**\nВсё хорошо."]
    r = c.post("/api/ai/chat", json={"mode": "journal", "days": 30}).json()
    assert r["reply"].startswith("**1. Кратко**") and r["days"] == 30
    summary_call, main_call = fake.calls[-2], fake.calls[-1]
    assert "Совещания весь день" in summary_call["messages"][-1]["content"]           # неделя 19.10 сжата в конспект
    body = main_call["messages"][-1]["content"]
    assert "КОНСПЕКТЫ ПРОШЛЫХ НЕДЕЛЬ" in body and "поздний отбой" in body
    assert "оценка #бег #усталость" in body                                          # тип и теги последних дней
    assert "Сон (ч)" in body                                                           # недельные средние метрик
    assert main_call["temperature"] == 0.6 and main_call["think"] is False
    # повторный анализ: конспект уже есть и данные не менялись — модель для сжатия не вызывается
    n = len(fake.calls)
    c.post("/api/ai/chat", json={"mode": "journal", "days": 30})
    assert len(fake.calls) == n + 1


def test_review_mode_thinks_and_strips_think(env):
    c, fake, _ = env
    fake.replies = ["<think>рассуждаю…</think>\n**1. Итог периода**\nНеделя ровная."]
    r = c.post("/api/ai/chat", json={"mode": "review", "analytics": {"diagnostics": [{"title": "Цель без действий", "text": "…"}]}}).json()
    assert r["reply"] == "**1. Итог периода**\nНеделя ровная."
    assert fake.calls[-1]["think"] is True and "Цель без действий" in fake.calls[-1]["messages"][-1]["content"]

def test_review_context_sections_are_bounded_and_keep_both_ends():
    lines = [f"Событие {i}: " + ("важная подробность " * 8) for i in range(40)]
    block = Assistant._bounded_context_block("ДНЕВНИК:", lines, 500)
    assert len(block) <= len("ДНЕВНИК:") + 1 + 500
    assert "Событие 0" in block
    assert "Событие 39" in block
    assert "раздел сокращён" in block


def test_review_reports_missing_weekly_summaries_and_keeps_analytics(env, monkeypatch):
    c, fake, _ = env
    monkeypatch.setattr(Assistant, "summarize_weeks", lambda self, *args, **kwargs: 0)
    c.post("/api/sync", json={"journal": {"upsert": {
        "2026-10-11": {"text": "Граничная запись выбранного периода", "type": "idea"}
    }}})
    fake.replies = ["**1. Итог периода**\\nДанных недостаточно для полной оценки."]
    analytics = {
        "periodComparison": {
            "days": 31,
            "current": {"from": "2026-10-11", "to": "2026-11-10"},
            "previous": {"from": "2026-09-10", "to": "2026-10-10"},
            "metrics": [{
                "title": "Сон", "unit": "ч", "aggregation": "avg",
                "current": {"value": 7.2, "count": 5}, "previous": {"value": 6.4, "count": 4},
                "delta": 0.8, "deltaPct": 12.5
            }]
        }
    }
    c.post("/api/ai/chat", json={"mode": "review", "days": 31, "analytics": analytics})
    context = fake.calls[-1]["messages"][-1]["content"]
    assert "ПОКРЫТИЕ И ОГРАНИЧЕНИЯ ДАННЫХ" in context
    assert "Недели без конспекта" in context
    assert "2026-10-19" in context
    assert "Граничные записи начала периода без недельного сжатия: 1" in context
    assert "Граничная запись выбранного периода" in context
    assert "УЗЛЫ ГРАФА (тип, название, статус, важность)" in context
    assert "Пробежать 10 км" in context
    assert "АНАЛИТИКА:" in context
    assert "ПРОВЕРЕННЫЕ СТРУКТУРНЫЕ ДАННЫЕ:" in context
    assert "Инвентаризация:" in context
    assert "метрика «Сон» (среднее за интервал)" in context
    assert "разница 0.8 ч (+12.5%)" in context


def test_review_includes_equal_period_comparison_and_evidence_limits(env):
    c, fake, _ = env
    analytics = {
        "periodComparison": {
            "days": 7,
            "current": {"from": "2026-11-04", "to": "2026-11-10"},
            "previous": {"from": "2026-10-28", "to": "2026-11-03"},
            "metrics": [{
                "title": "Сон", "unit": "ч", "current": {"value": 7.2, "count": 5},
                "previous": {"value": 6.4, "count": 4}, "delta": 0.8, "deltaPct": 12.5
            }],
            "habits": [{
                "title": "Пробежка", "current": {"rate": 0.6, "done": 3, "expected": 5},
                "previous": {"rate": 0.4, "done": 2, "expected": 5}, "deltaPp": 20
            }],
            "balance": [{
                "sphere": "Здоровье", "current": {"actual": 0.35}, "previous": {"actual": 0.2},
                "actualDeltaPp": 15
            }, {
                "sphere": "Отдых", "current": {"actual": None}, "previous": {"actual": None},
                "actualDeltaPp": None
            }]
        },
        "correlationInfo": {"days": 7, "minMatchedPoints": 30, "windowCanSupportCorrelation": False, "availablePairs": 0}
    }
    fake.replies = ["**1. Итог периода**\\nЕсть изменения."]
    r = c.post("/api/ai/chat", json={"mode": "review", "days": 7, "analytics": analytics}).json()
    context = fake.calls[-1]["messages"][-1]["content"]
    system = fake.calls[-1]["messages"][0]["content"]
    assert r["mode"] == "review"
    assert "текущий 2026-11-04 — 2026-11-10" in context
    assert "предыдущий 2026-10-28 — 2026-11-03" in context
    assert "метрика «Сон»" in context and "разница 0.8 ч (+12.5%)" in context
    assert "привычка «Пробежка»" in context and "+20 п.п." in context
    assert "сфера «Здоровье»" in context and "+15 п.п." in context
    assert "Корреляции не рассчитываются: окно 7 дней" in context
    assert "Отсутствие расчёта не доказывает отсутствие связи" in context
    assert "сфера «Отдых»: доля отметок сейчас нет отметок, ранее нет отметок" in context
    assert "Корреляция не доказывает причинность" in system
    assert "ровно пять" in system.lower()
    assert "Это не доля времени, усилий, внимания" in system
    assert "2. НЕ СМЕШИВАЙ ВРЕМЕННЫЕ ОКНА" in system
    assert "Называй метрику стабильной только" in system
    assert "Один эпизод тревоги и низкая регулярность" in system



def test_daily_insight_accumulates_recent_events_and_skips_unchanged_snapshot(env):
    c, fake, _ = env
    c.post("/api/sync", json={"journal": {"upsert": {
        "2026-11-10": {"text": "Сегодня удалось спокойно поработать над проектом.", "type": "insight", "tags": ["работа"]}
    }}})
    fake.replies = ["Вижу, что сегодня удалось выделить спокойное время для проекта. Попробуй сохранить этот формат."]
    first = c.post("/api/ai/daily", json={"analytics": {}}).json()
    assert first["updated"] is True
    assert "спокойно поработать" in fake.calls[-1]["messages"][-1]["content"]
    assert fake.calls[-1]["think"] is False
    assert fake.calls[-1]["num_predict"] == 140
    assert fake.calls[-1]["num_ctx"] <= 4096
    calls = len(fake.calls)

    unchanged = c.post("/api/ai/daily", json={"analytics": {}}).json()
    assert unchanged["updated"] is False
    assert len(fake.calls) == calls

    c.post("/api/sync", json={
        "checks": {"upsert": {"2026-11-10|run": {"result": "done"}}},
        "metricValues": {"upsert": [["sleep", "2026-11-10", 7.5]]},
    })
    fake.replies = ["Ты добавил отметку пробежки и значение сна. Это дополняет сегодняшнюю картину."]
    second = c.post("/api/ai/daily", json={"analytics": {}}).json()
    assert second["updated"] is True
    context = fake.calls[-1]["messages"][-1]["content"]
    assert "ПРЕДЫДУЩАЯ НАКОПЛЕННАЯ КАРТИНА" in context
    assert "спокойно поработать" in context
    assert "спокойное время для проекта" not in context
    assert "Пробежка" in context and "Сон" in context


def test_auto_daily_setting_can_be_disabled(env):
    c, _, _ = env
    saved = c.put("/api/ai/config", json={"ai": {"autoDaily": False}})
    assert saved.status_code == 200
    assert c.get("/api/ai/status").json()["autoDaily"] is False
    enabled = c.put("/api/ai/config", json={"ai": {"autoDaily": True}})
    assert enabled.status_code == 200
    assert c.get("/api/ai/status").json()["autoDaily"] is True


# ------------------------------------------------------------- очередь «сделать дома»
def test_queue_add_run(env):
    c, fake, _ = env
    c.put("/api/ai/config", json={"ai": {"mode": "off"}})
    assert c.post("/api/ai/queue", json={"mode": "review", "text": "", "days": 7}).status_code == 201
    assert c.post("/api/ai/queue", json={"mode": "assistant", "text": ""}).status_code == 400
    assert c.get("/api/ai/status").json()["queue"] == 1
    assert c.post("/api/ai/queue/run").status_code == 409            # на «рабочем» ПК не выполнится
    c.put("/api/ai/config", json={"ai": {"mode": "auto"}})
    fake.replies = ["**1. Итог периода**\nОк."]
    res = c.post("/api/ai/queue/run").json()
    assert res == [{"id": 1, "ok": True}]
    q = c.get("/api/ai/queue").json()
    assert q[0]["status"] == "done" and "Итог" in q[0]["result"]
    c.delete("/api/ai/queue/1")
    assert c.get("/api/ai/queue").json() == []


def test_ollama_error_is_502(env):
    c, fake, _ = env
    def boom(*a, **k):
        raise OllamaError("Ollama ответила ошибкой 500: out of memory")
    fake.chat = boom
    r = c.post("/api/ai/chat", json={"text": "привет"})
    assert r.status_code == 502 and "out of memory" in r.json()["error"]


# ------------------------------------------------------------- скрипт проверки качества
def test_eval_fixture_and_checker(tmp_path):
    from lifegraph.ai import eval as ev
    cfg = Config(tmp_path / "d")
    ev.build_fixture(cfg)
    fake = FakeOllama()
    ai = Assistant(cfg, client_factory=lambda s: fake, today=lambda: TODAY)
    titles = {nid: title for nid, _, title, _, _ in ev.FIXTURE}
    cases = {c["text"]: c for c in json.loads(ev.PHRASES.read_text(encoding="utf-8"))}
    good = {  # правильные ответы модели; k(...) — ключ узла в контексте этого же запроса
        "Создай привычку растяжка 10 минут в сфере здоровье": lambda k: [{"op": "create_node", "type": "habit", "title": "Растяжка 10 минут", "parent": k("Здоровье")}],
        "Много совещаний мешает делегированию": lambda k: [{"op": "link", "source": k("Много оперативных совещаний"), "target": k("Делегирование"), "edge_type": "influences", "weight": -0.6}],
        "Вчера лёг до 23:00": lambda k: [{"op": "check", "id": k("Отбой до 23:00"), "date": "2026-11-09"}],
        "Добавь барьер болит колено, он мешает пробежке": lambda k: [{"op": "create_node", "type": "barrier", "title": "Болит колено"}, {"op": "link", "source": "$0", "target": k("Пробежка"), "edge_type": "influences", "weight": -0.5}],
        "Возобнови цель про английский": lambda k: [{"op": "update_node", "id": k("Английский до уровня B2"), "status": "active"}],
    }

    def answer(text, make, mutate=None):
        ai.chat("assistant", text, ev.ANALYTICS, save=False)          # пробный вызов — узнать ключи
        call = fake.calls[-1]
        cmds = make(lambda t: node_key(call, t))
        if mutate:
            mutate(cmds)
        fake.replies = [json.dumps({"reply": "Прогресс 36%", "commands": cmds}, ensure_ascii=False)]
        return ai.chat("assistant", text, ev.ANALYTICS, save=False)

    for text, make in good.items():
        assert ev.check(cases[text], answer(text, make), titles, TODAY) == [], text
    # неверный знак связи — ошибка
    t = "Много совещаний мешает делегированию"
    res = answer(t, good[t], mutate=lambda c: c[0].update(weight=0.6))
    assert ev.check(cases[t], res, titles, TODAY)
    # на вопрос предложены команды — ошибка
    res = answer("Как дела с целью пробежать 10 км?", good["Возобнови цель про английский"])
    assert ev.check(cases["Как дела с целью пробежать 10 км?"], res, titles, TODAY) == ["ожидался только ответ, а предложено команд: 1"]


# ------------------------------------------------------------- HTTP-клиент Ollama против поддельного сервера
def test_ollama_http_client():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from lifegraph.ai.ollama import Ollama
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            self._send(200, {"models": [{"name": "qwen3:8b", "size_vram": 5}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
            seen.append((self.path, body))
            if self.path == "/api/chat":
                if body["model"] == "old" and "think" in body:
                    return self._send(400, {"error": "old does not support thinking"})
                obj = {"message": {"content": "Привет"}, "done": True, "model": body["model"],
                       "prompt_eval_count": 12, "eval_count": 40, "eval_duration": 1_000_000_000}
                raw = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
                self.send_response(200); self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
                return
            if self.path == "/api/embed":
                return self._send(200, {"embeddings": [[1.0, 0.0] for _ in body["input"]]})
            self._send(404, {"error": "not found"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = Ollama(f"http://127.0.0.1:{srv.server_port}", timeout=5)
        assert c.models()[0]["name"] == "qwen3:8b" and c.loaded()
        r = c.chat("qwen3:8b", [{"role": "user", "content": "x"}], schema={"type": "object"}, think=False, num_ctx=8192)
        assert r["content"] == "Привет" and r["tokensPerSec"] == 40.0 and r["evalTokens"] == 40
        path, body = seen[-1]
        assert body["format"] == {"type": "object"} and body["think"] is False and body["options"]["num_ctx"] == 8192 and body["stream"] is True
        r = c.chat("old", [{"role": "user", "content": "x"}], think=False)       # модель без режима рассуждений — повтор без think
        assert r["content"] == "Привет" and "think" not in seen[-1][1]
        assert c.embed("bge-m3", ["а", "б"]) == [[1.0, 0.0], [1.0, 0.0]]
    finally:
        srv.shutdown()
    with pytest.raises(OllamaError, match="Нет связи"):
        Ollama("http://127.0.0.1:9", timeout=1).models()


def test_ollama_chat_can_be_interrupted():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from lifegraph.ai.ollama import Ollama, OllamaCancelled

    started = threading.Event()
    release = threading.Event()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write((json.dumps({"message": {"thinking": "начало"}}) + "\n").encode())
            self.wfile.flush()
            started.set()
            release.wait(5)
            try:
                self.wfile.write((json.dumps({"message": {"content": "готово"}, "done": True}) + "\n").encode())
                self.wfile.flush()
            except OSError:
                pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    client = Ollama(f"http://127.0.0.1:{srv.server_port}", timeout=5)
    errors = []

    def generate():
        try:
            client.chat("qwen3:8b", [{"role": "user", "content": "долгий запрос"}])
        except Exception as e:
            errors.append(e)

    worker = threading.Thread(target=generate)
    worker.start()
    try:
        assert started.wait(2), "Ollama did not start streaming"
        assert client.cancel_active()
        worker.join(2)
        assert not worker.is_alive(), "generation thread did not stop before the server released its stream"
        assert len(errors) == 1 and isinstance(errors[0], OllamaCancelled)
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()


def test_assistant_cancel_reaches_active_ollama_client(tmp_path):
    import threading
    from lifegraph import db
    from lifegraph.ai.assistant import Assistant
    from lifegraph.ai.ollama import OllamaCancelled
    from lifegraph.config import Config

    cfg = Config(tmp_path / "data")
    db.migrate(cfg)
    started = threading.Event()
    cancelled = threading.Event()

    class BlockingOllama:
        _cancel_event = None

        def models(self):
            return [{"name": "qwen3:8b"}]

        def loaded(self):
            return []

        def embed(self, *args, **kwargs):
            return []

        def cancel_active(self):
            cancelled.set()
            self._cancel_event.set()
            return True

        def chat(self, *args, **kwargs):
            started.set()
            if not self._cancel_event.wait(3):
                raise AssertionError("request was not interrupted")
            raise OllamaCancelled("Запрос отменён пользователем")

    client = BlockingOllama()
    ai = Assistant(cfg, client_factory=lambda settings: client)
    errors = []

    def run():
        try:
            ai.chat("assistant", "долгий запрос", save=False)
        except Exception as e:
            errors.append(e)

    worker = threading.Thread(target=run)
    worker.start()
    assert started.wait(2), "assistant did not reach model generation"
    assert ai.cancel()
    worker.join(2)
    assert not worker.is_alive()
    assert cancelled.is_set()
    assert len(errors) == 1 and isinstance(errors[0], OllamaCancelled)
    assert not ai._cancel_event.is_set(), "cancellation signal must be reset after the request exits"


def test_ai_cancel_endpoint(env):
    c, _, _ = env
    response = c.post("/api/ai/cancel")
    assert response.status_code == 200
    assert response.json() == {"cancelled": True}


def test_context_prefix_is_stable_for_cache(env):
    c, fake, _ = env
    c.post("/api/ai/chat", json={"text": "свяжи пробежку с выносливостью"})
    c.post("/api/ai/chat", json={"text": "сон 7"})
    a, b = fake.calls[-2]["messages"], fake.calls[-1]["messages"]
    assert a[0] == b[0] and a[1] == b[1] and a[2] == b[2]     # системный промпт и данные одинаковы → кэш модели


def test_auto_corrections(env):
    c, fake, _ = env
    c.post("/api/ai/chat", json={"text": "x"}); call = fake.calls[-1]
    k = lambda t: node_key(call, t)
    fake.replies = [json.dumps({"reply": "ок", "commands": [
        {"op": "link", "source": k("Пробежка"), "target": k("Выносливость"), "edge_type": "part"},      # «часть» к навыку → нейтральная связь, не влияние
        {"op": "update_node", "id": k("Пробежка"), "status": "done"},                                     # «сделал» привычку → отметка
    ]}, ensure_ascii=False)]
    r = c.post("/api/ai/chat", json={"text": "x"}).json()
    assert r["commands"] == [{"op": "link", "source": "run", "target": "end", "type": "relates", "weight": 1.0},
                             {"op": "check", "id": "run", "date": "2026-11-10"}]


# ============================================================= v0.4: подсказки, библиотека, интернет
BOOK = ("Привычки закрепляются, когда новое действие привязано к уже существующему: после ужина сразу надеть кроссовки. "
        "Такой приём называют привязкой привычек, он снижает зависимость от силы воли.\n\n"
        "Совещания стоит группировать в один блок дня, а утро оставлять для глубокой работы без встреч и стресса.\n\n"
        "Сон улучшается, если ложиться в одно и то же время и убирать экраны за час до сна.")
ANALYT = {"goals": [{"id": "g10", "title": "Пробежать 10 км", "progress": 0.36, "forecast": "не успеваю"}],
          "diagnostics": [{"title": "Привычка проседает: «Пробежка»", "text": "Регулярность 30% за 28 дней, привычки срываются"}],
          "habits": [{"id": "run", "title": "Пробежка", "rate": 0.3}]}


def test_kb_upload_formats_and_search(env):
    c, fake, _ = env
    r = c.post("/api/kb?name=Привычки.txt", content=BOOK.encode("utf-8"))
    assert r.status_code == 201 and r.json()["chunks"] >= 1 and r.json()["indexed"] >= 1
    # DOCX собираем вручную (zip + xml)
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   '<w:p><w:r><w:t>Делегирование начинается с описания результата, а не способа. </w:t></w:r><w:r><w:t>Контроль — по вехам.</w:t></w:r></w:p></w:body></w:document>')
    assert c.post("/api/kb?name=book.docx", content=buf.getvalue()).status_code == 201
    assert c.post("/api/kb?name=x.exe", content=b"123").status_code == 400
    assert c.post("/api/kb?name=bad.docx", content=b"not a zip").status_code == 400
    docs = c.get("/api/kb").json()
    assert [d["title"] for d in docs] == ["Привычки", "book"] and all(d["indexed"] == d["chunks"] for d in docs)
    # вопрос → фрагмент книги попадает в контекст, ссылка [S1] возвращается как источник
    fake.replies = ['{"reply":"Привяжите пробежку к ужину [S1].","commands":[]}']
    res = c.post("/api/ai/chat", json={"text": "как закрепить привычки и привязать новое действие"}).json()
    assert "ИСТОЧНИКИ" in fake.calls[-1]["messages"][-1]["content"] and "привязкой привычек" in fake.calls[-1]["messages"][-1]["content"]
    assert res["sources"][0]["kind"] == "library" and res["sources"][0]["title"] == "Привычки"
    ch = c.get(f"/api/kb/chunk/{res['sources'][0]['chunk']}").json()
    assert "привязкой привычек" in ch["text"]
    # библиотека выключена переключателем → источников нет
    fake.replies = ['{"reply":"ок","commands":[]}']
    c.post("/api/ai/chat", json={"text": "как закрепить привычки", "library": False})
    assert "ИСТОЧНИКИ" not in fake.calls[-1]["messages"][-1]["content"]
    c.delete(f"/api/kb/{docs[0]['id']}")
    assert len(c.get("/api/kb").json()) == 1 and c.get("/api/ai/status").json()["index"].get("kb", 0) == docs[1]["chunks"]


def test_kb_pdf(env):
    pypdf = pytest.importorskip("pypdf")
    c, _, _ = env
    import io
    w = pypdf.PdfWriter(); w.add_blank_page(width=200, height=200)
    buf = io.BytesIO(); w.write(buf)
    r = c.post("/api/kb?name=scan.pdf", content=buf.getvalue())
    assert r.status_code == 400 and "текстового слоя" in r.json()["error"]


def test_suggest_flow(env):
    c, fake, _ = env
    c.post("/api/kb?name=Привычки.txt", content=BOOK.encode("utf-8"))
    c.post("/api/ai/chat", json={"text": "x"}); call = fake.calls[-1]
    k = lambda t: node_key(call, t)
    fake.replies = [json.dumps({"suggestions": [
        {"title": "Привязать пробежку к ужину", "reason": "Регулярность 30%. В книге описана привязка привычек.", "source": "S1",
         "commands": [{"op": "create_node", "type": "barrier", "title": "Нет привязки ко времени"}, {"op": "link", "source": "$0", "target": k("Пробежка"), "edge_type": "influences", "weight": -0.5}]},
        {"title": "Отметить пробежку за сегодня", "reason": "…", "source": "data", "commands": [{"op": "check", "id": k("Пробежка")}]},      # факты — нельзя
        {"title": "Поставить цель на паузу", "reason": "Прогноз «не успеваю».", "source": "data", "commands": [{"op": "update_node", "id": k("Пробежать 10 км"), "status": "paused"}]},
        {"title": "Пить больше воды", "reason": "Общий совет.", "source": "general", "commands": []},
        {"title": "ок", "reason": "", "source": "data", "commands": []},                                                                    # слишком короткий заголовок
    ]}, ensure_ascii=False)]
    r = c.post("/api/ai/suggest", json={"analytics": ANALYT}).json()
    assert [a["title"] for a in r["added"]] == ["Привязать пробежку к ужину", "Поставить цель на паузу", "Пить больше воды"]
    sg = r["suggestions"]
    assert sg[0]["source"] == "library" and sg[0]["src"]["title"] == "Привычки" and "привязкой" in sg[0]["src"]["excerpt"]
    assert sg[0]["commands"][1] == {"op": "link", "source": "$0", "target": "run", "type": "influences", "weight": -0.5}
    assert sg[1]["commands"] == [{"op": "update_node", "id": "g10", "patch": {"status": "paused"}}] and sg[2]["source"] == "general"
    ctx = fake.calls[-1]["messages"][-1]["content"]
    assert "ИСТОЧНИКИ" in ctx and "Предложи не больше 5" in ctx and fake.calls[-1]["schema"]["required"] == ["suggestions"]
    assert c.get("/api/ai/status").json()["suggestedToday"] is True
    # решения: принять, отклонить, отложить
    for s_, st in zip(sg, ["accepted", "rejected", "snoozed"]):
        assert c.post(f"/api/ai/suggestions/{s_['id']}", json={"status": st}).status_code == 200
    assert c.post("/api/ai/suggestions/999", json={"status": "accepted"}).status_code == 400
    assert c.get("/api/ai/suggestions").json() == []                    # отложенная вернётся через неделю
    # повтор: отклонённое уходит в запрос, дубли не сохраняются
    fake.replies = [json.dumps({"suggestions": [{"title": "Поставить цель на паузу", "reason": "снова", "source": "data", "commands": []},
                                                 {"title": "Добавить контрмеру для барьера", "reason": "Барьер без контрмеры.", "source": "data", "commands": []}]}, ensure_ascii=False)]
    r = c.post("/api/ai/suggest", json={"analytics": ANALYT}).json()
    ctx = fake.calls[-1]["messages"][-1]["content"]
    assert "ОТКЛОНЕНО ПОЛЬЗОВАТЕЛЕМ:\n- Поставить цель на паузу" in ctx and "- Привязать пробежку к ужину" in ctx
    assert [a["title"] for a in r["added"]] == ["Добавить контрмеру для барьера"]


def test_suggest_respects_limit(env):
    c, fake, _ = env
    fake.replies = [json.dumps({"suggestions": [{"title": f"Подсказка номер {i}", "reason": "r", "source": "data", "commands": []} for i in range(8)]}, ensure_ascii=False)]
    assert len(c.post("/api/ai/suggest", json={}).json()["added"]) == 5
    n = len(fake.calls)
    r = c.post("/api/ai/suggest", json={}).json()
    assert r["added"] == [] and "неразобранных" in r["notes"][0] and len(fake.calls) == n      # модель не вызывалась


def test_question_drops_fact_commands(env):
    c, fake, _ = env
    c.post("/api/ai/chat", json={"text": "x"}); call = fake.calls[-1]
    cmds = [{"op": "check", "id": node_key(call, "Пробежка")}, {"op": "set_metric", "id": node_key(call, "Сон"), "value": 7.5}]
    fake.replies = [json.dumps({"reply": "Сделайте пробежку.", "commands": cmds})] * 2
    assert c.post("/api/ai/chat", json={"text": "Что мне сделать сегодня?"}).json()["commands"] == []
    assert len(c.post("/api/ai/chat", json={"text": "Отметь пробежку, сон 7,5"}).json()["commands"]) == 2


def test_web_search_and_plan(env):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    c, fake, _ = env
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append(self.path)
            if self.path.startswith("/w/api.php"):
                b = json.dumps({"query": {"pages": {"1": {"index": 1, "title": "Бег", "fullurl": "https://ru.wikipedia.org/wiki/Бег", "extract": "Дистанцию увеличивают не более чем на 10% в неделю."}}}}, ensure_ascii=False).encode()
            else:
                b = ('<div><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Frun&amp;rut=1">Как <b>бегать</b> дольше</a>'
                     '<a class="result__snippet" href="x">Чередуйте бег и <b>шаг</b>.</a></div>').encode()
            self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        # план: модель предлагает запросы, в сеть ничего не уходит
        fake.replies = ['{"queries":["как увеличить дистанцию бега до 10 км","  ",""]}']
        q = c.post("/api/ai/web/plan", json={"text": "как мне пробежать 10 км к апрелю?"}).json()["queries"]
        assert q == ["как увеличить дистанцию бега до 10 км"] and seen == []
        # интернет выключен — запросы не отправляются
        fake.replies = ['{"reply":"ок","commands":[]}']
        r = c.post("/api/ai/chat", json={"text": "как пробежать 10 км", "webQueries": q}).json()
        assert seen == [] and "выключен" in r["notes"][0]
        # включили: Википедия
        c.put("/api/ai/config", json={"ai": {"web": True, "webBase": base}})
        fake.replies = ['{"reply":"Прибавляйте не больше 10% в неделю [S1].","commands":[]}']
        r = c.post("/api/ai/chat", json={"text": "как пробежать 10 км", "webQueries": q, "library": False}).json()
        assert len(seen) == 1 and "gsrsearch=" in seen[0] and "10%25" not in seen[0]
        assert r["sources"] == [{"kind": "web", "title": "Бег", "url": "https://ru.wikipedia.org/wiki/Бег", "site": "Википедия", "query": q[0], "key": "S1",
                                 "excerpt": "Дистанцию увеличивают не более чем на 10% в неделю."}]
        assert "интернет: Бег" in fake.calls[-1]["messages"][-1]["content"]
        # DuckDuckGo: разбор страницы результатов
        c.put("/api/ai/config", json={"ai": {"webProvider": "duckduckgo"}})
        fake.replies = [json.dumps({"suggestions": [{"title": "Чередовать бег и шаг", "reason": "Так советуют для роста дистанции.", "source": "S1", "commands": []}]}, ensure_ascii=False)]
        r = c.post("/api/ai/suggest", json={"analytics": ANALYT, "webQueries": q, "library": False}).json()
        sg = r["suggestions"][0]
        assert sg["source"] == "web" and sg["src"]["url"] == "https://example.org/run" and sg["src"]["title"] == "Как бегать дольше" and "шаг" in sg["src"]["excerpt"]
    finally:
        srv.shutdown()
    # сайт недоступен — понятная заметка, ответ всё равно есть
    c.put("/api/ai/config", json={"ai": {"webBase": "http://127.0.0.1:9"}})
    fake.replies = ['{"reply":"ок","commands":[]}']
    r = c.post("/api/ai/chat", json={"text": "вопрос", "webQueries": ["бег"]}).json()
    assert r["reply"] == "ок" and "Нет доступа" in r["notes"][0]
    assert c.put("/api/ai/config", json={"ai": {"webProvider": "google"}}).status_code == 400


def test_static_files_not_cached(tmp_path):
    (tmp_path / "fe").mkdir(); (tmp_path / "fe" / "index.html").write_text("<html></html>")
    with TestClient(create_app(Config(tmp_path / "d"), static_dir=tmp_path / "fe")) as c:
        assert "no-cache" in c.get("/").headers["cache-control"]

def test_assistant_expands_book_search_with_personal_entry_for_comparison(env, monkeypatch):
    c, fake, _ = env
    personal = "Я считаю, что системное мышление помогает обнаруживать взаимосвязи и пересматривать представления о реальности."
    c.post("/api/sync", json={"journal": {"upsert": {
        "2026-11-10": {"text": personal, "type": "idea", "tags": ["системное мышление"]}
    }}})
    captured = []

    def capture_sources(self, queries, web_queries, use_library):
        captured.append(list(queries))
        return [], []

    monkeypatch.setattr(Assistant, "_sources", capture_sources)
    fake.replies = [
        json.dumps({"reply": "Сравнение: личная мысль и идея книги.", "commands": []}, ensure_ascii=False)
    ]
    c.post("/api/ai/chat", json={
        "text": "Сопоставь мою личную мысль с идеями книги о системном мышлении",
        "library": True,
    })

    assert len(captured) == 1
    assert captured[0][0].startswith("Сопоставь мою личную мысль")
    assert personal in captured[0][1:]

def test_library_retrieves_more_candidates_for_each_query(env, monkeypatch):
    from lifegraph.ai import assistant as ai_module

    c, fake, cfg = env
    payload = ("Системное мышление рассматривает взаимосвязи элементов, границы системы и модели восприятия. " * 35).encode("utf-8")
    assert c.post("/api/kb?name=systems.txt", content=payload).status_code == 201
    ai = Assistant(cfg, client_factory=lambda settings: fake, today=lambda: TODAY)
    calls = []
    original_search = ai_module.memory.search

    def recording_search(conn, kind, query_vec, model, k=5):
        if kind == "kb":
            calls.append(k)
        return original_search(conn, kind, query_vec, model, k)

    monkeypatch.setattr(ai_module.memory, "search", recording_search)
    ai._library(["системное мышление", "границы ментальных моделей"])

    assert len(calls) == 2
    assert calls == [4, 4]



def test_all_node_descriptions_are_in_assistant_and_suggestion_context(env):
    c, fake, _ = env
    descriptions = {
        "g10": "Результат: поддерживать физическое и психологическое здоровье.",
        "run": "Хочу развить выносливость и снизить напряжение после рабочего дня.",
        "res": "Свободное время ограничено рабочими обязанностями.",
    }
    nodes = [
        {"id": "g10", "type": "goal", "title": "Пробежать 10 км", "status": "active", "importance": 5, "desc": descriptions["g10"]},
        {"id": "run", "type": "habit", "title": "Пробежка", "status": "active", "desc": descriptions["run"],
         "minutes": 25, "schedule": {"mode": "perWeek", "n": 5}},
        {"id": "res", "type": "resource", "title": "Свободное время", "desc": descriptions["res"], "capacity": 120, "unit": "мин"},
    ]
    edges = [{"id": "e_desc_test", "source": "run", "target": "res", "type": "influences", "weight": 0.7}]
    assert c.post("/api/sync", json={"nodes": {"upsert": nodes}, "edges": {"upsert": edges}}).status_code == 200
    fake.replies = ['{"reply":"Учёл описания.","commands":[]}']
    c.post("/api/ai/chat", json={"text": "Проанализируй мою систему", "library": False})
    context = "\\n".join(m["content"] for m in fake.calls[-1]["messages"])
    assert "ОПИСАНИЯ ВСЕХ ЭЛЕМЕНТОВ" in context
    assert "minutes" in context and "schedule" in context and "capacity" in context
    assert "Пробежка —influences (+0.7)→ Свободное время" in context
    for desc in descriptions.values():
        assert desc in context

    fake.replies = ['{"suggestions":[]}']
    c.post("/api/ai/suggest", json={})
    context = "\\n".join(m["content"] for m in fake.calls[-1]["messages"])
    assert "Пробежка —influences (+0.7)→ Свободное время" in context
    for desc in descriptions.values():
        assert desc in context


def test_ai_can_propose_description_edits_but_does_not_apply_them(env):
    c, fake, _ = env
    c.post("/api/ai/chat", json={"text": "x"})
    key = node_key(fake.calls[-1], "Пробежка")
    fake.replies = [json.dumps({"reply": "Предлагаю уточнить описание привычки.", "commands": [
        {"op": "update_node", "id": key, "desc": "Пробежка поддерживает выносливость и восстановление."}
    ]}, ensure_ascii=False)]
    result = c.post("/api/ai/chat", json={"text": "Уточни описание пробежки"}).json()
    assert result["commands"] == [{"op": "update_node", "id": "run", "patch": {
        "desc": "Пробежка поддерживает выносливость и восстановление."
    }}]
    state = c.get("/api/state").json()
    assert next(n for n in state["nodes"] if n["id"] == "run").get("desc", "") == ""


def test_ai_suggestion_interval_setting_is_validated(env):
    c, _, _ = env
    assert c.put("/api/ai/config", json={"ai": {"autoSuggestIntervalDays": 7}}).status_code == 200
    assert c.get("/api/ai/config").json()["ai"]["autoSuggestIntervalDays"] == 7
    bad = c.put("/api/ai/config", json={"ai": {"autoSuggestIntervalDays": 2}})
    assert bad.status_code == 400 and "1, 3, 7, 14 или 30" in bad.json()["error"]


def test_model_change_marks_proactive_review_due(env):
    c, fake, cfg = env
    fake.replies = ['{"suggestions":[]}']
    c.post("/api/ai/suggest", json={})
    assert c.get("/api/ai/status").json()["suggestionDue"] is False
    updated = {"id": "run", "type": "habit", "title": "Пробежка", "status": "active",
               "desc": "Новое описание: прогулка после обеда для восстановления."}
    assert c.post("/api/sync", json={"nodes": {"upsert": [updated]}}).status_code == 200
    assert c.get("/api/ai/status").json()["suggestionDue"] is True


def test_life_system_neutral_element_in_ai_context(env):
    c, fake, _ = env
    assert c.post("/api/sync", json={"nodes": {"upsert": [{"id": "interest", "type": "element", "title": "Интерес к философии", "nature": "intention"}]}}).status_code == 200
    c.post("/api/ai/chat", json={"text": "Интерес к философии"})
    call = fake.calls[-1]
    k = node_key(call, "Интерес к философии")
    fake.replies = [json.dumps({"reply": "Предлагаю связь", "commands": [{"op": "link", "source": k, "target": node_key(call, "Выносливость"), "edge_type": "relates"}]}, ensure_ascii=False)]
    result = c.post("/api/ai/chat", json={"text": "Свяжи элементы"}).json()
    assert result["commands"] == [{"op": "link", "source": "interest", "target": "end", "type": "relates", "weight": 1.0}]



def test_finance_context_is_opt_in_and_read_only_for_assistant(env):
    c, fake, _ = env
    finance_url = "/api/modules/finance"
    assert c.post(finance_url + "/accounts", json={
        "id": "ai_private_account", "name": "Основная карта", "opening": 250000,
        "account_type": "bank", "archived": False,
    }).status_code == 200
    assert c.post(finance_url + "/operations", json={
        "id": "ai_private_income", "date": "2026-11-05", "kind": "income",
        "amount": 125000, "account_id": "ai_private_account",
        "note": "Содержимое личной банковской заметки",
    }).status_code == 200

    fake.replies = ['{"reply":"Без финансового контекста.","commands":[]}']
    assert c.post("/api/ai/chat", json={"text": "Привет", "library": False}).status_code == 200
    default_context = fake.calls[-1]["messages"][1]["content"]
    assert "ФИНАНСОВЫЙ КОНТЕКСТ" not in default_context
    assert "Содержимое личной банковской заметки" not in default_context

    fake.replies = ['{"reply":"Показываю финансовую сводку.","commands":[]}']
    before = c.get(finance_url).json()
    response = c.post("/api/ai/chat", json={
        "text": "Объясни мой денежный поток", "library": False, "includeFinance": True,
    })
    assert response.status_code == 200, response.text
    included_context = fake.calls[-1]["messages"][1]["content"]
    assert "ФИНАНСОВЫЙ КОНТЕКСТ" in included_context
    assert "Основная карта" in included_context
    assert '"month":"2026-11"' in included_context
    assert '"income_minor":125000' in included_context
    assert "Содержимое личной банковской заметки" not in included_context
    assert c.get(finance_url).json() == before


def test_finance_exchange_and_unclassified_legacy_history_are_isolated(env):
    c, fake, cfg = env

    # Обычный диалог после обновления должен оставаться доступным в истории.
    safe_user = "SAFE_HISTORY_USER_MARKER_6c8a"
    safe_assistant = "SAFE_HISTORY_ASSISTANT_MARKER_2f91"
    fake.replies = [json.dumps({"reply": safe_assistant, "commands": []})]
    assert c.post("/api/ai/chat", json={"text": safe_user, "library": False}).status_code == 200

    # Сообщения, записанные предыдущей версией приложения, не имеют признака
    # финансовой изоляции. Их нельзя считать безопасными по умолчанию.
    legacy_user = "LEGACY_UNCLASSIFIED_USER_MARKER_98a1"
    legacy_assistant = "LEGACY_UNCLASSIFIED_ASSISTANT_MARKER_7b43"
    with db.session(cfg) as conn:
        memory.add_message(conn, "user", "assistant", legacy_user)
        memory.add_message(conn, "assistant", "assistant", legacy_assistant,
                           {"commands": [], "stats": {}})

    finance_url = "/api/modules/finance"
    assert c.post(finance_url + "/accounts", json={
        "id": "history_private_account", "name": "Закрытый счёт", "opening": 250000,
        "account_type": "bank", "archived": False,
    }).status_code == 200
    assert c.post(finance_url + "/operations", json={
        "id": "history_private_income", "date": "2026-11-05", "kind": "income",
        "amount": 125000, "account_id": "history_private_account",
        "note": "Секретная заметка для проверки изоляции",
    }).status_code == 200

    finance_user = "FINANCE_USER_PRIVATE_MARKER_31ad"
    finance_assistant = "FINANCE_ASSISTANT_PRIVATE_MARKER_42be: доход 125000 копеек"
    fake.replies = [json.dumps({"reply": finance_assistant, "commands": []}, ensure_ascii=False)]
    response = c.post("/api/ai/chat", json={
        "text": finance_user, "library": False, "includeFinance": True,
    })
    assert response.status_code == 200, response.text
    finance_prompt = "\\n".join(m["content"] for m in fake.calls[-1]["messages"])
    assert "ФИНАНСОВЫЙ КОНТЕКСТ" in finance_prompt
    assert "Закрытый счёт" in finance_prompt
    assert '"income_minor":125000' in finance_prompt

    # После снятия opt-in финансовый обмен и вся неразмеченная старая история
    # не должны попасть ни в одну часть нового prompt; обычная история остаётся.
    fake.replies = ['{"reply":"Обычный ответ без финансового контекста.","commands":[]}']
    response = c.post("/api/ai/chat", json={
        "text": "Продолжим обычный разговор", "library": False,
    })
    assert response.status_code == 200, response.text
    next_prompt = "\\n".join(m["content"] for m in fake.calls[-1]["messages"])

    assert safe_user in next_prompt
    assert safe_assistant in next_prompt
    for private_value in (
        legacy_user, legacy_assistant, finance_user, finance_assistant,
        "Секретная заметка для проверки изоляции",
    ):
        assert private_value not in next_prompt
    assert "ФИНАНСОВЫЙ КОНТЕКСТ" not in fake.calls[-1]["messages"][1]["content"]

    with db.reader(cfg) as conn:
        saved = memory.history(conn, 20)
    finance_pair = [m for m in saved if m["content"] in (finance_user, finance_assistant)]
    assert len(finance_pair) == 2
    assert all(m["meta"].get("includes_finance") is True for m in finance_pair)

