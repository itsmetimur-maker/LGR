from __future__ import annotations
import datetime as dt
import json
import sys
from pathlib import Path

from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.assistant import Assistant
from lifegraph.app import create_app
from lifegraph.config import Config


TODAY = dt.date(2026, 11, 14)
AUDIT = """1. Полнота модели
ФАКТ: представлены сферы «Здоровье» и цель «Поддерживать энергию».

2. Согласованность
ФАКТ: привычка «Прогулка» входит в цель «Поддерживать энергию».

3. Результативность
ФАКТ: у привычки есть отметки, а цель связана с метрикой «Сон».

4. Динамика
ФАКТ: значения сна за период менялись; дневник содержит записи о нагрузке.

5. Системные противоречия
ГИПОТЕЗА: переработки могут конкурировать со временем для прогулок.

6. Пробелы
ПРОБЕЛ ДАННЫХ: недостаточно измерений, чтобы установить причинную связь.

7. Пять наиболее важных наблюдений
1. Есть цель и поддерживающая привычка — это связывает намерение с поведением.
2. Метрика сна измеряет цель — появляется проверяемый критерий.
3. В дневнике отмечена нагрузка — возможен контекст для динамики.
4. Есть барьер переработок — важно учитывать ограничения.
5. Часть влияний остаётся гипотезой — нельзя считать корреляцию причиной.
"""


class FakeOllama:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def models(self):
        return [{"name": "qwen3:8b"}, {"name": "bge-m3:latest"}]

    def loaded(self):
        return []

    def chat(self, model, messages, **kwargs):
        self.calls.append({"model": model, "messages": messages, **kwargs})
        return {"content": self.replies.pop(0), "ms": 12, "loadMs": 0, "promptMs": 2,
                "promptTokens": 1500, "evalTokens": 900, "tokensPerSec": 35.0}


def test_life_audit_retries_incomplete_answer_and_is_read_only(tmp_path):
    cfg = Config(tmp_path / "data")
    fake = FakeOllama(["Аудит модели жизни проведён. Ниже — анализ.", AUDIT])
    ai = Assistant(cfg, client_factory=lambda settings: fake, today=lambda: TODAY)
    app = create_app(cfg, static_dir=tmp_path / "no-frontend", assistant=ai)
    with TestClient(app) as client:
        seeded = client.post("/api/sync", json={
            "nodes": {"upsert": [
                {"id": "sphere-health", "type": "sphere", "title": "Здоровье", "desc": "Поддерживать физическое состояние."},
                {"id": "goal-energy", "type": "goal", "title": "Поддерживать энергию", "status": "active"},
                {"id": "habit-walk", "type": "habit", "title": "Прогулка", "status": "active", "schedule": {"mode": "days", "days": [1, 2, 3, 4, 5, 6, 7]}},
                {"id": "action-plan", "type": "action", "title": "Планировать нагрузку", "status": "active"},
                {"id": "skill-plan", "type": "skill", "title": "Планирование"},
                {"id": "metric-sleep", "type": "metric", "title": "Сон", "unit": "ч"},
                {"id": "resource-time", "type": "resource", "title": "Свободное время", "capacity": 4},
                {"id": "barrier-overtime", "type": "barrier", "title": "Переработки"},
            ]},
            "edges": {"upsert": [
                {"id": "e1", "source": "goal-energy", "target": "sphere-health", "type": "part", "weight": 1},
                {"id": "e2", "source": "habit-walk", "target": "goal-energy", "type": "part", "weight": 1},
                {"id": "e3", "source": "action-plan", "target": "goal-energy", "type": "part", "weight": 1},
                {"id": "e4", "source": "metric-sleep", "target": "goal-energy", "type": "measures", "weight": 1},
                {"id": "e5", "source": "barrier-overtime", "target": "goal-energy", "type": "influences", "weight": -0.5},
                {"id": "e6", "source": "action-plan", "target": "resource-time", "type": "uses", "weight": 1},
            ]},
            "checks": {"upsert": {
                "2026-11-12|habit-walk": {"result": "done"},
                "2026-11-13|habit-walk": {"result": "missed"},
            }},
            "metricValues": {"upsert": [
                ["metric-sleep", "2026-11-12", 6.0],
                ["metric-sleep", "2026-11-13", 7.0],
            ]},
            "journal": {"upsert": {
                "2026-11-13": {"text": "Переработал, не хватило времени на прогулку.", "type": "error", "tags": ["работа", "время"]}
            }},
        })
        assert seeded.status_code == 200
        before = client.get("/api/state").json()
        result = client.post("/api/ai/chat", json={"mode": "audit", "days": 30, "analytics": {}}).json()
        after = client.get("/api/state").json()

    assert result["mode"] == "audit"
    assert result["reply"] == AUDIT.strip()
    assert result["commands"] == []
    assert len(fake.calls) == 2
    first_context = fake.calls[0]["messages"][1]["content"]
    assert '"Здоровье"' in first_context
    assert '"Переработки"' in first_context
    assert '"id":"habit-walk"' in first_context  # ID нужны только для однозначной идентификации узлов
    assert "2026-11-13" in first_context
    assert "Прогулка" in first_context and "Переработал" in first_context
    assert fake.calls[0]["num_predict"] == 1800
    assert "все семь разделов" in fake.calls[1]["messages"][-1]["content"]
    assert before["nodes"] == after["nodes"]
    assert before["edges"] == after["edges"]
    assert before["checks"] == after["checks"]
    assert before["metricValues"] == after["metricValues"]
    assert before["journal"] == after["journal"]
