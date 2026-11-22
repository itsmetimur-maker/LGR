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

    def test_heater_like_tasks_prioritize_external_data_over_first_criterion(self):
        source = {
            "question": "Где расположить оборудование?",
            "taskKind": "decision", "taskScope": "actual",
            "nodes": [
                {"id": "a", "type": "Альтернатива",
                 "title": "У глухой стены", "body": ""},
                {"id": "b", "type": "Альтернатива",
                 "title": "У стены с дверью", "body": ""},
                {"id": "k", "type": "Критерий",
                 "title": "Предполагаемое минимальное расстояние",
                 "body": "Источник не подтверждён."},
            ], "edges": [], "dialogue": [],
        }
        before = copy.deepcopy(source)
        draft = {
            "method": "decision", "summary": "Предварительный выбор",
            "constraints": [],
            "workItems": [
                {"text": "Место будущего отверстия",
                 "kind": "design_variable", "status": "user_classified"},
                {"text": "Распределение тепла",
                 "kind": "analysis_needed", "status": "user_classified"},
                {"text": "Требования безопасного отвода",
                 "kind": "design_variable", "status": "user_classified"},
                {"text": "Доступ для обслуживания",
                 "kind": "design_variable", "status": "user_classified"},
                {"text": "Технические требования для конкретного оборудования",
                 "kind": "input_needed", "status": "user_classified"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            out = run_reasoning_session(object(), source)
        agenda = out["agenda"]
        self.assertEqual(out["status"], "needs_verification")
        self.assertEqual(len(agenda["external"]), 1)
        self.assertEqual(len(agenda["design"]), 3)
        self.assertEqual(len(agenda["analysis"]), 1)
        self.assertEqual(len(agenda["criterionChecks"]), 1)
        self.assertEqual(agenda["next"]["type"], "external")
        self.assertIn("Технические требования", out["nextAction"])
        self.assertNotIn("Предполагаемое минимальное расстояние", out["nextAction"])
        self.assertFalse(out["chain"]["resolution"]["canConclude"])
        self.assertFalse(agenda["next"]["verified"])
        self.assertEqual(source, before)

    def test_reported_state_from_ai_does_not_triple_comparison_matrix(self):
        source = copy.deepcopy(DECISION)
        before = copy.deepcopy(source)
        draft = {
            "method": "decision", "summary": "Выбор доставки",
            "constraints": [
                {"text": "На складе пока нет упаковки",
                 "kind": "claimed_requirement", "sourceIds": ["c"]},
                {"text": "Упаковка должна отвечать заявленному размеру",
                 "kind": "claimed_requirement", "sourceIds": []},
                {"text": "Упаковку изготовят до отправки",
                 "kind": "claimed_requirement", "sourceIds": ["c"]},
            ],
            "workItems": [],
        }
        # The same-origin criterion reference is only an interpretation of the
        # stable card, not another independent criterion. The unsourced item
        # must stay separate from the option-by-criterion matrix.
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(None, source)
        chain = result["chain"]
        self.assertEqual(len(chain["conditions"]), 1)
        self.assertEqual(len(chain["evaluations"]), 2)
        self.assertEqual(chain["unresolvedEvaluationCount"], 2)
        self.assertEqual(len(chain["proposedConditions"]), 1)
        self.assertEqual(chain["proposedConditions"][0]["text"],
                         "Упаковка должна отвечать заявленному размеру")
        self.assertFalse(result["canConcludeInWorld"])
        self.assertEqual(source, before)

    def test_multiple_user_verifications_are_ordered_by_separate_work_phase(self):
        # User-chosen work types are respected, but the model may separately
        # propose that one check is comparative and another foundational.
        source = copy.deepcopy(DECISION)
        draft = {
            "method": "decision", "summary": "Порядок работы",
            "constraints": [],
            "workItems": [
                {"text": "Сравнить качество вариантов", "kind": "verification_needed",
                 "phase": "evaluation", "status": "user_classified"},
                {"text": "Получить действующие условия договора",
                 "kind": "input_needed", "phase": "foundation",
                 "status": "user_classified"},
                {"text": "Проверить сроки поставки", "kind": "verification_needed",
                 "phase": "evaluation", "status": "ai_proposal"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            out = run_reasoning_session(object(), source)
        a = out["agenda"]
        self.assertEqual(len(a["external"]), 3)
        self.assertEqual(len(a["foundation"]), 1)
        self.assertEqual(len(a["evaluationPhase"]), 2)
        self.assertEqual(a["next"]["text"], "Получить действующие условия договора")
        self.assertIn("Сначала получить", out["nextAction"])
        self.assertNotIn("Сравнить качество", out["nextAction"])
        self.assertEqual(a["orderStatus"], "ai_proposed")
        self.assertFalse(out["canConcludeInWorld"])

    def test_heater_like_three_external_checks_use_preconditions_not_source_order(self):
        draft = {
            "method": "decision", "summary": "Размещение устройства",
            "constraints": [],
            "workItems": [
                {"text": "Распределение воздуха в помещении",
                 "kind": "verification_needed", "phase": "evaluation",
                 "status": "user_classified"},
                {"text": "Монтажные зазоры", "kind": "verification_needed",
                 "phase": "foundation", "status": "user_classified"},
                {"text": "Требования изготовителя", "kind": "input_needed",
                 "phase": "foundation", "status": "user_classified"},
                {"text": "Место отверстия", "kind": "design_variable",
                 "phase": "design", "status": "user_classified"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            out = run_reasoning_session(None, DECISION)
        self.assertEqual(out["agenda"]["next"]["type"], "external")
        self.assertNotIn("Монтажные зазоры", out["nextAction"])
        self.assertIn("Требования изготовителя", out["nextAction"])
        self.assertNotIn("Распределение воздуха", out["nextAction"])
        self.assertEqual(len(out["agenda"]["foundation"]), 1)
        self.assertEqual(len(out["agenda"]["phaseConflicts"]), 1)
        self.assertEqual(out["agenda"]["phaseConflicts"][0]["text"], "Монтажные зазоры")
        self.assertEqual(len(out["agenda"]["designPhase"]), 1)
        self.assertEqual(len(out["agenda"]["evaluationPhase"]), 1)

    def test_user_report_phase_conflicts_are_not_forced_into_foundations(self):
        # Reproduces the report: two alternatives, one criterion, five
        # work items with corrected kinds but dubious stage ordering.
        source = copy.deepcopy(DECISION)
        draft = {
            "method": "decision", "summary": "Проблема размещения",
            "constraints": [], "workItems": [
                {"text": "Место расположения будущего отверстия",
                 "kind": "design_variable", "phase": "foundation",
                 "status": "user_classified"},
                {"text": "Распределение воздуха",
                 "kind": "verification_needed", "phase": "foundation",
                 "status": "user_classified"},
                {"text": "Технические требования оборудования",
                 "kind": "input_needed", "phase": "foundation",
                 "status": "user_classified"},
                {"text": "Трасса отвода",
                 "kind": "design_variable", "phase": "design",
                 "status": "user_classified"},
                {"text": "Доступ к обслуживанию",
                 "kind": "design_variable", "phase": "design",
                 "status": "user_classified"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(object(), source)
        a = result["agenda"]
        self.assertEqual(a["next"]["type"], "external")
        self.assertIn("Технические требования", result["nextAction"])
        self.assertNotIn("Место расположения", result["nextAction"])
        self.assertNotIn("Распределение воздуха", result["nextAction"])
        self.assertEqual(len(a["phaseConflicts"]), 2)
        self.assertEqual(len(a["foundation"]), 1)
        self.assertEqual(len(a["undeterminedPhase"]), 2)
        self.assertEqual(len(a["designPhase"]), 2)
        self.assertEqual(a["undeterminedPhase"][0]["kind"], "design_variable")
        self.assertEqual(a["undeterminedPhase"][0]["proposedPhase"], "foundation")
        self.assertEqual(a["undeterminedPhase"][0]["phaseStatus"],
                         "needs_dependency_review")
        self.assertEqual(a["undeterminedPhase"][0]["classification"],
                         "user_classified")
        self.assertFalse(result["canConcludeInWorld"])
        self.assertFalse(result["worldVerified"])

    def test_no_valid_foundation_and_conflicting_stages_block_priority_claim(self):
        draft = {
            "method": "decision", "summary": "Не установлены зависимости",
            "constraints": [], "workItems": [
                {"text": "Выбрать проектный параметр",
                 "kind": "design_variable", "phase": "foundation"},
                {"text": "Проверить вариант",
                 "kind": "verification_needed", "phase": "foundation"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(object(), DECISION)
        a = result["agenda"]
        self.assertEqual(a["foundation"], [])
        self.assertEqual(a["next"]["type"], "priority_unclear")
        self.assertEqual(a["orderStatus"], "needs_dependency_review")
        self.assertIn("подтвердить зависимости", result["nextAction"])

    def test_multiple_unknown_priority_checks_not_selected_by_list_order(self):
        draft = {
            "method": "decision", "summary": "Нет сведений о порядке",
            "constraints": [],
            "workItems": [
                {"text": "Оценить один вариант", "kind": "verification_needed"},
                {"text": "Установить правила сравнения",
                 "kind": "verification_needed"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            out = run_reasoning_session(None, DECISION)
        self.assertEqual(out["agenda"]["next"]["type"], "priority_unclear")
        self.assertIn("Нельзя обоснованно выбрать", out["nextAction"])
        self.assertNotIn("Оценить один вариант", out["nextAction"])
        self.assertFalse(out["worldVerified"])

    def test_verification_task_remains_check_not_designer_input(self):
        draft = {
            "method": "decision", "summary": "Проверить условия",
            "constraints": [], "workItems": [
                {"text": "Проверить документы изготовителя",
                 "kind": "verification_needed", "status": "ai_proposal"},
                {"text": "Разместить трассу", "kind": "design_variable",
                 "status": "ai_proposal"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            out = run_reasoning_session(None, DECISION)
        self.assertEqual(out["agenda"]["next"]["type"], "external")
        self.assertIn("проверить применимость", out["nextAction"])
        self.assertEqual(out["agenda"]["design"][0]["text"], "Разместить трассу")
        self.assertEqual(out["agenda"]["design"][0]["verified"], False)

    def test_unclassified_work_is_not_automatically_requested_as_input(self):
        source = dict(DECISION, nodes=DECISION["nodes"][:2])
        draft = {
            "method": "decision", "summary": "Неизвестные требования",
            "constraints": [], "workItems": [
                {"text": "Что делать со схемой",
                 "kind": "unclear", "status": "needs_review"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            out = run_reasoning_session(None, source)
        self.assertEqual(out["agenda"]["external"], [])
        self.assertEqual(out["agenda"]["unclassified"][0]["kind"], "unclear")
        self.assertEqual(out["agenda"]["next"]["type"], "classification")
        self.assertEqual(out["status"], "needs_conditions")
        self.assertFalse(out["worldVerified"])

    def test_offline_mode_falls_back_to_existing_criterion_work(self):
        out = run_reasoning_session(None, DECISION, allow_ai=False)
        self.assertEqual(out["agenda"]["external"], [])
        self.assertEqual(out["agenda"]["next"]["type"], "criterion")
        self.assertIn("Срок", out["nextAction"])
        self.assertFalse(out["agenda"]["criterionChecks"][0]["verified"])

    def test_orchestrator_builds_work_dependency_layers_without_map_links(self):
        source = copy.deepcopy(DECISION)
        source["edges"] = []
        before = copy.deepcopy(source)
        draft = {
            "method": "decision", "summary": "Сравнение доставки",
            "constraints": [],
            "workItems": [
                {"text": "Уточнить исходные требования", "kind": "input_needed",
                 "phase": "foundation"},
                {"text": "Определить маршруты", "kind": "design_variable",
                 "phase": "design"},
                {"text": "Сравнить стоимость", "kind": "analysis_needed",
                 "phase": "evaluation"},
            ],
            "workDependencies": [
                {"before": "Уточнить исходные требования",
                 "after": "Определить маршруты",
                 "reason": "Маршруты выбираются по условиям заказа."},
                {"before": "Определить маршруты",
                 "after": "Сравнить стоимость",
                 "reason": "Нужны варианты маршрутов для оценки."},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(None, source)
        deps = result["agenda"]["dependencies"]
        self.assertEqual(deps["status"], "ai_proposed")
        self.assertEqual(deps["layers"], [
            ["Уточнить исходные требования"],
            ["Определить маршруты"],
            ["Сравнить стоимость"],
        ])
        self.assertFalse(deps["cycle"])
        self.assertFalse(deps["verified"])
        self.assertTrue(all(not item["verified"] for item in deps["edges"]))
        self.assertEqual(source, before)
        self.assertFalse(result["mapChanged"])
        self.assertFalse(result["canConcludeInWorld"])

    def test_unique_dependency_root_can_suggest_first_foundation_tentatively(self):
        draft = {
            "method": "decision", "summary": "Выбор транспорта",
            "constraints": [],
            "workItems": [
                {"text": "Получить договор", "kind": "input_needed",
                 "phase": "foundation"},
                {"text": "Уточнить условия перевозки", "kind": "input_needed",
                 "phase": "foundation"},
            ],
            "workDependencies": [
                {"before": "Получить договор",
                 "after": "Уточнить условия перевозки",
                 "reason": "Договор определяет подлежащие уточнению условия."},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(None, DECISION)
        agenda = result["agenda"]
        self.assertEqual(agenda["next"]["type"], "dependency_proposal")
        self.assertEqual(agenda["next"]["text"], "Получить договор")
        self.assertIn("По предложенной ИИ зависимости", result["nextAction"])
        self.assertFalse(result["canConcludeInWorld"])

    def test_disconnected_foundations_do_not_get_arbitrary_priority(self):
        draft = {
            "method": "decision", "summary": "Проверить два источника",
            "constraints": [],
            "workItems": [
                {"text": "Договор", "kind": "input_needed", "phase": "foundation"},
                {"text": "Ограничения транспорта", "kind": "input_needed",
                 "phase": "foundation"},
                {"text": "Построить маршрут", "kind": "design_variable",
                 "phase": "design"},
            ],
            "workDependencies": [
                {"before": "Договор", "after": "Построить маршрут",
                 "reason": "Маршрут нужно согласовать с договором."},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(None, DECISION)
        self.assertEqual(result["agenda"]["next"]["type"], "prerequisites")
        self.assertIn("Договор", result["nextAction"])
        self.assertIn("Ограничения транспорта", result["nextAction"])

    def test_cyclic_work_dependency_does_not_produce_topological_plan(self):
        draft = {
            "method": "decision", "summary": "Цикл",
            "constraints": [],
            "workItems": [
                {"text": "Проверить X", "kind": "verification_needed"},
                {"text": "Проверить Y", "kind": "verification_needed"},
            ],
            "workDependencies": [
                {"before": "Проверить X", "after": "Проверить Y",
                 "reason": "Подготовка Y"},
                {"before": "Проверить Y", "after": "Проверить X",
                 "reason": "Подготовка X"},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(None, DECISION)
        deps = result["agenda"]["dependencies"]
        self.assertTrue(deps["cycle"])
        self.assertEqual(deps["layers"], [])
        self.assertEqual(deps["roots"], [])
        self.assertEqual(deps["status"], "cycle_needs_review")
        self.assertIn("цикл", " ".join(deps["warnings"]))
        self.assertFalse(result["canConcludeInWorld"])

    def test_dangling_or_self_work_links_do_not_form_edges(self):
        draft = {
            "method": "decision", "summary": "Связи",
            "constraints": [],
            "workItems": [
                {"text": "Действие A", "kind": "input_needed"},
                {"text": "Действие B", "kind": "analysis_needed"},
            ],
            "workDependencies": [
                {"before": "Действие A", "after": "Несуществующий шаг",
                 "reason": "Неизвестная работа."},
                {"before": "Действие B", "after": "Действие B",
                 "reason": "Самозависимость."},
                {"before": "Действие A", "after": "Действие B",
                 "reason": "Предлагаемая связь."},
            ],
        }
        with patch("lifegraph.ai.reasoning_orchestrator.propose_formalization",
                   return_value=draft):
            result = run_reasoning_session(None, DECISION)
        deps = result["agenda"]["dependencies"]
        self.assertEqual(len(deps["edges"]), 1)
        self.assertEqual(len(deps["warnings"]), 2)
        self.assertEqual(deps["roots"], ["Действие A"])
        self.assertEqual(len(deps["layers"]), 2)

    def test_offline_work_dependency_graph_remains_empty(self):
        result = run_reasoning_session(None, DECISION, allow_ai=False)
        deps = result["agenda"]["dependencies"]
        self.assertEqual(deps["status"], "not_proposed")
        self.assertEqual(deps["edges"], [])
        self.assertEqual(deps["layers"], [])
        self.assertFalse(deps["verified"])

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
