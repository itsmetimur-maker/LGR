"""Deterministic reasoning workflow state, independent of AI and task domain.

This is a conservative workflow hint, NOT a proof that the input is complete.
The state never silently changes user cards or treats an answer as verified evidence.
"""
from collections import Counter


def assess_reasoning_state(data):
    """Classify the next meaningful operation in a reasoning map.

    Phase names are stable API values. They describe workflow progression,
    not technical correctness or the readiness of a final decision.
    """
    if data.get("taskKind") == "diagnosis":
        return {
            "phase": "inspect_structure",
            "reason": ("Выбран поиск причин. Специальный причинный решатель пока не подключён; "
                       "проверьте структуру утверждений и их источников, не запускайте сравнение альтернатив автоматически."),
            "stats": {}, "verified": False,
        }
    # Explicit choice takes precedence over card-count heuristics.
    # A formal plan is not evidence that a real-world statement is true.
    if data.get("taskKind") == "planning":
        formal = isinstance(data.get("formalPlan"), dict)
        return {
            "phase": "solve" if formal else "formalize",
            "reason": ("Правила планирования заданы. Можно выполнить детерминированный поиск."
                       if formal else "Нужно явно задать состояния, действия и ограничения."),
            "stats": {"answered": len([d for d in data.get("dialogue", [])
                                      if isinstance(d, dict) and d.get("answer")]),
                      "alternatives": len([n for n in data.get("nodes", [])
                                            if isinstance(n, dict) and n.get("type") == "Альтернатива"])},
            "verified": False,
        }
    if data.get("taskKind") == "auto" and isinstance(data.get("formalPlan"), dict):
        return {
            "phase": "formalize",
            "reason": "Есть формальная модель, но необходимо явно выбрать метод «Планирование».",
            "stats": {}, "verified": False,
        }
    nodes = data.get("nodes", [])
    dialogue = data.get("dialogue", [])
    mode = data.get("mode", "")
    counts = Counter(n.get("type") for n in nodes if isinstance(n, dict))
    answered = sum(
        bool(str(item.get("answer", "")).strip())
        for item in dialogue if isinstance(item, dict)
    )
    rejected = sum(
        item.get("outcome") == "rejected"
        for item in dialogue if isinstance(item, dict)
    )
    substantive = sum(counts.get(kind, 0) for kind in (
        "Факт", "Наблюдение", "Критерий", "Доказательство",
        "Гипотеза", "Аргумент", "Промежуточный вывод"
    ))
    alternatives = counts.get("Альтернатива", 0)
    hypotheses = counts.get("Гипотеза", 0)
    evidence = counts.get("Факт", 0) + counts.get("Наблюдение", 0) + counts.get("Доказательство", 0)
    is_research = data.get("taskKind") == "investigation" or (data.get("taskKind", "auto") == "auto" and mode in ("Исследовательское", "research"))
    if is_research:
        if hypotheses >= 2 and evidence:
            phase = "evaluate"
            reason = "Есть несколько гипотез и сведения для их проверки."
        elif substantive >= 1 or answered >= 2:
            phase = "explore"
            reason = "Пора сформулировать проверяемые гипотезы, а не продолжать опрос без плана."
        else:
            phase = "collect"
            reason = "Пока не хватает описания исходной ситуации для формирования гипотез."
    elif alternatives >= 2:
        phase = "compare"
        reason = "Есть несколько вариантов: следующий шаг — сопоставить их по критериям."
    elif alternatives == 1:
        phase = "explore"
        reason = "Зафиксирован один вариант; для выбора нужно рассмотреть альтернативы."
    elif substantive >= 2 and answered >= 2:
        phase = "explore"
        reason = ("Уже собраны сведения и несколько ответов; "
                  "следующий шаг — предложить варианты решения, а не повторять уточнения.")
    else:
        phase = "collect"
        reason = "Сначала нужно собрать доступные исходные условия и ограничения."
    return {
        "phase": phase,
        "reason": reason,
        "stats": {
            "answered": answered,
            "rejected": rejected,
            "substantiveCards": substantive,
            "alternatives": alternatives,
            "hypotheses": hypotheses,
        },
        "verified": False,
    }
