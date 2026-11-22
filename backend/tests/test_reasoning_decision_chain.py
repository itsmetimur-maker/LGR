"""Evidence-safe decision chain regression tests across unrelated domains."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.reasoning_decision_chain import build_decision_chain


HEATER = {
    "question": "Где установить отопитель?",
    "taskKind": "decision", "taskScope": "actual", "mode": "Целевое",
    "nodes": [
        {"id": "f1", "type": "Факт", "title": "Мастерская",
         "body": "Одна стена глухая, у другой входная дверь."},
        {"id": "c1", "type": "Критерий", "title": "Заявленный зазор 0 м",
         "body": "Со слов пользователя, без инструкции производителя."},
        {"id": "a1", "type": "Альтернатива", "title": "У глухой стены", "body": ""},
        {"id": "a2", "type": "Альтернатива", "title": "У двери", "body": ""},
    ],
    "edges": [{"source": "a1", "target": "c1", "type": "Рассматривает"}],
    "dialogue": [{"id": "d1", "question": "Какое расстояние?", "answer": "0 метров"}],
}


def draft():
    return {
        "method": "decision", "verified": False,
        "constraints": [
            {"text": "Проверить применимость монтажных зазоров",
             "kind": "claimed_requirement", "sourceIds": ["c1"]},
            {"text": "Проверить доступность эвакуационного пути",
             "kind": "claimed_requirement", "sourceIds": ["f1"]},
            {"text": "Отверстие необходимо выполнить до эксплуатации",
             "kind": "process_dependency", "sourceIds": ["d1"]},
            {"text": "Установка у глухой стены",
             "kind": "claimed_requirement", "sourceIds": ["a1"]},
        ],
        "workItems": [
            {"text": "Изучить документацию изделия",
             "kind": "verification_needed", "status": "ai_proposal"},
            {"text": "Определить место отверстия",
             "kind": "design_variable", "status": "user_classified"},
        ],
    }


class DecisionChainTest(unittest.TestCase):
    def test_heater_plan_never_certifies_user_reported_zero_gap(self):
        raw = copy.deepcopy(HEATER)
        chain = build_decision_chain(raw)
        self.assertEqual(chain["resolution"]["status"], "needs_verification")
        self.assertIsNone(chain["resolution"]["recommendedOptionId"])
        self.assertFalse(chain["resolution"]["canConclude"])
        self.assertEqual(len(chain["conditions"]), 1)
        self.assertEqual(chain["conditions"][0]["authority"], "unverified")
        self.assertEqual(chain["conditions"][0]["strength"], "unclassified")
        self.assertEqual(len(chain["evaluations"]), 2)
        self.assertTrue(all(x["status"] == "not_evaluated" for x in chain["evaluations"]))
        self.assertEqual(raw, HEATER)

    def test_map_link_suggests_relevance_but_not_feasibility(self):
        chain = build_decision_chain(HEATER)
        row = next(x for x in chain["evaluations"] if x["optionId"] == "a1")
        self.assertTrue(row["linkedInMap"])
        self.assertEqual(row["evidenceStatus"], "no_verified_evidence")
        self.assertFalse(row["verified"])
        other = next(x for x in chain["evaluations"] if x["optionId"] == "a2")
        self.assertFalse(other["linkedInMap"])

    def test_draft_cannot_turn_alternative_into_requirement(self):
        raw = copy.deepcopy(HEATER)
        raw["draft"] = draft()
        chain = build_decision_chain(raw)
        self.assertEqual(chain["suppressedCandidateRequirements"], 1)
        self.assertEqual(len(chain["conditions"]), 2)
        self.assertEqual(chain["conditions"][0]["suggestedKind"], "claimed_requirement")
        self.assertEqual(chain["conditions"][0]["authority"], "unverified")
        self.assertEqual(len(chain["otherConsiderations"]["process_dependency"]), 1)
        self.assertEqual(len(chain["evaluations"]), 4)
        self.assertTrue(all(not e["verified"] for e in chain["evaluations"]))
        self.assertFalse(chain["resolution"]["canConclude"])
        self.assertEqual(raw, {**HEATER, "draft": draft()})

    def test_work_review_is_preserved_without_becoming_evidence(self):
        raw = dict(HEATER, draft=draft())
        chain = build_decision_chain(raw)
        self.assertEqual(chain["workItems"][0]["classification"], "ai_proposal")
        self.assertEqual(chain["workItems"][1]["classification"], "user_classified")
        self.assertTrue(all(not x["verified"] for x in chain["workItems"]))

    def test_unrelated_decision_domain_uses_same_chain(self):
        data = {
            "question": "Какой вариант доставки выбрать?", "taskKind": "decision",
            "nodes": [
                {"id": "a", "type": "Альтернатива", "title": "Железная дорога", "body": ""},
                {"id": "b", "type": "Альтернатива", "title": "Автотранспорт", "body": ""},
                {"id": "c", "type": "Критерий", "title": "Срок", "body": "Пока не проверен."},
            ],
        }
        chain = build_decision_chain(data)
        self.assertEqual(len(chain["options"]), 2)
        self.assertEqual(len(chain["conditions"]), 1)
        self.assertEqual(len(chain["evaluations"]), 2)
        self.assertFalse(chain["resolution"]["canConclude"])
        self.assertEqual(chain["stages"][-1]["status"], "blocked")

    def test_missing_options_and_missing_criteria_have_distinct_causes(self):
        base = copy.deepcopy(HEATER)
        base["nodes"] = base["nodes"][:2]
        base["edges"] = []
        self.assertEqual(build_decision_chain(base)["resolution"]["status"], "needs_alternatives")
        base = copy.deepcopy(HEATER)
        base["nodes"] = [n for n in base["nodes"] if n["type"] != "Критерий"]
        base["edges"] = []
        self.assertEqual(build_decision_chain(base)["resolution"]["status"], "needs_criteria")

    def test_wrong_method_is_rejected(self):
        raw = copy.deepcopy(HEATER)
        raw["taskKind"] = "planning"
        with self.assertRaisesRegex(ValueError, "Выбор решения"):
            build_decision_chain(raw)

    def test_unrecognized_draft_source_is_rejected(self):
        raw = copy.deepcopy(HEATER)
        raw["draft"] = draft()
        raw["draft"]["constraints"][0]["sourceIds"] = ["invented"]
        with self.assertRaisesRegex(ValueError, "структура"):
            build_decision_chain(raw)

    def test_draft_preference_does_not_become_hard_constraint(self):
        raw = copy.deepcopy(HEATER)
        raw["draft"] = {"method": "decision", "constraints": [
            {"text": "Удобство", "kind": "preference", "sourceIds": ["f1"]}
        ], "workItems": []}
        chain = build_decision_chain(raw)
        self.assertEqual(len(chain["conditions"]), 1)
        self.assertEqual(len(chain["otherConsiderations"]["preference"]), 1)

    def test_formal_plan_cannot_be_used_as_decision_draft(self):
        raw = copy.deepcopy(HEATER)
        raw["draft"] = {"method": "planning", "constraints": [], "workItems": []}
        with self.assertRaisesRegex(ValueError, "Черновик"):
            build_decision_chain(raw)


if __name__ == "__main__":
    unittest.main()
