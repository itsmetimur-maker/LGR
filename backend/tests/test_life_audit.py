from __future__ import annotations
import datetime as dt
import json
import sys
from pathlib import Path

from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.assistant import Assistant, prompt
from lifegraph.ai.audit import _first_pass_evidence, _second_pass_evidence, _missing_headings, _complete, _decode_sections, _response_schema
from lifegraph.ai.ollama import OllamaError
from lifegraph.app import create_app
from lifegraph.config import Config


TODAY = dt.date(2026, 11, 14)
AUDIT_PART_1 = """1. Полнота модели
ФАКТ: представлены сфера «Здоровье» и цель «Поддерживать энергию».

2. Согласованность
ФАКТ: привычка «Прогулка» связана с целью «Поддерживать энергию».
"""

AUDIT_PART_2 = """3. Результативность
ФАКТ: у привычки есть отметки, цель связана с метрикой «Сон».

4. Динамика
ФАКТ: за период записаны два значения сна и одна запись дневника.
"""

AUDIT_PART_3 = """5. Системные противоречия
ГИПОТЕЗА: переработки могут конкурировать со временем для прогулок.

6. Пробелы
ПРОБЕЛ ДАННЫХ: двух измерений недостаточно для вывода о тенденции.

7. Пять наиболее важных наблюдений
1. Есть цель и поддерживающая привычка — намерение связано с поведением.
2. Метрика сна измеряет цель — есть проверяемый критерий.
3. В дневнике отмечена нагрузка — доступен контекст.
4. Есть барьер переработок — важно учитывать ограничения.
5. Причинность не доказана — корреляцию нельзя считать причиной.
"""

AUDIT_JSON_PART_1 = json.dumps({
    "section_1": "ФАКТ: представлены сфера «Здоровье» и цель «Поддерживать энергию».",
    "section_2": "ФАКТ: привычка «Прогулка» связана с целью «Поддерживать энергию».",
}, ensure_ascii=False)
AUDIT_JSON_PART_2 = json.dumps({
    "section_3": "ФАКТ: у привычки есть отметки, цель связана с метрикой «Сон».",
    "section_4": "ФАКТ: за период записаны два значения сна и одна запись дневника.",
}, ensure_ascii=False)
AUDIT_JSON_PART_3 = json.dumps({
    "section_5": "ГИПОТЕЗА: переработки могут конкурировать со временем для прогулок.",
    "section_6": "ПРОБЕЛ ДАННЫХ: двух измерений недостаточно для вывода о тенденции.",
    "section_7": {
        "finding_1": "Есть цель и поддерживающая привычка — намерение связано с поведением.",
        "finding_2": "Метрика сна измеряет цель — есть проверяемый критерий.",
        "finding_3": "В дневнике отмечена нагрузка — доступен контекст.",
        "finding_4": "Есть барьер переработок — важно учитывать ограничения.",
        "finding_5": "Причинность не доказана — корреляцию нельзя считать причиной.",
    },
}, ensure_ascii=False)


class FakeOllama:
    def __init__(self, reply):
        self.replies = reply if isinstance(reply, list) else [reply]
        self.calls = []

    def models(self):
        return [{"name": "qwen3:8b"}, {"name": "bge-m3:latest"}]

    def loaded(self):
        return []

    def chat(self, model, messages, **kwargs):
        self.calls.append({"model": model, "messages": messages, **kwargs})
        reply = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]
        return {"content": reply, "ms": 12, "loadMs": 0, "promptMs": 2,
                "promptTokens": 900, "evalTokens": 500, "tokensPerSec": 35.0,
                "doneReason": "stop", "thinking": getattr(self, "thinking", "")}


