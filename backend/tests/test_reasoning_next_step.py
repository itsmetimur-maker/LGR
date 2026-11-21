"""Tests for the guided reasoning next-step contract."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.reasoning_next_step import suggest_next_step
from lifegraph.ai.ollama import OllamaError

CARD = dict(id="n1", type="Факт", title="Помещение", body="Есть одна дверь.")
MAP = dict(question="Куда установить отопитель?", mode="Целевое",
           nodes=[CARD], edges=[])


def fake_ai(answer):
    def chat(model, messages, **kwargs):
        assert kwargs["schema"]["properties"]["action"]["enum"] == ["ask", "finish"]
        assert "ОБЯЗАТЕЛЬНО объясни причину" in messages[0]["content"]
        return {"content": json.dumps(answer, ensure_ascii=False)}
    return SimpleNamespace(
        settings=lambda: dict(model="test", numCtx=8192, keepAlive="5m"),
        _require=lambda: None, client=lambda: SimpleNamespace(chat=chat))


class GuidedNextStepTest(unittest.TestCase):
    def test_clarification_with_proposed_card(self):
        d = dict(action="ask", explanation="Неизвестно расстояние до горючей отделки.",
                 cardType="Наблюдение", title="Расстояние до отделки",
                 question="Каково измеренное расстояние?",
                 linkSourceId="n1", linkType="Рассматривает")
        self.assertEqual(suggest_next_step(fake_ai(d), MAP), d)

    def test_stop_must_explain(self):
        d = dict(action="finish", explanation="Данных пока недостаточно, а уточнения без замеров бесполезны. Следующий шаг — измерить расстояние.",
                 cardType="", title="", question="", linkSourceId="", linkType="")
        response = suggest_next_step(fake_ai(d), MAP)
        self.assertEqual(response["action"], "finish")
        self.assertIn(d["explanation"], response["explanation"])
        with self.assertRaises(OllamaError):
            suggest_next_step(fake_ai(dict(d, explanation="")), MAP)

    def test_hallucinated_link_is_not_applied(self):
        d = dict(action="ask", explanation="Нужно уточнение", cardType="Факт",
                 title="Замер", question="Какое расстояние?",
                 linkSourceId="missing", linkType="Основано на")
        self.assertEqual(suggest_next_step(fake_ai(d), MAP)["linkSourceId"], "")
        self.assertEqual(d["linkSourceId"], "missing")

    def test_no_question_and_invalid_edges_are_rejected(self):
        with self.assertRaises(ValueError):
            suggest_next_step(fake_ai({}), dict(MAP, question=""))
        with self.assertRaises(ValueError):
            suggest_next_step(fake_ai({}), dict(MAP, edges=[{
                "source":"n1", "target":"missing", "type":"Основано на", "context":""}]))


    def test_repeat_answered_question_triggers_new_question(self):
        original = "Какое расстояние рекомендуется между дизельным отопителем и выхлопной трубой?"
        answered = dict(id="n2", type="Факт", title="Расстояние",
                        body="Вопрос ИИ: " + original + "\nОтвет пользователя: Это расстояние не задаётся.")
        snapshot = dict(MAP, nodes=[CARD, answered])
        repeated = dict(action="ask", explanation="Нужно расстояние", cardType="Факт",
                        title="Расстояние", question=original,
                        linkSourceId="", linkType="")
        different = dict(repeated, question="Как организован вывод выхлопных газов наружу?",
                         title="Отвод выхлопа", explanation="Нужно проверить трассу.")
        answers = iter([repeated, different])
        calls = []
        def chat(model, messages, **kwargs):
            calls.append(messages)
            return {"content": json.dumps(next(answers), ensure_ascii=False)}
        ai = fake_ai(repeated)
        ai.client = lambda: SimpleNamespace(chat=chat)
        result = suggest_next_step(ai, snapshot)
        self.assertEqual(result["question"], different["question"])
        self.assertEqual(len(calls), 2)
        self.assertIn("УЖЕ задавался", calls[1][-1]["content"])

    def test_repeated_answered_question_stops_with_explanation(self):
        original = "Какое расстояние рекомендуется между дизельным отопителем и выхлопной трубой?"
        snapshot = dict(MAP, nodes=[CARD, dict(id="n2", type="Факт", title="Уточнение",
                   body="Вопрос ИИ: " + original + "\nОтвет пользователя: Не задаётся.")])
        repeated = dict(action="ask", explanation="Нужен размер", cardType="Факт",
                        title="Размер", question=original, linkSourceId="", linkType="")
        result = suggest_next_step(fake_ai(repeated), snapshot)
        self.assertEqual(result["action"], "finish")
        self.assertIn("сохранён", result["explanation"])

    def test_answer_without_recorded_question_does_not_trigger_false_repeat(self):
        d = dict(action="ask", explanation="Требуется уточнение", cardType="Факт",
                 title="Отвод", question="Как выполнен выхлоп?", linkSourceId="", linkType="")
        snapshot = dict(MAP, nodes=[CARD, dict(id="n2", type="Факт",
                   title="Похожий вопрос", body="Ответ пользователя: нет данных")])
        self.assertEqual(suggest_next_step(fake_ai(d), snapshot)["action"], "ask")


    def test_invalid_reply_is_retried_with_format_instruction(self):
        valid = dict(action="finish", explanation="Без новых сведений нельзя сделать надёжный вывод; нужно сверить инструкцию.",
                     cardType="", title="", question="", linkSourceId="", linkType="")
        responses = iter(['{"action":', json.dumps(valid, ensure_ascii=False)])
        calls = []
        def chat(model, messages, **kwargs):
            calls.append(list(messages))
            return {"content": next(responses)}
        ai = fake_ai(valid)
        ai.client = lambda: SimpleNamespace(chat=chat)
        result = suggest_next_step(ai, MAP)
        self.assertEqual(result["action"], "finish")
        self.assertEqual(len(calls), 2)
        self.assertIn("нельзя обработать", calls[1][-1]["content"])

    def test_permanently_invalid_reply_has_diagnostic_error(self):
        ai = fake_ai({})
        with self.assertRaisesRegex(OllamaError, "трижды"):
            suggest_next_step(ai, MAP)


    def test_does_not_ask_for_heater_power_as_an_input(self):
        from lifegraph.ai.reasoning_next_step import _invalid_user_question
        q = "Какой должна быть мощность отопителя?"
        self.assertIn("расчётного", _invalid_user_question(q, MAP["question"], []))

    def test_does_not_ask_user_to_choose_heater_location(self):
        from lifegraph.ai.reasoning_next_step import _invalid_user_question
        q = "Какое расположение отопителя в мастерской обеспечит наиболее равномерное отопление и безопасное отведение выхлопных газов?"
        self.assertIn("перекладывать", _invalid_user_question(q, MAP["question"], []))

    def test_rejected_question_remains_blocked_without_graph_card(self):
        from lifegraph.ai.reasoning_next_step import _invalid_user_question
        q = "Нужен ли источник тепла у входа?"
        rejected = [{"question": q, "reason": "Вопрос не помогает выбрать место"}]
        self.assertIn("отклонён", _invalid_user_question(q, MAP["question"], rejected))

    def test_bad_question_is_replaced_with_observable_input(self):
        old = dict(action="ask", explanation="Нужна мощность", cardType="Факт",
                   title="Мощность", question="Какой должна быть мощность отопителя?",
                   linkSourceId="", linkType="")
        new = dict(old, explanation="Нужно знать геометрию", title="Размер помещения",
                   question="Каковы длина, ширина и высота помещения?")
        outputs = iter([old, new])
        ai = fake_ai(old)
        ai.client = lambda: SimpleNamespace(chat=lambda *args, **kwargs: {
            "content": json.dumps(next(outputs), ensure_ascii=False)
        })
        result = suggest_next_step(ai, MAP)
        self.assertEqual(result["question"], new["question"])


    def test_ungrounded_central_placement_is_not_presented_as_solution(self):
        unsupported = dict(action="finish", explanation=(
            "Информация позволяет сделать обоснованный вывод: наиболее подходящее место "
            "для установки дизельного отопителя — центральная часть помещения, "
            "рядом не должно быть окна или двери. Дальнейший шаг — установка."),
            cardType="", title="", question="", linkSourceId="", linkType="")
        result = suggest_next_step(fake_ai(unsupported), MAP)
        self.assertEqual(result["action"], "finish")
        self.assertIn("без достаточных оснований", result["explanation"])
        self.assertNotIn("наиболее подходящее", result["explanation"])

    def test_question_stop_is_not_claim_of_solved_problem(self):
        d = dict(action="finish", explanation="Нужных измерений пока нет. Следующий шаг — получить план помещения.",
                 cardType="", title="", question="", linkSourceId="", linkType="")
        result = suggest_next_step(fake_ai(d), MAP)
        self.assertIn("не подтверждает правильность решения", result["explanation"])
        self.assertIn("Нужных измерений", result["explanation"])

    def test_unsupported_finish_can_be_replaced_by_real_input_question(self):
        old = dict(action="finish", explanation="Наиболее подходящее место — центральная часть помещения.",
                   cardType="", title="", question="", linkSourceId="", linkType="")
        updated = dict(action="ask", explanation="Нужно понять, какие места доступны",
                       cardType="Наблюдение", title="Свободные зоны", question="Какие зоны помещения доступны для монтажа?",
                       linkSourceId="", linkType="")
        answers = iter([old, updated])
        ai = fake_ai(old)
        ai.client = lambda: SimpleNamespace(chat=lambda *args, **kwargs: {
            "content": json.dumps(next(answers), ensure_ascii=False)
        })
        response = suggest_next_step(ai, MAP)
        self.assertEqual(response["action"], "ask")
        self.assertEqual(response["question"], updated["question"])


    def test_exhaust_pipe_location_is_a_design_question_not_user_input(self):
        from lifegraph.ai.reasoning_next_step import _invalid_user_question
        q = "Где лучше расположить выхлопную трубу для дизельного отопителя в мастерской?"
        self.assertIn("перекладывать", _invalid_user_question(q, MAP["question"], []))
        self.assertIn("перекладывать", _invalid_user_question(
            "Как оптимально разместить отопитель?", MAP["question"], []))
        self.assertEqual(_invalid_user_question(
            "Какие размеры у мастерской?", MAP["question"], []), "")

    def test_unverified_zero_wall_clearance_is_not_safety_conclusion(self):
        from lifegraph.ai.reasoning_next_step import _unverified_safety_claim
        message = ("Информация позволяет сделать обоснованный вывод, что дизельный "
                   "отопитель можно установить вплотную к стенам.")
        self.assertIn("инструкции", _unverified_safety_claim(message, MAP["question"]))
        result = dict(action="finish", explanation=message, cardType="", title="",
                      question="", linkSourceId="", linkType="")
        response = suggest_next_step(fake_ai(result), MAP)
        self.assertNotIn("можно установить вплотную", response["explanation"])
        self.assertIn("не готовое решение", response["explanation"])

    def test_heater_reference_manual_remains_unknown_not_made_up(self):
        from lifegraph.ai.reasoning_next_step import _unverified_safety_claim
        message = ("Для проверки безопасности установки необходима инструкция "
                   "конкретного отопителя; зазор до стены не подтверждён.")
        self.assertEqual(_unverified_safety_claim(message, MAP["question"]), "")


    def test_dialogue_answer_blocks_repeated_question_without_card(self):
        q = "Как выполняется отвод продуктов сгорания?"
        data = dict(MAP, dialogue=[dict(question=q, answer="Через стену",
                                       outcome="dialogue")])
        repeated = dict(action="ask", explanation="Уточните отвод", cardType="Наблюдение",
                        title="Отвод", question=q, linkSourceId="", linkType="")
        result = suggest_next_step(fake_ai(repeated), data)
        self.assertEqual(result["action"], "finish")
        self.assertIn("сохранён", result["explanation"])

    def test_question_type_is_not_valid_for_semantic_card_proposal(self):
        proposal = dict(action="ask", explanation="Сбор данных", cardType="Вопрос",
                        title="Новый вопрос", question="Какая высота помещения?",
                        linkSourceId="", linkType="")
        with self.assertRaises(OllamaError):
            suggest_next_step(fake_ai(proposal), MAP)

    def test_question_history_is_not_mistaken_for_safety_evidence(self):
        data = dict(MAP, dialogue=[dict(question="Можно ли установить вплотную?",
                                       answer="Я считаю, что можно", outcome="dialogue")])
        unsupported = dict(action="finish", explanation=(
            "Данных достаточно: дизельный отопитель можно установить вплотную к стене."),
            cardType="", title="", question="", linkSourceId="", linkType="")
        response = suggest_next_step(fake_ai(unsupported), data)
        self.assertNotIn("можно установить вплотную", response["explanation"])
        self.assertIn("не готовое решение", response["explanation"])

    def test_integrated_exhaust_pipe_answer_prevents_false_spacing_gap(self):
        from lifegraph.ai.reasoning_next_step import _unsupported_pipe_spacing
        question = "Какое минимальное расстояние должно быть между дизельным отопителем и выхлопной трубой для обеспечения безопасности?"
        answer = "Выхлопная труба выходит из отопителя"
        explanation = ("Без данных о минимальном безопасном расстоянии между "
                       "отопителем и выхлопной трубой невозможно определить место монтажа.")
        dialogue = [dict(question=question, answer=answer, outcome="dialogue")]
        self.assertIn("уже пояснил", _unsupported_pipe_spacing(explanation, dialogue, []))
        self.assertEqual(_unsupported_pipe_spacing(
            "Нужно проверить инструкцию по монтажу конкретного отопителя.",
            dialogue, []), "")

    def test_integrated_exhaust_pipe_guard_retries_stop_explanation(self):
        question = "Какое минимальное расстояние должно быть между дизельным отопителем и выхлопной трубой?"
        data = dict(MAP, dialogue=[dict(question=question,
                         answer="Выхлопная труба выходит из отопителя", outcome="dialogue")])
        bad = dict(action="finish", explanation=(
            "Без данных о минимальном расстоянии между отопителем и выхлопной трубой "
            "невозможно определить место установки."),
            cardType="", title="", question="", linkSourceId="", linkType="")
        good = dict(bad, explanation="Нужно сверить инструкцию к конкретной модели.")
        answers = iter([bad, good])
        ai = fake_ai(bad)
        ai.client = lambda: SimpleNamespace(chat=lambda *args, **kwargs: {
            "content": json.dumps(next(answers), ensure_ascii=False)})
        result = suggest_next_step(ai, data)
        self.assertNotIn("минимальном расстоянии между", result["explanation"])
        self.assertIn("сверить инструкцию", result["explanation"])


    def test_workflow_moves_from_questions_to_alternatives(self):
        from lifegraph.ai.reasoning_state import assess_reasoning_state
        data = dict(MAP, nodes=[
            CARD, dict(id="n2", type="Наблюдение", title="Дверь",
                       body="Дверь на длинной стене")],
            dialogue=[
                dict(question="Есть ли план?", answer="Да", outcome="dialogue"),
                dict(question="Есть отверстие?", answer="Пока нет", outcome="dialogue")])
        stage = assess_reasoning_state(data)
        self.assertEqual(stage["phase"], "explore")
        ai = fake_ai({})
        ai.settings = lambda: (_ for _ in ()).throw(AssertionError(
            "LLM must not be called to select a workflow stage"))
        result = suggest_next_step(ai, data)
        self.assertEqual(result["action"], "explore")
        self.assertIn("варианты", result["explanation"])
        self.assertFalse(result["workflow"]["verified"])

    def test_workflow_uses_comparison_with_two_alternatives(self):
        from lifegraph.ai.reasoning_state import assess_reasoning_state
        data = dict(MAP, nodes=[
            CARD,
            dict(id="n2", type="Альтернатива", title="Вариант А", body=""),
            dict(id="n3", type="Альтернатива", title="Вариант Б", body="")])
        self.assertEqual(assess_reasoning_state(data)["phase"], "compare")
        self.assertEqual(suggest_next_step(fake_ai({}), data)["action"], "compare")

    def test_workflow_does_not_require_alternatives_for_research(self):
        from lifegraph.ai.reasoning_state import assess_reasoning_state
        data = dict(MAP, mode="Исследовательское", nodes=[
            CARD, dict(id="n2", type="Гипотеза", title="Причина А", body="А"),
            dict(id="n3", type="Гипотеза", title="Причина Б", body="Б")])
        self.assertEqual(assess_reasoning_state(data)["phase"], "evaluate")
        self.assertEqual(suggest_next_step(fake_ai({}), data)["action"], "evaluate")

    def test_workflow_does_not_short_circuit_sparse_map(self):
        from lifegraph.ai.reasoning_state import assess_reasoning_state
        self.assertEqual(assess_reasoning_state(MAP)["phase"], "collect")
        proposal = dict(action="ask", explanation="Неизвестна высота.",
                        cardType="Наблюдение", title="Высота помещения",
                        question="Какова высота помещения?", linkSourceId="",
                        linkType="")
        self.assertEqual(suggest_next_step(fake_ai(proposal), MAP)["action"], "ask")

    def test_workflow_no_structural_proof_of_correctness(self):
        from lifegraph.ai.reasoning_state import assess_reasoning_state
        data = dict(MAP, nodes=[
            CARD, dict(id="n2", type="Альтернатива", title="А", body=""),
            dict(id="n3", type="Альтернатива", title="Б", body="")])
        self.assertFalse(assess_reasoning_state(data)["verified"])


if __name__ == "__main__":
    unittest.main()
