"""Focused tests for draft claim-to-source relation inspection."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.reasoning_claims import inspect_claim
from lifegraph.ai.ollama import OllamaError


MAP = {
    "claim": "У длинной глухой стены отсутствуют проёмы.",
    "nodes": [
        {"id": "f1", "type": "Факт", "title": "Помещение",
         "body": "Одна большая стена — глухая, другая с входной дверью."},
        {"id": "a1", "type": "Альтернатива", "title": "У глухой стены", "body": "Вариант А"},
    ],
    "dialogue": [
        {"id": "d1", "question": "Где отверстие?",
         "answer": "Пока не определено."},
    ],
    "sourceIds": ["f1"],
}


def answer(relation="supports", quote="Одна большая стена — глухая"):
    return {"assessments": [
        {"sourceId": "f1", "quote": quote, "relation": relation,
         "explanation": "Сведения о стене относятся к утверждению."}
    ]}


def fake_ai(*outputs):
    answers = iter(outputs)
    calls = []
    def chat(model, messages, **kwargs):
        calls.append((messages, kwargs))
        return {"content": json.dumps(next(answers), ensure_ascii=False)}
    return SimpleNamespace(
        settings=lambda: {"model": "mock", "numCtx": 8192, "keepAlive": "5m"},
        _require=lambda: None, client=lambda: SimpleNamespace(chat=chat)
    ), calls


class ClaimInspectionTest(unittest.TestCase):
    def test_true_literal_quote_still_does_not_prove_semantics(self):
        ai, calls = fake_ai(answer())
        result = inspect_claim(ai, MAP)
        entry = result["assessments"][0]
        self.assertTrue(entry["quoteFound"])
        self.assertEqual(entry["relation"], "supports")
        self.assertFalse(entry["verified"])
        self.assertFalse(result["verified"])
        sent = json.loads(calls[0][0][1]["content"])
        self.assertEqual(sent["sources"][0]["text"], MAP["nodes"][0]["body"])

    def test_fabricated_quote_downgrades_unsupported_claim(self):
        ai, _ = fake_ai(answer(quote="В инструкции подтверждены обязательные зазоры"))
        entry = inspect_claim(ai, MAP)["assessments"][0]
        self.assertEqual(entry["modelRelation"], "supports")
        self.assertEqual(entry["relation"], "unclear")
        self.assertFalse(entry["quoteFound"])
        self.assertIn("Цитата не найдена", entry["auditNote"])

    def test_empty_quote_is_not_supported(self):
        ai, _ = fake_ai(answer(quote=""))
        self.assertEqual(inspect_claim(ai, MAP)["assessments"][0]["relation"], "unclear")

    def test_contradiction_requires_exact_source_fragment(self):
        ai, _ = fake_ai(answer(relation="contradicts"))
        result = inspect_claim(ai, MAP)
        self.assertEqual(result["assessments"][0]["relation"], "contradicts")
        self.assertFalse(result["verified"])

    def test_irrelevant_relation_is_not_mistaken_for_support(self):
        ai, _ = fake_ai(answer(relation="irrelevant", quote=""))
        result = inspect_claim(ai, MAP)
        self.assertEqual(result["assessments"][0]["relation"], "irrelevant")

    def test_dialogue_answer_is_distinguished_from_document(self):
        data = dict(MAP, sourceIds=["d1"])
        output = {"assessments": [
            {"sourceId": "d1", "quote": "Пока не определено.",
             "relation": "unclear", "explanation": "Нет выбранного места."}
        ]}
        ai, _ = fake_ai(output)
        entry = inspect_claim(ai, data)["assessments"][0]
        self.assertTrue(entry["quoteFound"])
        self.assertEqual(entry["sourceType"], "Ответ пользователя")
        self.assertFalse(entry["verified"])

    def test_bad_source_id_and_alternative_as_source_rejected(self):
        ai, _ = fake_ai(answer())
        with self.assertRaisesRegex(ValueError, "отсутствует"):
            inspect_claim(ai, dict(MAP, sourceIds=["missing"]))
        with self.assertRaisesRegex(ValueError, "отсутствует"):
            inspect_claim(ai, dict(MAP, sourceIds=["a1"]))

    def test_unhashable_source_id_is_a_validation_error(self):
        ai, _ = fake_ai(answer())
        with self.assertRaisesRegex(ValueError, "идентификаторы"):
            inspect_claim(ai, dict(MAP, sourceIds=[{"bad": "id"}]))

    def test_model_must_assess_every_source_exactly_once(self):
        ai, _ = fake_ai({"assessments": []}, {"assessments": []})
        with self.assertRaisesRegex(OllamaError, "дважды"):
            inspect_claim(ai, MAP)

    def test_whitespace_normalization_checks_actual_substring(self):
        data = dict(MAP, nodes=[
            dict(MAP["nodes"][0], body="Одна большая стена —\nглухая, другая с дверью."),
            MAP["nodes"][1],
        ])
        ai, _ = fake_ai(answer(quote="Одна большая стена — глухая"))
        entry = inspect_claim(ai, data)["assessments"][0]
        self.assertTrue(entry["quoteFound"])

    def test_no_graph_mutations(self):
        ai, _ = fake_ai(answer())
        original = json.dumps(MAP, ensure_ascii=False, sort_keys=True)
        inspect_claim(ai, MAP)
        self.assertEqual(json.dumps(MAP, ensure_ascii=False, sort_keys=True), original)