def _seed(client):
    return client.post("/api/sync", json={
        "nodes": {"upsert": [
            {"id": "sphere-health", "type": "sphere", "title": "Здоровье", "desc": "Поддерживать физическое состояние."},
            {"id": "goal-energy", "type": "goal", "title": "Поддерживать энергию", "status": "active"},
            {"id": "habit-walk", "type": "habit", "title": "Прогулка", "status": "active", "schedule": {"mode": "days", "days": [1, 2, 3, 4, 5, 6, 7]}},
            {"id": "action-plan", "type": "action", "title": "Планировать нагрузку", "status": "active"},
            {"id": "skill-plan", "type": "skill", "title": "Планирование"},
            {"id": "metric-sleep", "type": "metric", "title": "Сон", "unit": "ч",
             "target": 7, "agg": "avg", "better": "up"},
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
            "2026-11-13|habit-walk": {"result": "skip"},
        }},
        "metricValues": {"upsert": [
            ["metric-sleep", "2026-11-12", 6.0], ["metric-sleep", "2026-11-13", 7.0],
        ]},
        "journal": {"upsert": {
            "2026-11-13": {"text": "Переработал, не хватило времени на прогулку.", "type": "error", "tags": ["работа", "время"]}
        }},
    })


def test_life_audit_uses_three_compact_non_thinking_requests_and_is_read_only(tmp_path):
    cfg = Config(tmp_path / "data")
    cfg.ensure()
    (cfg.data_dir / "device.json").write_text(
        json.dumps({"ai": {"numCtx": 32768}}), encoding="utf-8"
    )
    fake = FakeOllama([AUDIT_JSON_PART_1, AUDIT_JSON_PART_2, AUDIT_JSON_PART_3])
    ai = Assistant(cfg, client_factory=lambda settings: fake, today=lambda: TODAY)
    app = create_app(cfg, static_dir=tmp_path / "no-frontend", assistant=ai)
    with TestClient(app) as client:
        assert _seed(client).status_code == 200
        before = client.get("/api/state").json()
        result = client.post("/api/ai/chat", json={"mode": "audit", "days": 30, "analytics": {}}).json()
        after = client.get("/api/state").json()

    assert result["mode"] == "audit"
    audit_prompt = prompt("audit")
    assert "направление строго от поля from к полю to" in audit_prompt
    assert "Не называй связь отсутствующей" in audit_prompt
    assert "first, last и samples" in audit_prompt
    assert "не заявляй устойчивый тренд" in audit_prompt
    assert "тестовых/синтетических данных" in audit_prompt
    assert "isolated_nodes" in audit_prompt
    assert "metric_target_evaluations" in audit_prompt
    assert "не доказывает превышение его capacity" in audit_prompt
    assert "не является системным противоречием автоматически" in audit_prompt
    assert "СТРУКТУРИРОВАННЫЙ JSON" in audit_prompt
    assert result["reply"] == (AUDIT_PART_1.strip() + "\n\n" + AUDIT_PART_2.strip() + "\n\n" + AUDIT_PART_3.strip())
    assert result["commands"] == []
    assert len(fake.calls) == 3
    assert result["auditComplete"] is True
    assert result["auditParts"] == 3
    assert [x["pass"] for x in result["auditDiagnostics"]] == ["1-2", "3-4", "5-7"]
    assert all(x["complete"] for x in result["auditDiagnostics"])
    assert result["auditDiagnostics"][0]["doneReason"] == "stop"
    assert result["auditDiagnostics"][0]["evalTokensPerAttempt"] == [500]
    assert result["auditDiagnostics"][0]["requestedNumPredictPerAttempt"] == [1600]
    assert result["auditDiagnostics"][0]["evalCountExceedsNumPredict"] is False
    for call in fake.calls:
        assert call["think"] is False
        assert call["num_ctx"] == 16384
    assert [call["num_predict"] for call in fake.calls] == [1600, 1200, 900]
    assert [call["schema"]["required"] for call in fake.calls] == [
        ["section_1", "section_2"],
        ["section_3", "section_4"],
        ["section_5", "section_6", "section_7"],
    ]
    assert fake.calls[2]["schema"]["properties"]["section_7"]["required"] == [
        "finding_1", "finding_2", "finding_3", "finding_4", "finding_5",
    ]
    context = fake.calls[0]["messages"][1]["content"]
    payload = json.loads(context[context.index("{"):])
    assert payload["inventory"] == {
        "nodes_by_type": {"action": 1, "barrier": 1, "goal": 1, "habit": 1, "metric": 1,
                          "resource": 1, "skill": 1, "sphere": 1},
        "nodes_total": 8, "edges_total": 6, "checks_total": 2, "check_elements_total": 1,
        "metric_series": 1, "metric_samples_total": 2, "journal_entries": 1,
    }
    assert set(payload) == {"period", "inventory", "nodes", "semantic_edges", "structural_facts"}
    assert payload["structural_facts"]["isolated_nodes"] == ["Планирование"]
    assert payload["structural_facts"]["isolated_nodes_count"] == 1
    assert payload["structural_facts"]["edge_type_counts"] == {
        "influences": 1, "measures": 1, "part": 3, "uses": 1,
    }
    assert payload["structural_facts"]["shared_resources"] == []
    assert "Переработал" not in context
    assert "Прогулка" in context
    middle_context = fake.calls[1]["messages"][1]["content"]
    middle_payload = json.loads(middle_context[middle_context.index("{"):])
    assert middle_payload["metric_statistics"][0]["mean"] == 6.5
    assert middle_payload["metric_statistics"][0]["target"] == 7
    assert middle_payload["metric_statistics"][0]["observed_for_target"] == 6.5
    assert middle_payload["metric_statistics"][0]["target_status"] == "не достигнуто"
    assert middle_payload["metric_target_evaluations"] == [{
        "name": "Сон", "unit": "ч", "target": 7, "observed": 6.5,
        "aggregation": "avg", "samples": 2, "status": "не достигнуто",
    }]
    assert middle_payload["habit_action_check_summary"][0]["results"] == {"done": 1, "skip": 1}
    assert "Переработал" in middle_context
    assert "Заполни поля section_1 и section_2" in fake.calls[0]["messages"][1]["content"]
    assert "только разделы 1" in fake.calls[0]["messages"][0]["content"]
    assert "АНАЛИЗ МЕТРИК" not in fake.calls[0]["messages"][0]["content"]
    assert "Заполни поля section_3 и section_4" in fake.calls[1]["messages"][1]["content"]
    second_context = fake.calls[2]["messages"][1]["content"]
    assert "Заполни поля section_5, section_6 и section_7" in second_context
    assert "не более 20 слов" in second_context
    second_payload = json.loads(second_context[second_context.index("{"):])
    assert len(second_payload["journal"]) <= 8
    assert "Переработал" in second_context
    assert before["nodes"] == after["nodes"]
    assert before["edges"] == after["edges"]
    assert before["checks"] == after["checks"]
    assert before["metricValues"] == after["metricValues"]
    assert before["journal"] == after["journal"]


