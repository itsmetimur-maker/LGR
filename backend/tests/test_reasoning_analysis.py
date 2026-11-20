import json
import sys
from pathlib import Path
from types import SimpleNamespace

import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifegraph.ai.reasoning_analysis import analyze_map
from lifegraph.ai.ollama import OllamaError


class ReasoningAnalysisTest(unittest.TestCase):
    def test_reasoning_uses_only_current_card_snapshot(self):
        card = dict(id="n1", type="Наблюдение", title="Пример", body="Один эпизод")
        snapshot = dict(title="Проверка", question="Что известно?", mode="", status="", result="", nodes=[card], edges=[])
        output = {key: dict(text="Есть одно наблюдение.", cards=["n1"]) for key in ("question", "basis", "gap", "next")}

        def chat(model, messages, **kwargs):
            assert json.loads(messages[-1]["content"]) == snapshot
            self.assertIn("summary", kwargs["schema"]["required"])
            return {"content": json.dumps(dict(output, summary="Запишите, повторится ли случай."))}

        ai = SimpleNamespace(settings=lambda: dict(model="test", numCtx=8192, keepAlive="5m"),
                             _require=lambda: None, client=lambda: SimpleNamespace(chat=chat))
        response = analyze_map(ai, snapshot)
        self.assertEqual(response["analysis"], output)
        self.assertEqual(response["summary"], "Запишите, повторится ли случай.")
        output["basis"]["cards"] = ["unknown"]
        with self.assertRaises(OllamaError):
            analyze_map(ai, snapshot)
        with self.assertRaises(ValueError):
            analyze_map(ai, dict(snapshot, edges=[dict(source="n1", target="n2", type="tests", context="")]))

    def test_missing_criterion_is_retried_and_source_is_kept(self):
        nodes = [dict(id="n1", type="Альтернатива", title="Вариант", body=""),
                 dict(id="n2", type="Критерий", title="Доступность", body="Можно подойти")]
        snapshot = dict(title="Выбор", question="Как выбрать?", mode="", status="", result="",
                        nodes=nodes, edges=[])
        calls = []

        def chat(model, messages, **kwargs):
            calls.append(messages)
            result = {k: dict(text="Описание.", cards=["n1"]) for k in ("question", "basis", "gap", "next")}
            return {"content": json.dumps(result)}

        ai = SimpleNamespace(settings=lambda: dict(model="test", numCtx=8192, keepAlive="5m"),
                             _require=lambda: None, client=lambda: SimpleNamespace(chat=chat))
        part = analyze_map(ai, snapshot)["analysis"]["question"]
        self.assertEqual(len(calls), 2)
        self.assertIn("question:", calls[1][-1]["content"])
        self.assertIn("warning", part)
        self.assertEqual(part["evidence"], ["Критерий: Доступность — Можно подойти"])

    def test_comparison_repairs_echo_and_flags_unfounded_timing(self):
        from lifegraph.ai.reasoning_analysis import _ground_comparison
        cards = [dict(id=f"n{i}", type=kind, title=title, body="") for i, (kind, title) in enumerate([
            ("Альтернатива", "Первое место"), ("Альтернатива", "Второе место"),
            ("Критерий", "Удобный проход"), ("Наблюдение", "Один эпизод")])]
        question = "Что выбрать?"
        result = {"question": dict(text=question, cards=["n3"]),
                  "gap": dict(text="Мало данных", cards=[]),
                  "next": dict(text="Измерить время подхода", cards=["n2"])}
        issues = []
        _ground_comparison(result, cards, question, issues)
        self.assertEqual(result["question"]["cards"], ["n0", "n1", "n2"])
        self.assertIn("Удобный проход", result["question"]["text"])
        self.assertEqual([i.split(":")[0] for i in issues], ["gap", "next"])
        cards[2]["body"] = "Время доступа в секундах"
        result["gap"]["cards"] = ["n3"]
        issues = []
        _ground_comparison(result, cards, question, issues)
        self.assertEqual(issues, [])

    def test_paired_research_builds_a_new_series_and_rejects_invented_conditions(self):
        hypotheses = [dict(id="h1", type="Гипотеза", title="Бумага", body=""),
                      dict(id="h2", type="Гипотеза", title="Направляющая", body="")]
        observations = [dict(id="o1", type="Наблюдение", title="4 из 10 с перекосом",
                             body="Один принтер, тот же лоток и документ. Пачка А, направляющая в исходном положении."),
                        dict(id="o2", type="Наблюдение", title="Все 10 прошли ровно",
                             body="Печатали тот же документ. Перед серией поставили пачку Б и поправили боковую направляющую.")]
        links = [dict(source=h["id"], target=o["id"], type="Основано на", context="Общее основание.")
                 for h in hypotheses for o in observations]
        data = dict(title="Печать", question="Как различить версии?", mode="Исследовательское",
                    status="", result="", nodes=hypotheses + observations, edges=links)
        design = dict(crossable=True, measure="число листов с перекосом из 10", o1h1="Пачка А",
                      o1h2="направляющая в исходном положении", o2h1="Перед серией поставили пачку Б",
                      o2h2="поправили боковую направляющую")

        expected_conditions = {key: design[key] for key in ("o1h1", "o1h2", "o2h1", "o2h2")}

        def chat(model, messages, **kwargs):
            fields = kwargs["schema"]["properties"]["design"]["properties"]
            for key, phrase in expected_conditions.items():
                self.assertIn(phrase, fields[key]["enum"])
            self.assertNotIn(expected_conditions["o2h2"], fields["o1h2"]["enum"])
            self.assertFalse(kwargs["think"])
            self.assertIn("design", kwargs["schema"]["required"])
            out = {k: dict(text="Повторить две прежние серии.", cards=[]) for k in ("question", "basis", "gap", "next")}
            return {"content": json.dumps(dict(out, design=design))}

        ai = SimpleNamespace(settings=lambda: dict(model="test", numCtx=8192, keepAlive="5m"),
                             _require=lambda: None, client=lambda: SimpleNamespace(chat=chat))
        result = analyze_map(ai, data)["analysis"]
        self.assertEqual(set(result["basis"]["cards"]), {"o1", "o2", "h1", "h2"})
        self.assertEqual(result["basis"]["evidence"], ["Комментарий к связи: Общее основание. (связей: 4)"])
        self.assertNotIn("warning", result["next"])
        self.assertIn("Пачка А", result["next"]["text"])
        self.assertIn("поправили боковую направляющую", result["next"]["text"])
        self.assertIn("из 10", result["next"]["text"])
        design["o1h1"] = "Пачка В"
        result = analyze_map(ai, data)["analysis"]
        self.assertIn("warning", result["next"])
        self.assertNotIn("Пачка В", result["next"]["text"])

        hypotheses[0]["title"] = "Причина в пачке бумаги"
        hypotheses[1]["title"] = "Причина в положении направляющей"
        design.update(o1h1="", o1h2="", o2h1="", o2h2="", measure="")
        part = analyze_map(ai, data)["analysis"]["next"]
        self.assertNotIn("warning", part)
        self.assertIn("Пачка А", part["text"])
        self.assertIn("поправили боковую направляющую", part["text"])
        self.assertIn("4 из 10 с перекосом", part["text"])
        self.assertEqual(set(part["cards"]), {"o1", "o2", "h1", "h2"})

        observations[0]["body"] += " Проверяли ещё одну пачку."
        self.assertIn("warning", analyze_map(ai, data)["analysis"]["next"])

    def test_missing_factor_overrides_claim_that_both_changed(self):
        nodes = [dict(id=str(i), type=kind, title=title, body=body)
                 for i, (kind, title, body) in enumerate([
                     ("Гипотеза", "Причина в пачке бумаги", ""),
                     ("Гипотеза", "Причина в положении направляющей", ""),
                     ("Наблюдение", "Первая серия: 4 листа из 10 пошли с перекосом",
                      "Один принтер, тот же лоток и документ. Пачка А, направляющая в исходном положении."),
                     ("Наблюдение", "Вторая серия: все 10 листов прошли ровно",
                      "Печатали тот же документ. Перед серией поставили пачку Б.")])]
        edges = [dict(source=h["id"], target=o["id"], type="Основано на", context="")
                 for h in nodes[:2] for o in nodes[2:]]
        snapshot = dict(title="Проверка", question="Как различить версии?", mode="research",
                        status="", result="", nodes=nodes, edges=edges)
        for crossable in (True, False):
            def chat(model, messages, **kwargs):
                out = {k: dict(text="Оба фактора изменились.", cards=[])
                       for k in ("question", "basis", "gap", "next")}
                out["summary"] = "Переставьте направляющую."
                out["design"] = dict(crossable=crossable, o1h1="Пачка А", o1h2="направляющая в исходном положении",
                                     o2h1="Перед серией поставили пачку Б", o2h2="Печатали тот же документ",
                                     measure="число листов с перекосом")
                return {"content": json.dumps(out)}

            ai = SimpleNamespace(settings=lambda: dict(model="test", numCtx=8192, keepAlive="5m"),
                                 _require=lambda: None, client=lambda: SimpleNamespace(chat=chat))
            response = analyze_map(ai, snapshot)
            result = response["analysis"]
            self.assertEqual(response["action"], "answer")
            self.assertEqual(response["target"], nodes[3]["id"])
            self.assertEqual(response["summary"], result["next"]["text"])
            self.assertIn("пачку Б", result["gap"]["text"])
            self.assertIn("направляющая в исходном положении", result["gap"]["text"])
            self.assertEqual(result["next"]["text"], "Во второй серии направляющая оставалась "
                             "в исходном положении? Если её переставили, то в какое положение?")
            for section in ("gap", "next"):
                self.assertTrue(result[section]["text"].startswith("Во второй серии"))
                self.assertNotIn("Оба фактора изменились", result[section]["text"])
                self.assertNotIn("warning", result[section])

        nodes[2]["body"] = "Пачка А."
        nodes[3]["body"] += " Направляющая после регулировки."
        result = analyze_map(ai, snapshot)["analysis"]
        for section in ("gap", "next"):
            self.assertTrue(result[section]["text"].startswith("В первой серии"))
            self.assertIn("Направляющая после регулировки", result[section]["text"])

    def test_answer_round_finishes_with_observation_in_context(self):
        card = dict(id="n1", type="Наблюдение", title="Вторая серия",
                    body="Уточнение разбора: Что сделали?\nОтвет пользователя: Не помню.")
        snapshot = dict(title="Принтер", question="Что делать?", mode="research", status="",
                        result="", nodes=[card], edges=[], conclude=True)
        def chat(model, messages, **kwargs):
            self.assertEqual(json.loads(messages[-1]["content"])["nodes"], [card])
            self.assertNotIn("action", kwargs["schema"]["required"])
            out = {k: dict(text="Данных недостаточно.", cards=["n1"])
                   for k in ("question", "basis", "gap", "next")}
            return {"content": json.dumps(dict(out, summary="Причину пока установить нельзя."))}

        ai = SimpleNamespace(settings=lambda: dict(model="test", numCtx=8192, keepAlive="5m"),
                             _require=lambda: None, client=lambda: SimpleNamespace(chat=chat))
        response = analyze_map(ai, snapshot)
        self.assertEqual(response["action"], "finish")
        self.assertEqual(response["summary"], "Причину пока установить нельзя.")

    def test_decisive_goal_does_not_ask_to_repeat_known_measurement(self):
        nodes = [dict(id=k, type=t, title=n, body=b) for k,t,n,b in [
            ("block","Альтернатива","Пройти вокруг квартала","Обычно занимает 12 минут."),
            ("pond","Альтернатива","Дойти до пруда","Туда и обратно 25 минут."),
            ("limit","Критерий","Успеть к концу обеда","Есть 20 минут.")]]
        snapshot = dict(title="Обед", question="Куда пойти?", mode="Целевое", status="",
                        result="", nodes=nodes, edges=[])
        def chat(model, messages, **kwargs):
            self.assertEqual(kwargs["schema"]["properties"]["choice"]["enum"], ["", "block", "pond"])
            out = {k: dict(text="Проверьте повторяемость.", cards=["block","pond","limit"])
                   for k in ("question","basis","gap","next")}
            return {"content": json.dumps(dict(out, choice="block", action="observe",
                                               summary="Пройдите вокруг квартала. Останется около 8 минут."))}
        ai = SimpleNamespace(settings=lambda: dict(model="test", numCtx=8192, keepAlive="5m"),
                             _require=lambda: None, client=lambda: SimpleNamespace(chat=chat))
        response = analyze_map(ai, snapshot)
        self.assertEqual(response["action"], "finish")
        self.assertIn("достаточно", response["analysis"]["gap"]["text"])
        self.assertIn("вокруг квартала", response["analysis"]["next"]["text"])
        self.assertNotIn("Проверьте", response["analysis"]["next"]["text"])

    def test_unknown_preferred_option_prompts_before_accepting_fallback(self):
        nodes = [dict(id=k, type=t, title=n, body=b) for k,t,n,b in [
            ("window","Альтернатива","Столик у окна","Здесь мне удобнее."),
            ("door","Альтернатива","Столик у двери","Рядом есть розетка."),
            ("power","Критерий","Можно подключить ноутбук","Нужна свободная розетка в пределах шнура.")]]
        snapshot = dict(title="Кафе", question="Хочу к окну, если можно подключить ноутбук. Где сесть?",
                        mode="goal", status="", result="", nodes=nodes, edges=[])
        def chat(model, messages, **kwargs):
            out = {k: dict(text="Сядьте у двери.", cards=[]) for k in ("question","basis","gap","next")}
            return {"content": json.dumps(dict(out, choice="door", unconfirmedPreference="window",
                                               action="finish", summary="Сядьте у двери."))}
        ai = SimpleNamespace(settings=lambda: dict(model="test", numCtx=8192, keepAlive="5m"),
                             _require=lambda: None, client=lambda: SimpleNamespace(chat=chat))
        response = analyze_map(ai, snapshot)
        self.assertEqual(response["action"], "answer")
        self.assertIn("Столик у окна", response["summary"])
        self.assertIn("розетка", response["summary"])
        self.assertNotIn("двери", response["summary"])

        answer = "Да, у окна есть свободная розетка, шнур достаёт"
        nodes.append(dict(id="reply", type="Наблюдение", title=answer,
                          body=f'Уточнение разбора: {response["summary"]}\nОтвет пользователя: {answer}'))
        def final_chat(model, messages, **kwargs):
            self.assertIn("answerStatus", kwargs["schema"]["required"])
            out = {k: dict(text="Проверьте розетку у двери.", cards=[])
                   for k in ("question", "basis", "gap", "next")}
            return {"content": json.dumps(dict(out, choice="door", unconfirmedPreference="",
                                               answerStatus="confirmed", summary="Сравните ещё раз."))}
        ai.client = lambda: SimpleNamespace(chat=final_chat)
        for conclude in (True, False):
            response = analyze_map(ai, dict(snapshot, conclude=conclude))
            self.assertEqual(response["action"], "finish")
            self.assertIn("Столик у окна", response["summary"])
            self.assertEqual(response["analysis"]["basis"]["text"], answer)
