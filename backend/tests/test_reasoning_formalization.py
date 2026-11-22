"""Contract tests: AI drafts are not approved rules and quotes are not proof."""
import copy
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.reasoning_formalization import propose_formalization
from lifegraph.ai.ollama import OllamaError


HEATER = {
    "question": "Где разместить отопитель в мастерской?",
    "mode": "Целевое", "taskKind": "decision",
    "nodes": [
        {"id": "n1", "type": "Факт", "title": "Параметры мастерской",
         "body": "Одна длинная стена глухая, другая с дверью."},
        {"id": "n2", "type": "Критерий", "title": "Минимальное расстояние",
         "body": "0 метров, со слов пользователя"},
        {"id": "n3", "type": "Альтернатива", "title": "У глухой стены", "body": ""},
        {"id": "n4", "type": "Альтернатива", "title": "У стены с дверью", "body": ""},
    ],
    "edges": [],
    "dialogue": [
        {"id": "d1", "question": "Какое расстояние?",
         "answer": "0 метров"},
    ],
}


RIVER = {
    "question": "Переправить волка, козу и капусту.",
    "mode": "Целевое", "taskKind": "planning",
    "nodes": [
        {"id": "n1", "type": "Факт", "title": "Условия переправы",
         "body": ("Лодка вмещает перевозчика и одного пассажира. "
                  "Без перевозчика волка нельзя оставлять с козой, "
                  "а козу с капустой.")},
    ],
    "edges": [],
    "dialogue": [],
}


def item(text, quote, refs=None, role="reported", scope="actual"):
    return {"text": text, "quote": quote, "sourceIds": refs if refs is not None else ["n1"],
            "role": role, "scope": scope}


def answer(method="decision"):
    return {
        "method": method,
        "summary": "Черновик структуры без утверждения о безопасности.",
        "claims": [item("На одной стене есть дверь",
                        "другая с дверью")],
        "constraints": [
            item("Ответ пользователя о расстоянии: 0 метров",
                 "0 метров", ["d1"])
        ],
        "missing": ["Нет инструкции производителя."],
        "formalPlanJson": "",
    }


def transfer_answer():
    ans = {
        "method": "planning",
        "summary": "Требуется перевезти участников по заданным правилам.",
        "claims": [item("Вместимость — один пассажир",
                        "перевозчика и одного пассажира",
                        role="task_rule", scope="task_model")],
        "constraints": [
            item("Волка и козу нельзя оставлять без перевозчика",
                 "волка нельзя оставлять с козой",
                 role="task_rule", scope="task_model"),
            item("Козу и капусту нельзя оставлять без перевозчика",
                 "козу с капустой",
                 role="task_rule", scope="task_model"),
        ],
        "missing": [],
        "formalPlanJson": json.dumps({
            "kind": "binary_transfer",
            "participants": ["Перевозчик", "Волк", "Коза", "Капуста"],
            "operator": "Перевозчик", "capacity": 1,
            "unsafePairs": [["Волк", "Коза"], ["Коза", "Капуста"]],
            "initial": dict.fromkeys(["Перевозчик", "Волк", "Коза", "Капуста"], 0),
            "goal": dict.fromkeys(["Перевозчик", "Волк", "Коза", "Капуста"], 1),
        }, ensure_ascii=False),
    }
    return ans


def fake_ai(*answers, num_ctx=8192):
    calls = []
    iterator = iter(answers)
    def chat(*args, **kwargs):
        calls.append((args, kwargs))
        return {"content": json.dumps(next(iterator), ensure_ascii=False)}
    return (SimpleNamespace(
        settings=lambda: {"model": "mock", "numCtx": num_ctx, "keepAlive": "5m"},
        _require=lambda: None, client=lambda: SimpleNamespace(chat=chat)), calls)


