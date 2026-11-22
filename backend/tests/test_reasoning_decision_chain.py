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
        self.assertEqual(len(chain["conditions"]), 1)
        self.assertEqual(len(chain["proposedConditions"]), 1)
        self.assertEqual(chain["proposedConditions"][0]["sourceRefs"], ["f1"])
        self.assertEqual(chain["proposedConditions"][0]["verified"], False)
        self.assertEqual(chain["conditions"][0]["suggestedKind"], "claimed_requirement")
        self.assertEqual(chain["conditions"][0]["authority"], "unverified")
        self.assertEqual(len(chain["otherConsiderations"]["process_dependency"]), 1)
        self.assertEqual(len(chain["evaluations"]), 2)
        self.assertTrue(all(not e["verified"] for e in chain["evaluations"]))
        self.assertFalse(chain["resolution"]["canConclude"])
        self.assertEqual(raw, {**HEATER, "draft": draft()})

    def test_interpretations_of_reported_state_and_sequence_do_not_inflate_checks(self):
        raw = copy.deepcopy(HEATER)
        raw["draft"] = {
            "method": "decision",
            "constraints": [
                {"text": "Нет предусмотренного отверстия",
                 "kind": "claimed_requirement", "sourceIds": ["f1"]},
                {"text": "Сообщённый монтажный параметр",
                 "kind": "claimed_requirement", "sourceIds": ["d1"]},
                {"text": "После подготовки стены предусмотрен монтаж",
                 "kind": "claimed_requirement", "sourceIds": ["d1"]},
            ],
            "workItems": [],
        }
        before = copy.deepcopy(raw)
        result = build_decision_chain(raw)
        self.assertEqual(len(result["conditions"]), 1)
        self.assertEqual(len(result["evaluations"]), 2)
        self.assertEqual(result["unresolvedEvaluationCount"], 2)
        self.assertEqual(len(result["proposedConditions"]), 3)
        self.assertTrue(all(p["status"] == "requires_semantic_review"
                            and not p["verified"]
                            for p in result["proposedConditions"]))
        self.assertTrue(all(p["sourceRefs"] for p in result["proposedConditions"]))
        self.assertFalse(result["resolution"]["canConclude"])
        self.assertEqual(raw, before)

    def test_genuine_proposed_requirement_is_retained_as_suggestion_not_lost(self):
        raw = copy.deepcopy(HEATER)
        raw["draft"] = {
            "method": "decision",
            "constraints": [
                {"text": "Проверить сроки доставки по соглашению",
                 "kind": "claimed_requirement", "sourceIds": ["f1"]},
            ],
            "workItems": [],
        }
        result = build_decision_chain(raw)
        self.assertEqual(len(result["conditions"]), 1)
        self.assertEqual(result["proposedConditions"][0]["text"],
                         "Проверить сроки доставки по соглашению")
        self.assertEqual(result["proposedConditions"][0]["authority"], "unverified")
        self.assertEqual(len(result["evaluations"]), 2)

    def test_explicit_criteria_are_evaluated_even_with_conflicting_ai_proposal(self):
        raw = copy.deepcopy(HEATER)
        raw["draft"] = {
            "method": "decision",
            "constraints": [
                {"text": "Под вопросом применимость",
                 "kind": "unclear", "sourceIds": ["f1"]},
                {"text": "Срок доставки", "kind": "preference", "sourceIds": ["f1"]},
            ],
            "workItems": [],
        }
        result = build_decision_chain(raw)
        self.assertEqual(len(result["conditions"]), 1)
        self.assertEqual(len(result["proposedConditions"]), 1)
        self.assertEqual(len(result["otherConsiderations"]["preference"]), 1)
        self.assertFalse(result["conditions"][0]["verified"])

    def test_proposed_work_phases_survive_decision_chain_without_becoming_facts(self):
        source = copy.deepcopy(HEATER)
        source["draft"] = draft()
        source["draft"]["workItems"][0]["phase"] = "foundation"
        source["draft"]["workItems"][1]["phase"] = "design"
        result = build_decision_chain(source)
        self.assertEqual([x["phase"] for x in result["workItems"]],
                         ["foundation", "design"])
        self.assertTrue(all(x["phaseStatus"] == "ai_proposal"
                            for x in result["workItems"]))
        self.assertTrue(all(not x["verified"] for x in result["workItems"]))
        self.assertFalse(result["resolution"]["canConclude"])

    def test_malformed_work_phase_is_rejected_without_silent_fallback(self):
        source = copy.deepcopy(HEATER)
        source["draft"] = draft()
        source["draft"]["workItems"][0]["phase"] = ["invalid"]
        with self.assertRaisesRegex(ValueError, "классификация"):
            build_decision_chain(source)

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