def test_life_audit_does_not_retry_a_truncated_answer(tmp_path):
    cfg = Config(tmp_path / "data")
    fake = FakeOllama(['{"section_1":"' + ("А" * 1200)])
    fake.thinking = "THINKING_SECRET: это поле не должно попадать в диагностику"
    ai = Assistant(cfg, client_factory=lambda settings: fake, today=lambda: TODAY)
    app = create_app(cfg, static_dir=tmp_path / "no-frontend", assistant=ai)
    with TestClient(app) as client:
        result = client.post("/api/ai/chat", json={"mode": "audit", "days": 7, "analytics": {}}).json()
    assert len(fake.calls) == 1
    assert "Аудит не завершён" in result["reply"]
    assert result["auditComplete"] is False
    assert result["auditParts"] == 0
    assert result["auditDiagnostics"][0]["doneReason"] == "stop"
    diagnostic = result["auditDiagnostics"][0]
    assert diagnostic["contentChars"] > 600
    assert diagnostic["validationError"]
    assert len(diagnostic["responseExcerpt"]) == 600
    assert diagnostic["responseExcerpt"].startswith('{"section_1":')
    assert "THINKING_SECRET" not in json.dumps(result, ensure_ascii=False)
    assert "причина завершения — stop" in result["reply"]
    assert "prompt-токенов — 900" in result["reply"]
    assert "лимит генерации — 1600" in result["reply"]
    assert result["commands"] == []



