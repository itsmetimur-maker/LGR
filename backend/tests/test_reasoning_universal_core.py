"""Regression tests for domain-neutral case adapter and finite-state planning."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.reasoning_core import build_reasoning_case
from lifegraph.ai.reasoning_planner import solve_binary_plan, solve_reasoning_plan
from lifegraph.ai.reasoning_state import assess_reasoning_state
from lifegraph.ai.reasoning_next_step import suggest_next_step


HEATER = {
    "question": "Где разместить дизельный отопитель?",
    "mode": "Целевое", "taskKind": "decision",
    "nodes": [
        {"id": "f1", "type": "Факт", "title": "Мастерская",
         "body": "Одна длинная стена глухая, другая с дверью."},
        {"id": "c1", "type": "Критерий", "title": "Расстояние 0 метров",
         "body": "Со слов пользователя, без инструкции производителя."},
        {"id": "a1", "type": "Альтернатива", "title": "У глухой стены", "body": ""},
        {"id": "a2", "type": "Альтернатива", "title": "У стены с дверью", "body": ""},
    ],
    "edges": [],
    "dialogue": [
        {"id": "d1", "question": "Какое расстояние?",
         "answer": "0 метров"}
    ],
}


RIVER = {
    "question": "Как перевезти волка, козу и капусту?",
    "mode": "Целевое", "taskKind": "planning",
    "nodes": [],
    "edges": [], "dialogue": [],
    "formalPlan": {
        "kind": "binary_transfer",
        "participants": ["Перевозчик", "Волк", "Коза", "Капуста"],
        "operator": "Перевозчик",
        "capacity": 1,
        "unsafePairs": [["Волк", "Коза"], ["Коза", "Капуста"]],
    },
}


class UniversalCaseTest(unittest.TestCase):
    def test_heater_facts_are_only_reported_not_verified(self):
        before = copy.deepcopy(HEATER)
        case = build_reasoning_case(HEATER)
        self.assertEqual(case["task"]["method"], "decision")
        self.assertEqual(case["task"]["methodStatus"], "user_selected")
        self.assertEqual(len(case["constraints"]), 1)
        self.assertEqual(case["constraints"][0]["strength"], "unclassified")
        self.assertEqual(case["constraints"][0]["authority"], "unverified")
        self.assertFalse(case["sources"][0]["verifiedInWorld"])
        self.assertFalse(case["sources"][-1]["verifiedInWorld"])
        self.assertEqual(case["claims"][0]["status"], "reported")
        self.assertEqual(HEATER, before)

    def test_auto_method_is_provisional_not_overconfident(self):
        raw = dict(HEATER, taskKind="auto")
        case = build_reasoning_case(raw)
        self.assertEqual(case["task"]["method"], "decision")
        self.assertEqual(case["task"]["methodStatus"], "provisional")
        raw["nodes"] = raw["nodes"][:2]
        self.assertEqual(build_reasoning_case(raw)["task"]["method"], "undetermined")

    def test_planning_ignores_alternative_count(self):
        raw = dict(RIVER, nodes=HEATER["nodes"])
        case = build_reasoning_case(raw)
        self.assertEqual(case["task"]["method"], "planning")
        self.assertTrue(case["formalPlanningReady"])
        self.assertEqual(case["formalModel"]["scope"], "task_model")
        self.assertEqual(case["formalModel"]["status"], "user_defined_premises")
        self.assertFalse(case["formalModel"]["verifiedInWorld"])
        self.assertEqual(assess_reasoning_state(raw)["phase"], "solve")

    def test_planning_next_step_does_not_call_local_model(self):
        class NotCalled:
            def settings(self):
                raise AssertionError("Ollama must not run")
        response = suggest_next_step(NotCalled(), RIVER)
        self.assertEqual(response["action"], "solve")
        raw = dict(RIVER, formalPlan=None)
        self.assertEqual(suggest_next_step(NotCalled(), raw)["action"], "formalize")

    def test_diagnosis_method_does_not_turn_into_alternative_comparison(self):
        raw = dict(HEATER, taskKind="diagnosis")
        self.assertEqual(build_reasoning_case(raw)["task"]["method"], "diagnosis")
        self.assertEqual(assess_reasoning_state(raw)["phase"], "inspect_structure")
        class NotCalled:
            def settings(self):
                raise AssertionError("Local model should not run during routing")
        self.assertEqual(suggest_next_step(NotCalled(), raw)["action"], "inspect_structure")

    def test_legacy_map_without_new_fields_is_accepted(self):
        raw = {key: copy.deepcopy(value) for key, value in HEATER.items()
               if key not in ("taskKind", "formalPlan")}
        case = build_reasoning_case(raw)
        self.assertEqual(case["task"]["method"], "decision")
        self.assertEqual(case["task"]["methodStatus"], "provisional")
        self.assertFalse(case["formalPlanningReady"])

    def test_case_includes_history_as_sources_without_promoting_answers(self):
        raw = copy.deepcopy(HEATER)
        raw["dialogue"] = [
            {"id": "d"+str(i), "question": "Вопрос "+str(i), "answer": "Ответ "+str(i)}
            for i in range(1, 7)
        ]
        case = build_reasoning_case(raw)
        self.assertEqual(case["counts"]["answers"], 6)
        self.assertEqual(len(case["sources"]), 8)
        self.assertEqual(len([s for s in case["sources"] if s["origin"] == "user_answer"]), 6)
        self.assertTrue(all(not s["verifiedInWorld"] for s in case["sources"]))

    def test_sources_are_never_inferred_as_real_world_truth(self):
        case = build_reasoning_case(HEATER)
        source = next(s for s in case["sources"] if s["id"] == "d1")
        self.assertEqual(source["origin"], "user_answer")
        self.assertFalse(source["verifiedInWorld"])
        self.assertIn("0 метров", source["excerpt"])

    def test_invalid_or_dangling_card_references_rejected(self):
        with self.assertRaisesRegex(ValueError, "отсутствующую"):
            build_reasoning_case(dict(HEATER, edges=[
                {"source": "a1", "target": "missing", "type": "Обосновывает"}
            ]))
        with self.assertRaisesRegex(ValueError, "Повторяющиеся"):
            build_reasoning_case(dict(HEATER, nodes=HEATER["nodes"] + HEATER["nodes"][:1]))


class PlanningTest(unittest.TestCase):
    def test_seven_step_shortest_route_and_states_safe(self):
        raw = copy.deepcopy(RIVER)
        result = solve_reasoning_plan(raw)
        self.assertEqual(result["scope"], "task_model")
        self.assertTrue(result["solved"])
        self.assertTrue(result["verifiedWithinModel"])
        self.assertTrue(result["optimalWithinModel"])
        self.assertEqual(result["stepCount"], 7)
        self.assertEqual(result["initial"], dict.fromkeys(raw["formalPlan"]["participants"], 0))
        self.assertEqual(result["goal"], dict.fromkeys(raw["formalPlan"]["participants"], 1))
        self.assertEqual(len(result["steps"]), 7)
        state = result["initial"]
        for step in result["steps"]:
            self.assertEqual(step["before"], state)
            nxt = step["after"]
            moved = {name for name in state if state[name] != nxt[name]}
            self.assertIn("Перевозчик", moved)
            self.assertLessEqual(len(moved), 2)
            for x in moved:
                self.assertEqual(state[x], state["Перевозчик"])
            for x, y in raw["formalPlan"]["unsafePairs"]:
                self.assertFalse(nxt[x] == nxt[y] != nxt["Перевозчик"])
            state = nxt
        self.assertEqual(state, result["goal"])
        self.assertEqual(raw, RIVER, "search must not mutate the input")

    def test_changing_capacity_recomputes_shorter_route(self):
        raw = copy.deepcopy(RIVER)
        raw["formalPlan"]["capacity"] = 2
        plan = solve_reasoning_plan(raw)
        self.assertTrue(plan["solved"])
        self.assertLess(plan["stepCount"], 7)

    def test_impossible_task_detected_exhaustively(self):
        spec = {"kind": "binary_actions", "variables": ["x"],
                "initial": {"x": 0}, "goal": {"x": 1},
                "actions": [{"id": "wait", "title": "Без изменения цели",
                             "requires": {"x": 0}, "effects": {"x": 0}}]}
        result = solve_binary_plan(spec)
        self.assertFalse(result["solved"])
        self.assertTrue(result["verifiedWithinModel"])
        self.assertEqual(result["statesExplored"], 1)
        self.assertIsNone(result["stepCount"])

    def test_model_with_unrecognized_rule_is_rejected(self):
        spec = copy.deepcopy(RIVER["formalPlan"])
        spec["unknownSafetyRule"] = "forbid all"
        with self.assertRaisesRegex(ValueError, "Неизвестное правило"):
            solve_binary_plan(spec)

    def test_nonunit_cost_is_rejected_before_shortest_claim(self):
        spec = {"kind": "binary_actions", "variables": ["x"],
                "initial": {"x": 0}, "goal": {"x": 1},
                "actions": [{"id": "jump", "title": "Переход",
                             "requires": {"x": 0}, "effects": {"x": 1}, "cost": 10}]}
        with self.assertRaisesRegex(ValueError, "стоимости 1"):
            solve_binary_plan(spec)

    def test_initially_unsafe_state_rejected(self):
        spec = copy.deepcopy(RIVER["formalPlan"])
        spec["initial"] = {"Перевозчик": 0, "Волк": 1, "Коза": 1, "Капуста": 0}
        with self.assertRaisesRegex(ValueError, "Начальное состояние"):
            solve_binary_plan(spec)

    def test_unaccepted_rules_cannot_be_solved(self):
        raw = dict(RIVER, taskKind="auto")
        with self.assertRaisesRegex(ValueError, "явно выберите"):
            solve_reasoning_plan(raw)
        raw = dict(RIVER, formalPlan=None)
        with self.assertRaisesRegex(ValueError, "Сначала задайте"):
            solve_reasoning_plan(raw)

    def test_boolean_state_solver_works_beyond_transport(self):
        spec = {"kind": "binary_actions", "variables": ["switch", "lamp"],
                "initial": {"switch": 0, "lamp": 0}, "goal": {"switch": 1, "lamp": 1},
                "actions": [
                    {"id": "toggle", "title": "Включить",
                     "requires": {"switch": 0}, "effects": {"switch": 1}},
                    {"id": "light", "title": "Зажечь",
                     "requires": {"switch": 1}, "effects": {"lamp": 1}},
                ]}
        result = solve_binary_plan(spec)
        self.assertEqual(result["stepCount"], 2)
        self.assertEqual([s["actionId"] for s in result["steps"]], ["toggle", "light"])


if __name__ == "__main__":
    unittest.main()