class FormalizationTest(unittest.TestCase):
    def test_heater_draft_respects_selected_method_and_is_not_proof(self):
        raw = copy.deepcopy(HEATER)
        ai, calls = fake_ai(answer())
        draft = propose_formalization(ai, raw)
        self.assertEqual(draft["method"], "decision")
        self.assertEqual(draft["untracedCount"], 0)
        self.assertFalse(draft["claims"][0]["verified"])
        self.assertFalse(draft["constraints"][0]["verified"])
        self.assertEqual(draft["constraints"][0]["evidenceStatus"], "traceable_text")
        self.assertFalse(draft["verified"])
        self.assertFalse(draft["mapChanged"])
        self.assertFalse(draft["formalPlanValid"])
        self.assertEqual(raw, HEATER)
        payload = json.loads(calls[0][0][1][1]["content"])
        self.assertEqual(payload["selectedMethod"], "decision")
        self.assertIn("task:question", {s["id"] for s in payload["sources"]})
        self.assertIn("d1", {s["id"] for s in payload["sources"]})

    def test_quoting_user_answer_does_not_verify_technical_constraint(self):
        ai, _ = fake_ai(answer())
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(draft["constraints"][0]["evidenceStatus"], "traceable_text")
        self.assertFalse(draft["constraints"][0]["verified"])
        self.assertIn("не доказывает", draft["constraints"][0]["reviewNote"])

    def test_fabricated_quote_is_flagged_not_accepted_as_evidence(self):
        result = answer()
        result["claims"][0]["quote"] = "Проверено производителем и подтверждено"
        ai, _ = fake_ai(result)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(draft["untracedCount"], 1)
        self.assertEqual(draft["claims"][0]["evidenceStatus"], "citation_not_found")
        self.assertFalse(draft["claims"][0]["quoteFound"])

    def test_unrecognized_source_id_is_retried_then_rejected(self):
        result = answer()
        result["claims"][0]["sourceIds"] = ["invented"]
        ai, calls = fake_ai(result, result)
        with self.assertRaisesRegex(OllamaError, "дважды"):
            propose_formalization(ai, HEATER)
        self.assertEqual(len(calls), 2)

    def test_wrong_method_is_not_allowed_for_explicit_choice(self):
        ai, _ = fake_ai(transfer_answer(), transfer_answer())
        with self.assertRaisesRegex(OllamaError, "дважды"):
            propose_formalization(ai, HEATER)

    def test_real_world_decision_does_not_turn_answers_into_puzzle_rules(self):
        raw = copy.deepcopy(HEATER)
        raw["taskScope"] = "actual"
        draft_answer = answer()
        draft_answer["claims"][0]["role"] = "task_rule"
        draft_answer["claims"][0]["scope"] = "task_model"
        draft_answer["constraints"][0]["role"] = "task_rule"
        draft_answer["constraints"][0]["scope"] = "task_model"
        ai, _ = fake_ai(draft_answer)
        draft = propose_formalization(ai, raw)
        self.assertEqual(draft["claims"][0]["role"], "reported")
        self.assertEqual(draft["claims"][0]["scope"], "actual")
        self.assertEqual(draft["constraints"][0]["role"], "reported")
        self.assertEqual(draft["constraints"][0]["scope"], "actual")
        self.assertTrue(draft["auditWarnings"])
        self.assertFalse(draft["verified"])

    def test_candidate_source_is_not_independent_evidence(self):
        draft_answer = answer()
        draft_answer["claims"] = [
            item("Глухая стена безопасна",
                 "У глухой стены", ["n3"], role="task_rule", scope="task_model")]
        ai, _ = fake_ai(draft_answer)
        draft = propose_formalization(ai, HEATER)
        claim = draft["claims"][0]
        self.assertEqual(claim["role"], "inference")
        self.assertEqual(claim["evidenceStatus"], "candidate_only")
        self.assertIn("альтернатива", claim["reviewNote"])
        self.assertFalse(claim["verified"])

    def test_six_repeated_heater_claims_do_not_become_six_new_questions(self):
        statements = [
            "Место расположения отверстия для выхлопной трубы не определено.",
            "Минимальное расстояние между отопителем и потолком — 1 метр.",
            "Минимальное расстояние между дизельным отопителем и выхлопной трубой — 0 метров.",
            "Отверстие для выхлопной трубы ещё не создано.",
            "Установка у глухой стены позволяет избежать дверного проёма.",
            "Установка у стены с дверью требует учитывать проход.",
        ]
        ans = answer()
        ans["claims"] = [
            item(statement, "", ["n1"], role="task_rule", scope="task_model")
            for statement in statements
        ]
        ans["constraints"] = []
        ans["missing"] = [
            statements[0], statements[1],
            "Минимальное расстояние между отопителем и выхлопной трубой — 0 метров.",
            statements[3], statements[4], statements[5],
        ]
        ai, _ = fake_ai(ans)
        result = propose_formalization(ai, HEATER)
        self.assertEqual(result["missing"], [])
        self.assertEqual(len(result["repeatedMissing"]), 6)
        self.assertEqual({x["role"] for x in result["claims"]}, {"reported"})
        self.assertEqual({x["scope"] for x in result["claims"]}, {"unknown"})

    def test_default_scope_does_not_allow_decision_as_puzzle_axiom(self):
        draft_answer = answer()
        draft_answer["claims"][0]["role"] = "task_rule"
        draft_answer["claims"][0]["scope"] = "task_model"
        ai, _ = fake_ai(draft_answer)
        result = propose_formalization(ai, HEATER)
        self.assertEqual(result["claims"][0]["role"], "reported")
        self.assertEqual(result["claims"][0]["scope"], "unknown")

    def test_missing_repeated_assertions_are_separated_from_real_unknowns(self):
        draft_answer = answer()
        draft_answer["missing"] = [
            "На одной стене есть дверь",
            "Ответ пользователя о расстоянии: 0 метров",
            "Нужна инструкция производителя и проверка монтажных зазоров.",
        ]
        ai, _ = fake_ai(draft_answer)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(draft["missing"], [
            "Нужна инструкция производителя и проверка монтажных зазоров."
        ])
        self.assertEqual(len(draft["repeatedMissing"]), 2)
        self.assertIn("повторяет", "; ".join(draft["auditWarnings"]))

    def test_empty_constraints_when_criterion_card_exists_is_flagged(self):
        draft_answer = answer()
        draft_answer["constraints"] = []
        ai, _ = fake_ai(draft_answer)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(draft["constraints"], [])
        self.assertTrue(any("Критерий" in x for x in draft["auditWarnings"]))

    def test_quote_matches_only_the_actual_referenced_source(self):
        draft_answer = answer()
        draft_answer["constraints"][0]["sourceIds"] = ["d1", "n1"]
        ai, _ = fake_ai(draft_answer)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(draft["constraints"][0]["quoteSourceIds"], ["d1"])
        self.assertIn("Не для всех", draft["constraints"][0]["reviewNote"])

    def test_explicit_model_scope_can_keep_puzzle_rules(self):
        raw = copy.deepcopy(HEATER)
        raw["taskScope"] = "task_model"
        draft_answer = answer()
        draft_answer["claims"][0]["role"] = "task_rule"
        draft_answer["claims"][0]["scope"] = "task_model"
        ai, _ = fake_ai(draft_answer)
        draft = propose_formalization(ai, raw)
        self.assertEqual(draft["claims"][0]["role"], "task_rule")
        self.assertEqual(draft["claims"][0]["scope"], "task_model")
        self.assertFalse(draft["claims"][0]["verified"])

    def test_process_dependency_is_not_reported_as_mandatory_technical_norm(self):
        response = answer()
        response["constraints"] = [dict(
            item("Отвод станет возможен после выполнения отверстия",
                 "0 метров", ["d1"]),
            kind="process_dependency")]
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        constraint = draft["constraints"][0]
        self.assertEqual(constraint["kind"], "process_dependency")
        self.assertEqual(constraint["kindStatus"], "ai_proposal")
        self.assertIn("зависимость", constraint["reviewNote"])
        self.assertNotIn("Обязательность технического требования", constraint["reviewNote"])
        self.assertFalse(constraint["verified"])

    def test_reported_parameter_is_not_promoted_to_engineering_rule(self):
        response = answer()
        response["constraints"][0]["kind"] = "reported_parameter"
        ai, calls = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(draft["constraints"][0]["kind"], "reported_parameter")
        self.assertIn("не является подтверждённым требованием", draft["constraints"][0]["reviewNote"])
        schema = calls[0][1]["schema"]
        constraint_props = schema["properties"]["constraints"]["items"]["properties"]
        self.assertIn("kind", constraint_props)
        self.assertIn("kind", schema["properties"]["constraints"]["items"]["required"])

    def test_work_phases_are_independent_of_user_chosen_work_kinds(self):
        response = answer()
        response["missing"] = [
            "Оценка удобства вариантов",
            "Подтвердить исходные условия",
            "Выбрать положение оборудования",
        ]
        response["missingTypes"] = [
            "verification_needed", "verification_needed", "design_variable"
        ]
        response["workPhases"] = ["evaluation", "foundation", "design"]
        raw = copy.deepcopy(HEATER)
        raw["formalizationReviews"] = {
            "Оценка удобства вариантов": "verification_needed"
        }
        ai, calls = fake_ai(response)
        draft = propose_formalization(ai, raw)
        self.assertEqual([x["phase"] for x in draft["workItems"]],
                         response["workPhases"])
        self.assertEqual(draft["workItems"][0]["status"], "user_classified")
        self.assertEqual(draft["workItems"][0]["kind"], "verification_needed")
        self.assertEqual(draft["workItems"][0]["phase"], "evaluation")
        self.assertTrue(all(x["phaseStatus"] == "ai_proposal"
                            for x in draft["workItems"]))
        schema = calls[0][1]["schema"]
        self.assertIn("workPhases", schema["required"])
        self.assertEqual(raw["formalizationReviews"],
                         {"Оценка удобства вариантов": "verification_needed"})

    def test_work_phase_survives_duplicate_missing_filter(self):
        response = answer()
        response["missing"] = [
            "На одной стене есть дверь",
            "Требуется определить применимые требования",
            "Оценить эффективность вариантов",
        ]
        response["missingTypes"] = [
            "input_needed", "verification_needed", "analysis_needed"
        ]
        response["workPhases"] = ["undetermined", "foundation", "evaluation"]
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual([x["phase"] for x in draft["workItems"]],
                         ["foundation", "evaluation"])
        self.assertEqual(len(draft["repeatedMissing"]), 1)

    def test_missing_or_bad_work_phases_do_not_invent_priority(self):
        for phases in (None, ["foundation"], ["unknown_phase"]):
            response = answer()
            response["missing"] = ["Проверить срок", "Получить источник"]
            response["missingTypes"] = ["verification_needed", "input_needed"]
            if phases is not None:
                response["workPhases"] = phases
            ai, _ = fake_ai(response)
            draft = propose_formalization(ai, HEATER)
            self.assertTrue(all(x["phase"] == "undetermined"
                                for x in draft["workItems"]))
            self.assertTrue(any("не определила порядок" in w
                                for w in draft["auditWarnings"]))

    def test_compact_dependency_indices_map_to_original_work_items(self):
        response = answer()
        response["missing"] = ["Получить исходные сведения",
                               "Определить конфигурацию", "Оценить варианты"]
        response["missingTypes"] = ["input_needed", "design_variable", "analysis_needed"]
        response["workPhases"] = ["foundation", "design", "evaluation"]
        response["workDependencies"] = [
            {"beforeIndex": 0, "afterIndex": 1,
             "reason": "Конфигурация зависит от исходных сведений."},
            {"beforeIndex": 1, "afterIndex": 2,
             "reason": "Оценка требует предложенных вариантов."},
        ]
        ai, calls = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        links = draft["workDependencies"]
        self.assertEqual([(x["before"], x["after"]) for x in links], [
            ("Получить исходные сведения", "Определить конфигурацию"),
            ("Определить конфигурацию", "Оценить варианты"),
        ])
        self.assertTrue(all(x["verified"] is False for x in links))
        item_schema = calls[0][1]["schema"]["properties"]["workDependencies"]["items"]
        self.assertEqual(item_schema["required"],
                         ["beforeIndex", "afterIndex", "reason"])
        self.assertNotIn("before", item_schema["properties"])

    def test_compact_dependency_indices_pointing_to_filtered_items_are_discarded(self):
        response = answer()
        response["missing"] = [
            "На одной стене есть дверь",
            "Получить независимые требования",
            "Сопоставить варианты",
        ]
        response["missingTypes"] = ["input_needed", "input_needed", "analysis_needed"]
        response["workDependencies"] = [
            {"beforeIndex": 0, "afterIndex": 2,
             "reason": "Нельзя опираться на удалённый повтор."},
            {"beforeIndex": 1, "afterIndex": 2,
             "reason": "Сравнение требует исходных требований."},
            {"beforeIndex": 3, "afterIndex": 2,
             "reason": "Несуществующий индекс."},
            {"beforeIndex": 1, "afterIndex": 1,
             "reason": "Самоссылка."},
        ]
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(len(draft["workDependencies"]), 1)
        self.assertEqual(draft["workDependencies"][0]["before"],
                         "Получить независимые требования")
        self.assertTrue(any("связь" in w or "индекс" in w
                            for w in draft["auditWarnings"]))

    def test_truncated_first_response_retries_with_larger_budget_without_prompt_growth(self):
        calls = []
        correct = json.dumps(answer(), ensure_ascii=False)
        replies = iter([
            {"content": '{"method":"decision",', "doneReason": "length"},
            {"content": correct, "doneReason": "stop"},
        ])
        def chat(*args, **kwargs):
            calls.append((args, kwargs))
            return next(replies)
        ai = SimpleNamespace(
            settings=lambda: {"model": "mock", "numCtx": 8192, "keepAlive": "5m"},
            _require=lambda: None, client=lambda: SimpleNamespace(chat=chat)
        )
        result = propose_formalization(ai, HEATER)
        self.assertEqual(result["method"], "decision")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1]["num_predict"], 2700)
        self.assertEqual(calls[1][1]["num_predict"], 3800)
        self.assertEqual(calls[0][0][1], calls[1][0][1])
        self.assertEqual(len(calls[1][0][1]), 2)

    def test_two_truncations_report_actionable_limit_error(self):
        calls = []
        def chat(*args, **kwargs):
            calls.append(kwargs["num_predict"])
            return {"content": '{"method":"decision"', "doneReason": "length"}
        ai = SimpleNamespace(
            settings=lambda: {"model": "mock", "numCtx": 8192, "keepAlive": "5m"},
            _require=lambda: None, client=lambda: SimpleNamespace(chat=chat)
        )
        with self.assertRaisesRegex(OllamaError, "numCtx"):
            propose_formalization(ai, HEATER)
        self.assertEqual(calls, [2700, 3800])

    def test_proposed_work_dependencies_keep_source_text_and_uncertainty(self):
        response = answer()
        response["missing"] = [
            "Получить исходные параметры", "Разработать конфигурацию",
            "Сравнить подходящие варианты",
        ]
        response["missingTypes"] = [
            "input_needed", "design_variable", "analysis_needed",
        ]
        response["workPhases"] = ["foundation", "design", "evaluation"]
        response["workDependencies"] = [
            {"before": "Получить исходные параметры",
             "after": "Разработать конфигурацию",
             "reason": "Нельзя проверить конкретные ограничения без параметров."},
            {"before": "Разработать конфигурацию",
             "after": "Сравнить подходящие варианты",
             "reason": "Сравнение предполагает определённые варианты."},
        ]
        ai, calls = fake_ai(response)
        source = copy.deepcopy(HEATER)
        result = propose_formalization(ai, source)
        self.assertEqual(len(result["workDependencies"]), 2)
        self.assertEqual(result["workDependencies"][0]["status"], "ai_proposal")
        self.assertTrue(all(x["verified"] is False
                            for x in result["workDependencies"]))
        self.assertEqual(result["workDependencies"][1]["after"],
                         "Сравнить подходящие варианты")
        self.assertIn("workDependencies", calls[0][1]["schema"]["required"])
        self.assertEqual(source, HEATER)

    def test_untraceable_or_self_referential_work_dependencies_are_ignored(self):
        response = answer()
        response["missing"] = ["Сбор данных", "Сравнение"]
        response["missingTypes"] = ["input_needed", "analysis_needed"]
        response["workDependencies"] = [
            {"before": "Сбор данных", "after": "Сравнение",
             "reason": "Варианты нужно оценить после сбора данных."},
            {"before": "Неизвестный этап", "after": "Сравнение",
             "reason": "Выдуманный источник."},
            {"before": "Сбор данных", "after": "Сбор данных",
             "reason": "Самоссылка."},
        ]
        ai, _ = fake_ai(response)
        result = propose_formalization(ai, HEATER)
        self.assertEqual(len(result["workDependencies"]), 1)
        self.assertEqual(result["workDependencies"][0]["before"], "Сбор данных")
        self.assertTrue(any("связь" in x for x in result["auditWarnings"]))

    def test_legacy_response_without_work_dependencies_is_accepted(self):
        ai, _ = fake_ai(answer())
        result = propose_formalization(ai, HEATER)
        self.assertEqual(result["workDependencies"], [])

    def test_missing_items_are_not_all_questions_to_user(self):
        response = answer()
        response["missing"] = [
            "Руководство производителя",
            "Расположение отверстия для выхлопной трубы",
            "Проверка монтажных требований",
            "Оценить распределение тепла",
        ]
        response["missingTypes"] = [
            "input_needed", "design_variable",
            "verification_needed", "analysis_needed",
        ]
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual([x["kind"] for x in draft["workItems"]],
                         response["missingTypes"])
        self.assertTrue(all(x["status"] == "ai_proposal" for x in draft["workItems"]))

    def test_unknown_classification_is_not_silently_input_needed(self):
        response = answer()
        response["missingTypes"] = ["design_variable", "input_needed"]
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(draft["workItems"][0]["kind"], "unclear")
        self.assertEqual(draft["workItems"][0]["status"], "needs_review")
        self.assertTrue(any("не классифицировал" in x for x in draft["auditWarnings"]))

    def test_work_item_types_survive_duplicate_filtering(self):
        response = answer()
        response["missing"] = [
            "На одной стене есть дверь",
            "Проверка монтажных требований производителя",
        ]
        response["missingTypes"] = ["design_variable", "verification_needed"]
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(len(draft["repeatedMissing"]), 1)
        self.assertEqual([x["text"] for x in draft["workItems"]],
                         ["Проверка монтажных требований производителя"])
        self.assertEqual(draft["workItems"][0]["kind"], "verification_needed")

    def test_planning_constraints_can_be_explicit_puzzle_rules(self):
        response = transfer_answer()
        for item_ in response["constraints"]:
            item_["kind"] = "claimed_requirement"
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, RIVER)
        self.assertTrue(all(x["role"] == "task_rule" for x in draft["constraints"]))
        self.assertTrue(all(x["authority"] == "unconfirmed_model_premise"
                            for x in draft["constraints"]))
        self.assertFalse(draft["verified"])

    def test_task_question_is_goal_not_a_reported_fact(self):
        raw = copy.deepcopy(HEATER)
        raw["nodes"].append({
            "id": "question-card", "type": "Вопрос",
            "title": raw["question"], "body": ""
        })
        response = answer()
        response["claims"].insert(0, item(
            raw["question"], raw["question"],
            ["task:question", "question-card"]
        ))
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, raw)
        self.assertEqual(len(draft["taskPrompts"]), 1)
        self.assertEqual(len(draft["claims"]), 1)
        self.assertEqual(draft["taskPrompts"][0]["text"], raw["question"])
        self.assertTrue(any("вопроса" in s for s in draft["auditWarnings"]))
        self.assertFalse(draft["verified"])

    def test_alternative_cards_cannot_become_mandatory_constraints(self):
        response = answer()
        response["constraints"] = [
            dict(item("Рассмотреть установку у глухой стены",
                      "У глухой стены", ["n3"],
                      role="inference"), kind="claimed_requirement"),
            dict(item("Рассмотреть установку у стены с дверью",
                      "У стены с дверью", ["n4"],
                      role="inference"), kind="claimed_requirement"),
        ]
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(draft["constraints"], [])
        self.assertEqual(len(draft["candidateNotes"]), 2)
        self.assertEqual(draft["candidateOnlyCount"], 2)
        self.assertEqual(draft["untracedCount"], 0,
                         "Quoted alternatives are not evidence, but their citations do exist")
        self.assertTrue(all(n["kind"] == "not_constraint"
                            for n in draft["candidateNotes"]))
        self.assertTrue(all("не независимое требование" in n["reviewNote"]
                            for n in draft["candidateNotes"]))
        self.assertTrue(any("Описания альтернатив исключены из обязательных требований" in s
                            for s in draft["auditWarnings"]))
        self.assertFalse(draft["verified"])

    def test_six_unrelated_checks_all_classified_as_verification_are_reviewed(self):
        response = answer()
        response["missing"] = [
            "Расстояние до потолка",
            "Расстояние до двери",
            "Место вывода выхлопа",
            "Требования изготовителя",
            "Доступ для ремонта",
            "Оценить тепловой поток",
        ]
        response["missingTypes"] = ["verification_needed"] * 6
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual(len(draft["workItems"]), 6)
        self.assertTrue(all(x["kind"] == "unclear" and
                            x["status"] == "needs_review" and
                            x["modelKind"] == "verification_needed"
                            for x in draft["workItems"]))
        self.assertTrue(any("всем пунктам" in s
                            for s in draft["auditWarnings"]))

    def test_different_work_types_are_preserved_as_proposals(self):
        response = answer()
        response["missing"] = [
            "Уточнить модель изделия", "Рассчитать размещение",
            "Получить документ о требованиях",
        ]
        response["missingTypes"] = [
            "input_needed", "analysis_needed", "verification_needed"
        ]
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, HEATER)
        self.assertEqual([x["kind"] for x in draft["workItems"]],
                         response["missingTypes"])
        self.assertTrue(all(x["status"] == "ai_proposal"
                            for x in draft["workItems"]))

    def test_user_reviewed_work_kind_takes_precedence_over_model_category(self):
        raw = copy.deepcopy(HEATER)
        raw["formalizationReviews"] = {
            "Место расположения отверстия для выхлопной трубы": "design_variable"
        }
        response = answer()
        response["missing"] = [
            "Место расположения отверстия для выхлопной трубы",
            "Проверка монтажных требований производителя",
        ]
        response["missingTypes"] = ["input_needed", "verification_needed"]
        ai, calls = fake_ai(response)
        draft = propose_formalization(ai, raw)
        self.assertEqual(draft["workItems"][0]["kind"], "design_variable")
        self.assertEqual(draft["workItems"][0]["modelKind"], "input_needed")
        self.assertEqual(draft["workItems"][0]["status"], "user_classified")
        self.assertEqual(draft["workItems"][1]["kind"], "verification_needed")
        self.assertEqual(draft["workItems"][1]["status"], "ai_proposal")
        self.assertFalse(draft["verified"])
        self.assertFalse(draft["mapChanged"])
        self.assertEqual(raw["formalizationReviews"][
            "Место расположения отверстия для выхлопной трубы"], "design_variable")
        payload = json.loads(calls[0][0][1][1]["content"])
        self.assertEqual(payload["reviewedWorkItemKinds"], raw["formalizationReviews"])

    def test_reject_unknown_review_category_without_model_call(self):
        raw = copy.deepcopy(HEATER)
        raw["formalizationReviews"] = {"Неизвестный пункт": "verified_norm"}
        ai, calls = fake_ai(answer())
        with self.assertRaisesRegex(ValueError, "категория"):
            propose_formalization(ai, raw)
        self.assertEqual(calls, [])

    def test_manual_override_wins_even_after_uniform_model_classification(self):
        raw = copy.deepcopy(HEATER)
        raw["formalizationReviews"] = {"Расположение выхода": "design_variable"}
        response = answer()
        response["missing"] = [
            "Расположение выхода", "Проверка инструкции",
            "Расчёт потерь",
        ]
        response["missingTypes"] = ["verification_needed"] * 3
        ai, _ = fake_ai(response)
        draft = propose_formalization(ai, raw)
        self.assertEqual(draft["workItems"][0]["status"], "user_classified")
        self.assertEqual(draft["workItems"][0]["kind"], "design_variable")
        self.assertEqual(draft["workItems"][1]["status"], "needs_review")

    def test_valid_river_model_is_proposal_not_applied(self):
        raw = copy.deepcopy(RIVER)
        ai, _ = fake_ai(transfer_answer())
        draft = propose_formalization(ai, raw)
        self.assertTrue(draft["formalPlanValid"])
        self.assertFalse(draft["verified"])
        self.assertEqual(draft["untracedCount"], 0)
        self.assertEqual(draft["method"], "planning")
        self.assertEqual(json.loads(draft["formalPlanJson"])["capacity"], 1)
        self.assertNotIn("formalPlan", raw)
        self.assertEqual(raw, RIVER)

    def test_missing_capacity_cannot_be_silently_defaulted(self):
        result = transfer_answer()
        plan = json.loads(result["formalPlanJson"])
        del plan["capacity"]
        result["formalPlanJson"] = json.dumps(plan, ensure_ascii=False)
        ai, _ = fake_ai(result)
        draft = propose_formalization(ai, RIVER)
        self.assertFalse(draft["formalPlanValid"])
        self.assertIn("capacity", draft["formalPlanError"])

    def test_missing_initial_or_goal_cannot_be_silently_defaulted(self):
        for field in ("initial", "goal"):
            result = transfer_answer()
            plan = json.loads(result["formalPlanJson"])
            del plan[field]
            result["formalPlanJson"] = json.dumps(plan, ensure_ascii=False)
            ai, _ = fake_ai(result)
            draft = propose_formalization(ai, RIVER)
            self.assertFalse(draft["formalPlanValid"])
            self.assertIn(field, draft["formalPlanError"])

    def test_missing_unsafe_pairs_cannot_be_silently_defaulted(self):
        result = transfer_answer()
        plan = json.loads(result["formalPlanJson"])
        del plan["unsafePairs"]
        result["formalPlanJson"] = json.dumps(plan, ensure_ascii=False)
        ai, _ = fake_ai(result)
        draft = propose_formalization(ai, RIVER)
        self.assertFalse(draft["formalPlanValid"])
        self.assertIn("unsafePairs", draft["formalPlanError"])

    def test_incomplete_rules_remain_empty_without_invented_defaults(self):
        result = transfer_answer()
        result["formalPlanJson"] = ""
        result["missing"] = ["Вместимость лодки неизвестна."]
        ai, _ = fake_ai(result)
        draft = propose_formalization(ai, RIVER)
        self.assertFalse(draft["formalPlanValid"])
        self.assertIn("Вместимость лодки неизвестна.", draft["missing"])

    def test_generic_binary_actions_are_supported(self):
        result = transfer_answer()
        result["formalPlanJson"] = json.dumps({
            "kind": "binary_actions",
            "variables": ["switch", "lamp"],
            "initial": {"switch": 0, "lamp": 0},
            "goal": {"switch": 1, "lamp": 1},
            "actions": [{"id": "turn_on", "title": "Включить",
                         "requires": {"switch": 0}, "effects": {"switch": 1, "lamp": 1}}],
            "forbidden": [],
        })
        ai, _ = fake_ai(result)
        self.assertTrue(propose_formalization(ai, RIVER)["formalPlanValid"])

    def test_question_is_citable_but_not_verification(self):
        result = answer()
        result["claims"] = [item("Вопрос про отопитель", "Где разместить отопитель",
                                 ["task:question"])]
        ai, _ = fake_ai(result)
        draft = propose_formalization(ai, HEATER)
        self.assertTrue(draft["claims"][0]["quoteFound"])
        self.assertFalse(draft["claims"][0]["verified"])

    def test_large_map_rejected_without_truncation(self):
        raw = copy.deepcopy(HEATER)
        raw["nodes"][0]["body"] = "Информация о мастерской. " * 1200
        ai, calls = fake_ai(answer(), num_ctx=8192)
        with self.assertRaisesRegex(ValueError, "numCtx"):
            propose_formalization(ai, raw)
        self.assertEqual(calls, [])

    def test_auto_mode_can_leave_method_undetermined(self):
        raw = copy.deepcopy(HEATER)
        raw["taskKind"] = "auto"
        result = answer()
        result["method"] = "undetermined"
        result["formalPlanJson"] = ""
        ai, _ = fake_ai(result)
        draft = propose_formalization(ai, raw)
        self.assertEqual(draft["method"], "undetermined")

    def test_dialogue_id_collision_is_validation_error(self):
        raw = copy.deepcopy(HEATER)
        raw["dialogue"][0]["id"] = "n1"
        ai, calls = fake_ai(answer())
        with self.assertRaisesRegex(ValueError, "идентификатор"):
            propose_formalization(ai, raw)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