def test_life_audit_repairs_content_validation_once(tmp_path):
    short_answer = json.dumps({
        "section_1": "Анализ структуры",
        "section_2": "Оценка действий",
    }, ensure_ascii=False)
    fake = FakeOllama([short_answer, AUDIT_JSON_PART_1, AUDIT_JSON_PART_2, AUDIT_JSON_PART_3])
    cfg = Config(tmp_path / "data")
    ai = Assistant(cfg, client_factory=lambda settings: fake, today=lambda: TODAY)
    app = create_app(cfg, static_dir=tmp_path / "no-frontend", assistant=ai)
    with TestClient(app) as client:
        result = client.post("/api/ai/chat", json={"mode": "audit", "days": 7, "analytics": {}}).json()

    assert len(fake.calls) == 4
    assert result["auditComplete"] is True
    assert result["auditParts"] == 3
    assert result["commands"] == []
    repair_messages = fake.calls[1]["messages"]
    assert len(repair_messages) == 4
    assert repair_messages[2]["content"] == short_answer
    assert "исправь" in repair_messages[3]["content"].lower()
    first_pass = result["auditDiagnostics"][0]
    assert first_pass["complete"] is True
    assert first_pass["repairAttempted"] is True
    assert "section_1 должно содержать не менее 40 символов" in first_pass["initialValidationError"]
    assert first_pass["repairDoneReason"] == "stop"
    assert first_pass["promptTokens"] == 1800
    assert first_pass["evalTokens"] == 1000


def test_life_audit_stops_after_one_failed_repair(tmp_path):
    short_answer = json.dumps({
        "section_1": "Анализ структуры",
        "section_2": "Оценка действий",
    }, ensure_ascii=False)
    fake = FakeOllama([short_answer, short_answer, AUDIT_JSON_PART_2, AUDIT_JSON_PART_3])
    cfg = Config(tmp_path / "data")
    ai = Assistant(cfg, client_factory=lambda settings: fake, today=lambda: TODAY)
    app = create_app(cfg, static_dir=tmp_path / "no-frontend", assistant=ai)
    with TestClient(app) as client:
        result = client.post("/api/ai/chat", json={"mode": "audit", "days": 7, "analytics": {}}).json()

    assert len(fake.calls) == 2
    assert result["auditComplete"] is False
    assert result["auditParts"] == 0
    assert result["commands"] == []
    diagnostic = result["auditDiagnostics"][0]
    assert diagnostic["complete"] is False
    assert diagnostic["repairAttempted"] is True
    assert "должно содержать не менее 40 символов" in diagnostic["validationError"]
    assert "Данные LifeGraph не изменены" in result["reply"]


def test_life_audit_first_pass_evidence_omits_unneeded_time_series_and_journal():
    source = {
        "period": {"from": "2026-10-16", "to": "2026-11-14", "days": 30},
        "inventory": {"nodes_total": 1, "edges_total": 1},
        "nodes": [{"type": "Цель", "title": "Проверить гипотезу", "description": "Описание " * 80,
                   "attributes": {"large": "не передавать"}}],
        "semantic_edges": [{"from_id": "a", "to_id": "b", "from": "Действие", "from_type": "Действие",
                            "relation": "requires", "weight": 1, "to": "Цель", "to_type": "Цель",
                            "comment": "лишний комментарий"}],
        "structural_facts": {"isolated_nodes": [], "edge_type_counts": {"requires": 1}},
        "metric_statistics": [{"name": "Метрика"}],
        "habit_action_check_summary": [{"element": "Привычка"}],
        "journal": [{"text": "Лишняя запись"}],
    }
    compact = json.loads(_first_pass_evidence(json.dumps(source, ensure_ascii=False)))
    assert set(compact) == {"period", "inventory", "nodes", "semantic_edges", "structural_facts"}
    assert "description" not in compact["nodes"][0]
    assert "tags" not in compact["nodes"][0]
    assert "attributes" not in compact["nodes"][0]
    assert "comment" not in compact["semantic_edges"][0]


