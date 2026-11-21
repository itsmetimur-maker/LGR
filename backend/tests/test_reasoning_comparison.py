"""Contract tests for LGR's tentative comparative decision matrix."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.reasoning_comparison import compare_alternatives
from lifegraph.ai.ollama import OllamaError


DATA = {
    "question": "Как выбрать расположение оборудования?",
    "mode": "Целевое",
    "nodes": [
        {"id": "a", "type": "Альтернатива", "title": "Место А", "body": "У стены"},
        {"id": "b", "type": "Альтернатива", "title": "Место Б", "body": "У двери"},
        {"id": "f", "type": "Факт", "title": "Помещение", "body": "Есть дверь"},
    ],
    "edges": [],
    "dialogue": [{"question": "Что известно?", "answer": "Есть дверь"}],
}


def result():
    return {
        "explanation": "Оценка предварительная, документы ещё не проверены.",
        "nextStep": "Проверить инструкции и размеры.",
        "criteria": [
            {"id": "c1", "name": "Безопасность", "kind": "hard",
             "reason": "Нужно проверить обязательные требования",
             "sourceIds": ["f"]},
            {"id": "c2", "name": "Удобство", "kind": "soft",
             "reason": "Нужен доступ к оборудованию",
             "sourceIds": []},
        ],
        "rows": [
            {"optionId": name, "assessments": [
                {"criterionId": "c1", "status": "satisfied",
                 "basis": "Предполагается выполнение", "check": "Проверить инструкцию",
                 "sourceIds": ["f"]},
                {"criterionId": "c2", "status": "unknown",
                 "basis": "Нет замеров", "check": "Проверить место",
                 "sourceIds": []},
            ]} for name in ("a", "b")
        ]
    }


def fake_ai(*answers):
    calls = []
    iterator = iter(answers)
    def chat(*args, **kwargs):
        calls.append((args, kwargs))
        return {"content": json.dumps(next(iterator), ensure_ascii=False)}
    return SimpleNamespace(
        settings=lambda: {"model": "mock", "numCtx": 8192, "keepAlive": "5m"},
        _require=lambda: None, client=lambda: SimpleNamespace(chat=chat)
    ), calls


class ComparisonTest(unittest.TestCase):
    def test_valid_matrix_is_explicitly_unverified(self):
        ai, calls = fake_ai(result())
        response = compare_alternatives(ai, DATA)
        self.assertEqual(response["decision"], "not_established")
        self.assertFalse(response["verified"])
        self.assertIn("не означает", response["warning"])
        self.assertEqual(len(response["rows"]), 2)
        self.assertEqual(len(response["criteria"]), 2)
        model_payload = json.loads(calls[0][0][1][1]["content"])
        self.assertEqual(len(model_payload["options"]), 2)
        self.assertEqual(model_payload["dialogue"][0]["answer"], "Есть дверь")

    def test_russian_text_is_not_counted_as_utf8_bytes_in_token_budget(self):
        # Previous guard compared UTF-8 byte count to token capacity, which
        # wrongly rejected maps containing ordinary Cyrillic text.
        data = dict(DATA, nodes=[dict(n) for n in DATA["nodes"]])
        data["nodes"][2]["body"] = "Описание помещения и его ограничений. " * 75
        ai, calls = fake_ai(result())
        matrix = compare_alternatives(ai, data)
        self.assertFalse(matrix["verified"])
        request = json.loads(calls[0][0][1][1]["content"])
        self.assertEqual(request["options"], ["a", "b"])
        self.assertEqual(len(request["nodes"]), 3)
        self.assertEqual(request["nodes"][2]["body"], data["nodes"][2]["body"])

    def test_budget_error_explains_limit_without_silent_truncation(self):
        data = dict(DATA, nodes=[dict(n) for n in DATA["nodes"]])
        data["nodes"][2]["body"] = "Длинный текст с ограничениями. " * 2000
        ai, _ = fake_ai(result())
        with self.assertRaisesRegex(ValueError, "numCtx"):
            compare_alternatives(ai, data)

    def test_missing_row_retries_and_then_fails(self):
        broken = result()
        broken["rows"] = broken["rows"][:1]
        ai, calls = fake_ai(broken, broken)
        with self.assertRaisesRegex(OllamaError, "дважды"):
            compare_alternatives(ai, DATA)
        self.assertEqual(len(calls), 2)

    def test_duplicate_criterion_evaluation_is_rejected(self):
        broken = result()
        broken["rows"][0]["assessments"][1]["criterionId"] = "c1"
        ai, _ = fake_ai(broken, broken)
        with self.assertRaises(OllamaError):
            compare_alternatives(ai, DATA)

    def test_hard_and_soft_are_both_required(self):
        broken = result()
        broken["criteria"][1]["kind"] = "hard"
        ai, _ = fake_ai(broken, broken)
        with self.assertRaises(OllamaError):
            compare_alternatives(ai, DATA)

    def test_no_claim_to_hard_rule_verified_even_if_model_says_satisfied(self):
        ai, _ = fake_ai(result())
        matrix = compare_alternatives(ai, DATA)
        self.assertEqual(matrix["rows"][0]["assessments"][0]["modelStatus"], "satisfied")
        self.assertEqual(matrix["rows"][0]["assessments"][0]["status"], "unknown")
        self.assertFalse(matrix["verified"])
        self.assertEqual(matrix["decision"], "not_established")

    def test_references_are_traceability_not_verification(self):
        ai, _ = fake_ai(result())
        matrix = compare_alternatives(ai, DATA)
        self.assertIn("f", matrix["evidence"])
        self.assertEqual(matrix["evidence"]["f"]["type"], "Факт")
        self.assertFalse(matrix["evidence"]["f"]["verified"])
        self.assertEqual(matrix["criteria"][0]["verification"], "unverified")
        self.assertEqual(matrix["rows"][0]["assessments"][0]["modelStatus"], "satisfied")
        self.assertEqual(matrix["rows"][0]["assessments"][0]["status"], "unknown")

    def test_unsupported_positive_soft_assessment_becomes_unknown(self):
        answer = result()
        answer["rows"][0]["assessments"][1]["status"] = "satisfied"
        ai, _ = fake_ai(answer)
        matrix = compare_alternatives(ai, DATA)
        cell = matrix["rows"][0]["assessments"][1]
        self.assertEqual(cell["modelStatus"], "satisfied")
        self.assertEqual(cell["status"], "unknown")
        self.assertEqual(cell["evidenceStatus"], "unsubstantiated")

    def test_hallucinated_source_id_is_rejected(self):
        answer = result()
        answer["rows"][0]["assessments"][0]["sourceIds"] = ["fake"]
        ai, _ = fake_ai(answer, answer)
        with self.assertRaisesRegex(OllamaError, "дважды"):
            compare_alternatives(ai, DATA)

    def test_dialogue_source_is_not_verified(self):
        data = dict(DATA, dialogue=[dict(DATA["dialogue"][0], id="d1")])
        answer = result()
        answer["rows"][0]["assessments"][0]["sourceIds"] = ["d1"]
        ai, _ = fake_ai(answer)
        matrix = compare_alternatives(ai, data)
        self.assertEqual(matrix["evidence"]["d1"]["kind"], "dialogue")
        self.assertFalse(matrix["evidence"]["d1"]["verified"])
        self.assertEqual(matrix["rows"][0]["assessments"][0]["status"], "unknown")

    def test_derived_argument_is_not_a_primary_evidence_source(self):
        # User-approved working links must not become independent proof in a
        # subsequent AI comparison.
        data = dict(DATA, nodes=DATA["nodes"] + [{
            "id": "arg1", "type": "Аргумент", "title": "Рабочее утверждение",
            "body": "Статус: рабочая связь, не проверено."
        }])
        ai, calls = fake_ai(result())
        matrix = compare_alternatives(ai, data)
        self.assertFalse(matrix["verified"])
        schema = calls[0][1]["schema"]
        refs = schema["properties"]["criteria"]["items"]["properties"]["sourceIds"]["items"]["enum"]
        self.assertIn("f", refs)
        self.assertNotIn("arg1", refs)

    def test_research_mode_uses_hypotheses(self):
        data = dict(DATA, mode="Исследовательское", nodes=[
            dict(n, type="Гипотеза" if n["type"] == "Альтернатива" else n["type"])
            for n in DATA["nodes"]
        ])
        ai, _ = fake_ai(result())
        self.assertEqual(len(compare_alternatives(ai, data)["options"]), 2)

    def test_requires_two_candidates_without_model_call(self):
        ai, _ = fake_ai({})
        with self.assertRaisesRegex(ValueError, "как минимум две"):
            compare_alternatives(ai, dict(DATA, nodes=DATA["nodes"][:1]))