class AssessmentRecordsTest(unittest.TestCase):
    def review(self, **changes):
        record = {
            "optionId": "a1", "checkId": "c1",
            "optionTitle": "У глухой стены", "optionDescription": "",
            "conditionText": "Заявленный зазор 0 м",
            "conditionDetail": "Со слов пользователя, без инструкции производителя.",
            "finding": "appears_met", "basis": "Со слов работника предполагается выполнение.",
            "basisKind": "user_statement", "sourceId": "f1",
            "sourceTitle": "Мастерская",
            "sourceBody": "Одна стена глухая, у другой входная дверь.",
        }
        record.update(changes)
        return record

    def test_saved_evaluation_preserves_user_basis_but_does_not_verify(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review()]
        before = copy.deepcopy(raw)
        chain = build_decision_chain(raw)
        self.assertEqual(chain["reviewSummary"]["userReported"], 1)
        self.assertEqual(chain["reviewSummary"]["verified"], 0)
        by_option = {x["optionId"]: x for x in chain["evaluations"]}
        self.assertEqual(by_option["a1"]["status"], "user_reported")
        self.assertEqual(by_option["a1"]["evidenceStatus"], "user_supplied_unverified")
        self.assertFalse(by_option["a1"]["verified"])
        self.assertEqual(by_option["a1"]["review"]["finding"], "appears_met")
        self.assertEqual(by_option["a1"]["review"]["sourceId"], "f1")
        self.assertEqual(by_option["a1"]["review"]["sourceTitle"], "Мастерская")
        self.assertEqual(by_option["a2"]["status"], "not_evaluated")
        self.assertFalse(chain["conditions"][0]["verified"])
        self.assertFalse(chain["resolution"]["canConclude"])
        self.assertIsNone(chain["resolution"]["recommendedOptionId"])
        self.assertEqual(chain["stages"][3]["status"], "partly_reviewed")
        self.assertEqual(raw, before)

    def test_negative_report_does_not_certify_infeasibility(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review(
            finding="appears_unmet", basisKind="observation",
            basis="Дверной проём мешает монтажу, по предварительному осмотру.")]
        chain = build_decision_chain(raw)
        review = chain["evaluations"][0]["review"]
        self.assertEqual(review["finding"], "appears_unmet")
        self.assertFalse(review["verified"])
        self.assertFalse(chain["resolution"]["canConclude"])

    def test_user_claim_of_non_applicability_is_not_an_authority_decision(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review(
            finding="not_applicable", basis="Полагаю, что относится к другой конструкции.")]
        chain = build_decision_chain(raw)
        evaluation = chain["evaluations"][0]
        self.assertEqual(evaluation["applicability"], "user_claimed_not_applicable")
        self.assertEqual(chain["conditions"][0]["applicability"], "unknown")
        self.assertFalse(chain["resolution"]["canConclude"])

    def test_modified_condition_or_option_invalidates_review(self):
        for kind in ("condition", "option"):
            raw = copy.deepcopy(HEATER)
            raw["decisionAssessments"] = [self.review()]
            if kind == "condition":
                raw["nodes"][1]["title"] += " (обновлено)"
            else:
                raw["nodes"][2]["body"] = "Изменённое описание."
            chain = build_decision_chain(raw)
            self.assertEqual(chain["reviewSummary"]["stale"], 1)
            self.assertEqual(chain["reviewSummary"]["userReported"], 0)
            self.assertEqual(chain["evaluations"][0]["status"], "not_evaluated")

    def test_removing_criterion_marks_old_review_stale_without_crash(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review()]
        raw["nodes"] = [x for x in raw["nodes"] if x["id"] != "c1"]
        raw["edges"] = []
        chain = build_decision_chain(raw)
        self.assertEqual(chain["reviewSummary"]["stale"], 1)
        self.assertEqual(chain["resolution"]["status"], "needs_criteria")

    def test_reference_to_alternative_is_not_independent_evidence(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review(
            sourceId="a1", sourceTitle="У глухой стены", sourceBody="")]
        chain = build_decision_chain(raw)
        self.assertEqual(chain["evaluations"][0]["review"]["sourceReliability"],
                         "candidate_not_independent")
        self.assertFalse(chain["evaluations"][0]["review"]["verified"])

    def test_unknown_source_makes_old_review_stale(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review(sourceId="fake")]
        chain = build_decision_chain(raw)
        self.assertEqual(chain["reviewSummary"]["stale"], 1)
        self.assertEqual(chain["reviewSummary"]["userReported"], 0)
        self.assertFalse(chain["resolution"]["canConclude"])

    def test_editing_or_deleting_cited_source_invalidates_evaluation(self):
        for mode in ("edit", "delete"):
            raw = copy.deepcopy(HEATER)
            raw["decisionAssessments"] = [self.review()]
            if mode == "edit":
                raw["nodes"][0]["body"] += " Изменено."
            else:
                raw["nodes"].pop(0)
            chain = build_decision_chain(raw)
            self.assertEqual(chain["reviewSummary"]["stale"], 1)
            self.assertEqual(chain["reviewSummary"]["userReported"], 0)
            self.assertEqual(chain["evaluations"][0]["status"], "not_evaluated")

    def test_missing_basis_is_rejected(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review(basis="   ")]
        with self.assertRaisesRegex(ValueError, "оценка"):
            build_decision_chain(raw)

    def test_bad_status_is_rejected(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review(finding="confirmed_safe")]
        with self.assertRaisesRegex(ValueError, "оценка"):
            build_decision_chain(raw)

    def test_duplicate_assessments_rejected(self):
        raw = copy.deepcopy(HEATER)
        raw["decisionAssessments"] = [self.review(), self.review()]
        with self.assertRaisesRegex(ValueError, "Повторяющаяся"):
            build_decision_chain(raw)

    def test_other_domain_uses_same_provenance_contract(self):
        raw = {
            "question": "Как доставить изделие?",
            "taskKind": "decision",
            "nodes": [
                {"id": "a", "type": "Альтернатива", "title": "По железной дороге", "body": ""},
                {"id": "b", "type": "Альтернатива", "title": "Автомобилем", "body": ""},
                {"id": "k", "type": "Критерий", "title": "Срок", "body": ""},
            ],
            "decisionAssessments": [{
                "optionId": "a", "checkId": "k",
                "optionTitle": "По железной дороге", "optionDescription": "",
                "conditionText": "Срок", "conditionDetail": "",
                "finding": "appears_met", "basisKind": "calculation",
                "basis": "Предварительная оценка: 4 дня.", "sourceId": "",
                "sourceTitle": "", "sourceBody": "",
            }],
        }
        chain = build_decision_chain(raw)
        self.assertEqual(chain["reviewSummary"]["userReported"], 1)
        self.assertFalse(chain["resolution"]["canConclude"])