def test_life_audit_second_pass_evidence_reduces_long_descriptions_and_journal():
    source = {
        "period": {"from": "2026-10-16", "to": "2026-11-14", "days": 30},
        "inventory": {"nodes_total": 1, "edges_total": 0},
        "nodes": [{"type": "Цель", "title": "Проверить гипотезу",
                   "description": "Описание " * 80}],
        "semantic_edges": [],
        "habit_action_check_summary": [],
        "metric_statistics": [],
        "journal": [
            {"date": f"2026-11-{day:02d}", "type": "entry", "tags": [],
             "text": "Запись " * 50}
            for day in range(1, 11)
        ],
        "data_quality_rules": ["Использовать только факты."],
    }
    compact = json.loads(_second_pass_evidence(json.dumps(source, ensure_ascii=False)))

    assert len(compact["journal"]) == 8
    assert len(compact["nodes"][0]["description"]) == 180
    assert "structural_facts" in compact
    assert "metric_target_evaluations" in compact
    assert compact["inventory"] == source["inventory"]
    assert compact["semantic_edges"] == source["semantic_edges"]


def test_life_audit_validator_rejects_empty_duplicate_and_out_of_order_sections():
    empty = "\n".join(f"{i}. {heading}" for i, heading in enumerate(
        ("Полнота модели", "Согласованность", "Результативность", "Динамика",
         "Системные противоречия", "Пробелы", "Пять наиболее важных наблюдений"), 1))
    assert _missing_headings(empty, 1, 2)
    duplicate = AUDIT_PART_1.replace("2. Согласованность", "1. Полнота модели\nТекст\n\n2. Согласованность")
    assert any("Повторяется" in item for item in _missing_headings(duplicate, 1, 2))
    out_of_order = "2. Согласованность\nЕсть содержательный факт.\n\n1. Полнота модели\nЕсть содержательный факт."
    assert any("порядок" in item.lower() for item in _missing_headings(out_of_order, 1, 2))
    preface = "Ваш LifeGraph представляет собой комплексную модель.\n\n" + AUDIT_PART_1
    assert any("Перед первым разделом" in item for item in _missing_headings(preface, 1, 2))


def test_life_audit_validator_requires_five_distinct_numbered_findings():
    malformed = AUDIT_PART_3.replace(
        "2. Метрика сна измеряет цель — есть проверяемый критерий.",
        "1. Метрика сна измеряет цель — есть проверяемый критерий.",
    )
    assert not _complete(AUDIT_PART_1 + AUDIT_PART_2 + malformed)
    assert _complete(AUDIT_PART_1 + AUDIT_PART_2 + AUDIT_PART_3)


