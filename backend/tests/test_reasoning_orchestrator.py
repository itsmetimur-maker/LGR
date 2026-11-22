"""Regression tests for one-action, read-only decision support."""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.ollama import OllamaError
from lifegraph.ai.reasoning_orchestrator import run_reasoning_session


DECISION = {
    "question": "Какой способ доставки выбрать?",
    "taskKind": "decision", "taskScope": "actual",
    "nodes": [
        {"id": "a", "type": "Альтернатива", "title": "Поезд", "body": ""},
        {"id": "b", "type": "Альтернатива", "title": "Автомобиль", "body": ""},
        {"id": "c", "type": "Критерий", "title": "Срок", "body": "Срок не проверен."},
    ],
    "edges": [], "dialogue": [],
}
PLANNING = {
    "question": "Найти последовательность действий?",
    "taskKind": "planning", "taskScope": "task_model",
    "nodes": [], "edges": [], "dialogue": [],
    "formalPlan": {
        "kind": "binary_actions", "variables": ["x"],
        "initial": {"x": 0}, "goal": {"x": 1},
        "actions": [{"id": "a1", "title": "Включить", "requires": {"x": 0},
                     "effects": {"x": 1}}],
        "forbidden": [],
    },
}


class OrchestrationTest(unittest.TestCase):
    def test_decision_fallback_offline_without_ai(self):
        source = copy.deepcopy(DECISION)
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization") as model:
            result = run_reasoning_session(None, source, allow_ai=False)
        model.assert_not_called()
        self.assertEqual(result["status"], "needs_verification")
        self.assertEqual(len(result["chain"]["options"]), 2)
        self.assertEqual(len(result["chain"]["evaluations"]), 2)
        self.assertFalse(result["canConcludeInWorld"])
        self.assertFalse(result["worldVerified"])
        self.assertFalse(result["mapChanged"])
        self.assertEqual(source, DECISION)

    def test_local_model_called_once_then_decision_chain_uses_draft(self):
        draft = {"method": "decision", "verified": False, "summary": "Черновик",
                 "constraints": [], "workItems": []}
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft) as fn:
            result = run_reasoning_session(object(), DECISION)
        fn.assert_called_once()
        self.assertEqual(result["draft"], draft)
        self.assertEqual(result["status"], "needs_verification")
        self.assertFalse(result["chain"]["resolution"]["canConclude"])

    def test_model_unavailable_does_not_destroy_deterministic_chain(self):
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   side_effect=OllamaError("Модель отключена")):
            result = run_reasoning_session(object(), DECISION)
        self.assertIsNone(result["draft"])
        self.assertIsNotNone(result["chain"])
        self.assertIn("Модель отключена", result["modelError"])
        self.assertEqual(result["status"], "needs_verification")

    def test_invalid_case_fails_before_any_model_attempt(self):
        source = dict(DECISION, question="")
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization") as fn:
            with self.assertRaises(ValueError):
                run_reasoning_session(None, source)
        fn.assert_not_called()

    def test_user_selected_planning_runs_only_approved_plan(self):
        source = copy.deepcopy(PLANNING)
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization") as model:
            result = run_reasoning_session(None, source)
        model.assert_not_called()
        self.assertEqual(result["status"], "formal_plan_found")
        self.assertTrue(result["plan"]["verifiedWithinModel"])
        self.assertEqual(result["plan"]["stepCount"], 1)
        self.assertFalse(result["worldVerified"])
        self.assertFalse(result["canConcludeInWorld"])
        self.assertEqual(source, PLANNING)

    def test_invalid_accepted_model_returns_actionable_correction(self):
        source = copy.deepcopy(PLANNING)
        source["formalPlan"]["actions"] = []
        result = run_reasoning_session(None, source, allow_ai=False)
        self.assertEqual(result["status"], "needs_model_correction")
        self.assertIn("правила", result["nextAction"])
        self.assertIsNone(result["plan"])
        self.assertFalse(result["canConcludeInWorld"])

    def test_no_auto_acceptance_of_proposed_ai_plan(self):
        proposal = {"method": "planning", "formalPlanValid": True,
                    "formalPlanJson": '{"kind":"binary_actions"}'}
        source = dict(PLANNING, formalPlan=None)
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=proposal):
            with patch("lifegraph.ai.reasoning_orchestrator.solve_reasoning_plan") as solver:
                result = run_reasoning_session(None, source)
        solver.assert_not_called()
        self.assertEqual(result["status"], "needs_plan_approval")
        self.assertIsNone(result["plan"])
        self.assertTrue(result["requiresReview"])

    def test_auto_method_is_not_silently_approved_for_planning(self):
        source = dict(PLANNING, taskKind="auto")
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value={"method": "planning",
                                 "formalPlanValid": True}) as fn:
            with patch("lifegraph.ai.reasoning_orchestrator.solve_reasoning_plan") as solver:
                result = run_reasoning_session(None, source)
        fn.assert_called_once()
        solver.assert_not_called()
        self.assertEqual(result["status"], "needs_plan_approval")

    def test_auto_unknown_task_can_use_tentative_ai_method_without_map_mutation(self):
        source = {"question": "Что выбрать?",
                  "taskKind": "auto", "nodes": [], "edges": [], "dialogue": []}
        before = copy.deepcopy(source)
        draft = {"method": "decision", "verified": False, "summary": "Выбор",
                 "constraints": [], "workItems": []}
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(None, source)
        self.assertEqual(result["task"]["method"], "decision")
        self.assertEqual(result["task"]["methodStatus"], "ai_proposed")
        self.assertEqual(result["status"], "needs_alternatives")
        self.assertFalse(result["canConcludeInWorld"])
        self.assertEqual(source, before)

    def test_unknown_method_needs_clarification(self):
        source = {"question": "Почему произошло событие?",
                  "taskKind": "auto", "nodes": [], "edges": [], "dialogue": []}
        result = run_reasoning_session(None, source, allow_ai=False)
        self.assertEqual(result["status"], "needs_method")
        self.assertFalse(result["canConcludeInWorld"])

    def test_investigation_does_not_claim_causal_conclusion(self):
        source = {"question": "Почему сломалась машина?",
                  "taskKind": "investigation",
                  "nodes": [], "edges": [], "dialogue": []}
        result = run_reasoning_session(None, source, allow_ai=False)
        self.assertEqual(result["status"], "needs_evidence")
        self.assertIsNone(result["plan"])
        self.assertFalse(result["worldVerified"])

    def test_no_alternatives_identified_explicitly(self):
        source = dict(DECISION, nodes=DECISION["nodes"][2:])
        result = run_reasoning_session(None, source, allow_ai=False)
        self.assertEqual(result["status"], "needs_alternatives")

    def test_no_criteria_identified_explicitly(self):
        source = dict(DECISION, nodes=DECISION["nodes"][:2])
        result = run_reasoning_session(None, source, allow_ai=False)
        self.assertEqual(result["status"], "needs_conditions")

    def test_ai_invalid_output_error_is_reported_but_not_silently_used(self):
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   side_effect=ValueError("Превышен контекст")):
            result = run_reasoning_session(None, DECISION)
        self.assertEqual(result["status"], "needs_verification")
        self.assertIsNone(result["draft"])
        self.assertIn("Превышен контекст", result["messages"][0])


if __name__ == "__main__":
    unittest.main()
