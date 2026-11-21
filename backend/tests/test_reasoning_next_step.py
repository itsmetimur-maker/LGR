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
        self.assertEqual(suggest_next_step(fake_ai(d), MAP), d)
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


if __name__ == "__main__":
    unittest.main()