def test_life_audit_json_schema_and_decoder_require_exact_fields_and_five_findings():
    schema = _response_schema(5, 7)
    assert schema["required"] == ["section_5", "section_6", "section_7"]
    assert schema["properties"]["section_5"]["maxLength"] == 420
    assert schema["properties"]["section_5"]["minLength"] == 40
    assert schema["properties"]["section_7"]["properties"]["finding_1"]["maxLength"] == 180
    assert schema["properties"]["section_7"]["required"] == [
        "finding_1", "finding_2", "finding_3", "finding_4", "finding_5",
    ]

    payload = {
        "section_5": "ФАКТ: проверенные связи графа не подтверждают конкретного структурного противоречия.",
        "section_6": "ПРОБЕЛ ДАННЫХ: отсутствуют дополнительные измерения метрики сна и регулярные записи дневника за период.",
        "section_7": {
            f"finding_{i}": f"Наблюдение номер {i} имеет подтверждение в данных."
            for i in range(1, 6)
        },
    }
    rendered, errors = _decode_sections(json.dumps(payload, ensure_ascii=False), 5, 7)
    assert not errors
    assert _complete(AUDIT_PART_1 + AUDIT_PART_2 + rendered)

    del payload["section_7"]["finding_5"]
    rendered, errors = _decode_sections(json.dumps(payload, ensure_ascii=False), 5, 7)
    assert not rendered
    assert any("finding_1–finding_5" in error for error in errors)

    too_short = {
        "section_5": "Только общий вывод без подтверждающих данных.",
        "section_6": "ПРОБЕЛ ДАННЫХ: требуется больше записей дневника и измерений метрики сна.",
        "section_7": {
            f"finding_{i}": f"Наблюдение {i} подтверждается конкретной записью и связью графа."
            for i in range(1, 6)
        },
    }
    rendered, errors = _decode_sections(json.dumps(too_short, ensure_ascii=False), 5, 7)
    assert not rendered
    assert any("не менее 8 слов" in error for error in errors)

    too_long = {
        "section_5": " ".join(["ФАКТ"] * 101),
        "section_6": "ПРОБЕЛ ДАННЫХ: требуется больше записей дневника и измерений метрики сна.",
        "section_7": {
            f"finding_{i}": f"Наблюдение {i} подтверждается конкретной записью и связью графа."
            for i in range(1, 6)
        },
    }
    rendered, errors = _decode_sections(json.dumps(too_long, ensure_ascii=False), 5, 7)
    assert not rendered
    assert any("лимит 40 слов" in error for error in errors)

    too_long_finding = {
        "section_5": "ФАКТ: пример структурного противоречия отсутствует в проверенных связях графа LifeGraph.",
        "section_6": "ПРОБЕЛ ДАННЫХ: требуется больше записей дневника и измерений метрики сна.",
        "section_7": {
            f"finding_{i}": ("Наблюдение подтверждается конкретной записью и связью графа " * 4)
            for i in range(1, 6)
        },
    }
    rendered, errors = _decode_sections(json.dumps(too_long_finding, ensure_ascii=False), 5, 7)
    assert not rendered
    assert any("не более 20 слов" in error for error in errors)


def test_life_audit_preserves_completed_pass_diagnostics_on_ollama_error(tmp_path):
    class FailingOllama(FakeOllama):
        def chat(self, model, messages, **kwargs):
            self.calls.append({"model": model, "messages": messages, **kwargs})
            if len(self.calls) == 2:
                raise OllamaError("Нет связи с Ollama (http://127.0.0.1:11434): timed out")
            return {"content": AUDIT_JSON_PART_1, "ms": 12, "loadMs": 0, "promptMs": 2,
                    "promptTokens": 900, "evalTokens": 500, "tokensPerSec": 35.0,
                    "doneReason": "stop", "thinking": ""}

    cfg = Config(tmp_path / "data")
    fake = FailingOllama([])
    ai = Assistant(cfg, client_factory=lambda settings: fake, today=lambda: TODAY)
    app = create_app(cfg, static_dir=tmp_path / "no-frontend", assistant=ai)
    with TestClient(app) as client:
        result = client.post("/api/ai/chat", json={"mode": "audit", "days": 7, "analytics": {}}).json()

    assert len(fake.calls) == 2
    assert result["auditComplete"] is False
    assert result["auditParts"] == 1
    assert [item["pass"] for item in result["auditDiagnostics"]] == ["1-2", "3-4"]
    assert result["auditDiagnostics"][0]["complete"] is True
    assert result["auditDiagnostics"][1]["failureType"] == "ollama_error"
    assert "1. Полнота модели" in result["reply"]
    assert "timed out" in result["reply"]
    assert result["commands"] == []