class CriterionSourceReviewTest(unittest.TestCase):
    def record(self, **changes):
        d = {
            "checkId": "c1",
            "conditionText": "Заявленный зазор 0 м",
            "conditionDetail": "Со слов пользователя, без инструкции производителя.",
            "kind": "claimed_requirement",
            "finding": "needs_evidence",
            "reference": "Нужно найти инструкцию конкретной модели",
            "excerpt": "Одна стена глухая, у другой входная дверь.",
            "applicabilityReason": "Пока не установлены монтажные ограничения.",
            "sourceId": "f1",
            "sourceTitle": "Мастерская",
            "sourceBody": "Одна стена глухая, у другой входная дверь.",
        }
        d.update(changes)
        return d

    def test_quote_matched_but_authority_remains_unverified(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record(finding="user_considers_applicable")]
        before = copy.deepcopy(data)
        result = build_decision_chain(data)
        review = result["conditions"][0]["criterionReview"]
        self.assertTrue(review["sourceQuoted"])
        self.assertEqual(review["status"], "user_reported")
        self.assertFalse(review["independentlyVerified"])
        self.assertEqual(result["conditions"][0]["authority"], "unverified")
        self.assertFalse(result["conditions"][0]["verified"])
        self.assertEqual(result["reviewSummary"]["criteriaReported"], 1)
        self.assertEqual(result["reviewSummary"]["criteriaVerified"], 0)
        self.assertFalse(result["resolution"]["canConclude"])
        self.assertEqual(data, before)

    def test_missing_quote_is_not_silently_reported_as_verified(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record(excerpt="В инструкции подтверждено")]
        result = build_decision_chain(data)
        self.assertFalse(result["conditions"][0]["criterionReview"]["sourceQuoted"])
        self.assertFalse(result["resolution"]["canConclude"])

    def test_claimed_applicability_requires_document_reference_or_source(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record(
            finding="user_considers_applicable", reference="",
            sourceId="", sourceTitle="", sourceBody="")]
        with self.assertRaisesRegex(ValueError, "источник"):
            build_decision_chain(data)

    def test_needs_evidence_without_source_is_valid_unconfirmed_record(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record(
            sourceId="", sourceTitle="", sourceBody="", reference="",
            excerpt="", finding="needs_evidence")]
        result = build_decision_chain(data)
        self.assertEqual(result["reviewSummary"]["criteriaReported"], 1)
        self.assertFalse(result["conditions"][0]["criterionReview"]["sourceQuoted"])
        self.assertFalse(result["conditions"][0]["verified"])

    def test_user_claim_of_non_applicability_does_not_remove_condition(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record(
            finding="user_considers_not_applicable")]
        result = build_decision_chain(data)
        self.assertEqual(len(result["conditions"]), 1)
        self.assertEqual(result["conditions"][0]["applicability"], "unknown")
        self.assertEqual(len(result["evaluations"]), 2)
        self.assertFalse(result["resolution"]["canConclude"])

    def test_editing_or_deleting_referenced_source_makes_review_stale(self):
        for kind in ("edit", "delete"):
            data = copy.deepcopy(HEATER)
            data["criterionReviews"] = [self.record()]
            if kind == "edit":
                data["nodes"][0]["body"] += " Новое измерение"
            else:
                data["nodes"].pop(0)
            result = build_decision_chain(data)
            self.assertEqual(result["reviewSummary"]["criteriaStale"], 1)
            self.assertEqual(result["reviewSummary"]["criteriaReported"], 0)
            self.assertIsNone(result["conditions"][0]["criterionReview"])

    def test_changed_criterion_invalidates_old_review(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record()]
        data["nodes"][1]["title"] = "Требуется новая проверка"
        result = build_decision_chain(data)
        self.assertEqual(result["reviewSummary"]["criteriaStale"], 1)
        self.assertFalse(result["conditions"][0]["verified"])

    def test_self_citation_is_flagged_as_non_independent(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record(
            sourceId="c1", sourceTitle="Заявленный зазор 0 м",
            sourceBody="Со слов пользователя, без инструкции производителя.",
            excerpt="Со слов пользователя")]
        result = build_decision_chain(data)
        review = result["conditions"][0]["criterionReview"]
        self.assertEqual(review["sourceKind"], "Критерий")
        self.assertIn("не независимое", review["sourceWarning"])
        self.assertFalse(review["independentlyVerified"])

    def test_duplicate_records_and_bad_verification_claim_are_rejected(self):
        for records in (
            [self.record(), self.record()],
            [self.record(finding="verified_true")],
            [dict(self.record(), independentlyVerified=True)],
        ):
            data = copy.deepcopy(HEATER)
            data["criterionReviews"] = records
            with self.assertRaises(ValueError):
                build_decision_chain(data)

    def test_criterion_review_yields_explicit_next_verification_action(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record(
            finding="needs_evidence")]
        result = build_decision_chain(data)
        self.assertEqual(len(result["unresolvedChecks"]), 1)
        self.assertIn("основания", result["unresolvedChecks"][0]["action"])
        self.assertEqual(result["unresolvedEvaluationCount"], 2)
        self.assertFalse(result["resolution"]["canConclude"])

    def test_missing_source_quote_requires_explicit_followup(self):
        data = copy.deepcopy(HEATER)
        data["criterionReviews"] = [self.record(
            finding="user_considers_applicable",
            excerpt="Несуществующее требование к установке")]
        result = build_decision_chain(data)
        self.assertIn("Уточнить цитату", result["unresolvedChecks"][0]["action"])
        self.assertEqual(result["reviewSummary"]["criteriaVerified"], 0)

    def test_unrelated_delivery_choice_accepts_same_protocol(self):
        data = {
            "question": "Выбрать способ перевозки?", "taskKind": "decision",
            "nodes": [
                {"id": "a", "type": "Альтернатива", "title": "Поезд", "body": ""},
                {"id": "b", "type": "Альтернатива", "title": "Автомобиль", "body": ""},
                {"id": "k", "type": "Критерий", "title": "Срок", "body": ""},
            ],
            "criterionReviews": [{
                "checkId": "k", "conditionText": "Срок",
                "conditionDetail": "", "kind": "preference",
                "finding": "user_considers_applicable",
                "reference": "Заявка заказчика, пункт о сроках",
                "excerpt": "Срок доставки", "applicabilityReason": "Важный критерий выбора.",
                "sourceId": "", "sourceTitle": "", "sourceBody": "",
            }],
        }
        result = build_decision_chain(data)
        self.assertEqual(result["reviewSummary"]["criteriaReported"], 1)
        self.assertEqual(result["conditions"][0]["suggestedKind"], "preference")
        self.assertFalse(result["resolution"]["canConclude"])


if __name__ == "__main__":
    unittest.main()
