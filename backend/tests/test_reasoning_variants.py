"""Unit tests for structured candidate generation; no real Ollama required."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.reasoning_variants import propose_variants
from lifegraph.ai.ollama import OllamaError


DATA = {
    "question": "Как улучшить организацию рабочего места?",
    "mode": "Целевое",
    "nodes": [
        {"id": "n1", "type": "Факт", "title": "Рабочая зона",
         "body": "Есть свободная стена."}
    ],
    "edges": [],
    "dialogue": [
        {"question": "Есть ли план?", "answer": "Да.", "outcome": "dialogue"}
    ],
}


def candidate(title):
    return {
        "title": title, "description": "Разместить оборудование иначе",
        "basis": "Есть свободная стена",
        "assumptions": "Место может быть доступным",
        "checks": "Проверить фактический доступ и ограничения",
    }


def ai_responses(*answers):
    responses = iter(answers)
    calls = []
    def chat(model, messages, **kwargs):
        calls.append((messages, kwargs))
        return {"content": json.dumps(next(responses), ensure_ascii=False)}
    ai = SimpleNamespace(
        settings=lambda: {"model": "mock", "numCtx": 8192,
                          "keepAlive": "5m"},
        _require=lambda: None,
        client=lambda: SimpleNamespace(chat=chat),
    )
    return ai, calls


class ProposeVariantsTest(unittest.TestCase):
    def test_candidates_are_structured_and_include_existing_answers(self):
        raw = {"explanation": "Предварительные варианты для проверки",
               "candidates": [candidate("Вариант А"), candidate("Вариант Б")]}
        ai, calls = ai_responses(raw)
        result = propose_variants(ai, DATA)
        self.assertEqual(result["kind"], "Альтернатива")
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(result["candidates"][0]["checks"], raw["candidates"][0]["checks"])
        self.assertFalse(result["workflow"]["verified"])
        user_data = json.loads(calls[0][0][1]["content"])
        self.assertEqual(user_data["dialogue"][0]["answer"], "Да.")
        self.assertEqual(calls[0][1]["schema"]["properties"]["candidates"]["minItems"], 2)

    def test_research_mode_proposes_hypotheses(self):
        raw = {"explanation": "Возможные объяснения",
               "candidates": [candidate("Гипотеза А"), candidate("Гипотеза Б")]}
        ai, _ = ai_responses(raw)
        result = propose_variants(ai, dict(DATA, mode="Исследовательское"))
        self.assertEqual(result["kind"], "Гипотеза")

    def test_duplicate_titles_retry_and_recovery(self):
        bad = {"explanation": "Дублируются",
               "candidates": [candidate("А"), candidate("А")]}
        good = {"explanation": "Разные",
                "candidates": [candidate("А"), candidate("Б")]}
        ai, calls = ai_responses(bad, good)
        result = propose_variants(ai, DATA)
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(len(calls), 2)
        self.assertIn("Ошибка формата", calls[1][0][-1]["content"])

    def test_existing_card_name_cannot_be_proposed_as_new(self):
        data = dict(DATA, nodes=DATA["nodes"] + [{
            "id": "n2", "type": "Альтернатива", "title": "У стены",
            "body": "Условный вариант"
        }])
        duplicated = {"explanation": "Повтор",
                      "candidates": [candidate("У стены"), candidate("Другая зона")]}
        ai, _ = ai_responses(duplicated, duplicated)
        with self.assertRaisesRegex(OllamaError, "двух попыток"):
            propose_variants(ai, data)

    def test_empty_fields_rejected_without_graph_mutation(self):
        bad = {"explanation": "Проверить",
               "candidates": [candidate("А"), dict(candidate("Б"), checks="")]}
        ai, _ = ai_responses(bad, bad)
        snapshot = json.dumps(DATA, ensure_ascii=False)
        with self.assertRaises(OllamaError):
            propose_variants(ai, DATA)
        self.assertEqual(json.dumps(DATA, ensure_ascii=False), snapshot)

    def test_invalid_map_is_rejected_before_model(self):
        ai, _ = ai_responses({})
        with self.assertRaises(ValueError):
            propose_variants(ai, dict(DATA, question=""))
        with self.assertRaises(ValueError):
            propose_variants(ai, dict(DATA, dialogue=["invalid"]))
