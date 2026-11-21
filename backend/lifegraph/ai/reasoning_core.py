"""Read-only semantic adapter for legacy LGR reasoning maps.

Cards contain reported text, not certified truths. Method selection is explicit
or provisional; no domain-specific keyword matching or LLM inference.
"""
from collections import Counter

TASK_KINDS = ("auto", "decision", "planning", "investigation", "diagnosis")
SOURCE_TYPES = ("Факт", "Наблюдение", "Критерий", "Доказательство")
CANDIDATE_TYPES = ("Альтернатива", "Гипотеза")


def build_reasoning_case(data):
    if not isinstance(data, dict):
        raise ValueError("Ожидается объект рассуждения.")
    question = data.get("question")
    if not isinstance(question, str) or not question.strip() or len(question) > 12000:
        raise ValueError("Укажите исходный вопрос задачи.")
    nodes = data.get("nodes", [])
    edges = data.get("edges", [])
    dialogue = data.get("dialogue", [])
    if any(not isinstance(v, list) for v in (nodes, edges, dialogue)):
        raise ValueError("Некорректная структура карты.")
    if len(nodes) > 300 or len(edges) > 1000 or len(dialogue) > 300:
        raise ValueError("Карта слишком велика.")
    chosen = data.get("taskKind", "auto")
    if chosen not in TASK_KINDS:
        raise ValueError("Неизвестный метод рассуждения.")
    task_scope = data.get("taskScope", "auto")
    if task_scope not in ("auto", "actual", "task_model"):
        raise ValueError("Неизвестная область применимости задачи.")
    node_ids = set()
    source_list, claims, constraints, candidates = [], [], [], []
    for n in nodes:
        if not isinstance(n, dict) or any(not isinstance(n.get(k), str)
                                          for k in ("id", "type", "title", "body")):
            raise ValueError("Некорректная карточка.")
        if not n["id"] or n["id"] in node_ids:
            raise ValueError("Повторяющиеся или пустые идентификаторы карточек.")
        node_ids.add(n["id"])
        # The card's existence is established; its content is merely reported.
        claims.append({
            "id": n["id"], "text": n["title"] + (": " + n["body"] if n["body"] else ""),
            "cardType": n["type"], "scope": "unclassified",
            "role": "card_content", "status": "reported", "sourceRefs": [n["id"]],
        })
        if n["type"] in SOURCE_TYPES:
            source_list.append({
                "id": n["id"], "origin": "card", "cardType": n["type"],
                "title": n["title"], "excerpt": n["body"], "verifiedInWorld": False,
            })
        if n["type"] == "Критерий":
            constraints.append({
                "id": n["id"], "statement": n["title"],
                "strength": "unclassified", "authority": "unverified",
                "scope": "unclassified", "sourceRefs": [n["id"]],
            })
        if n["type"] in CANDIDATE_TYPES:
            candidates.append({"id": n["id"], "kind": n["type"],
                               "description": n["title"], "verified": False})
    dialogue_ids = set()
    for d in dialogue:
        if not isinstance(d, dict) or not isinstance(d.get("question"), str) or not isinstance(d.get("answer", ""), str):
            raise ValueError("Некорректная история уточнений.")
        sid = d.get("id")
        if sid is not None and (not isinstance(sid, str) or not sid or sid in dialogue_ids or sid in node_ids):
            raise ValueError("Некорректный идентификатор ответа.")
        if sid:
            dialogue_ids.add(sid)
            source_list.append({
                "id": sid, "origin": "user_answer", "cardType": "",
                "title": d["question"], "excerpt": d.get("answer", ""),
                "verifiedInWorld": False,
            })
    relations = []
    for e in edges:
        if not isinstance(e, dict) or not isinstance(e.get("source"), str) or not isinstance(e.get("target"), str):
            raise ValueError("Некорректная связь.")
        if e["source"] not in node_ids or e["target"] not in node_ids:
            raise ValueError("Связь указывает на отсутствующую карточку.")
        relations.append({
            "source": e["source"], "target": e["target"],
            "relation": str(e.get("type", "")),
            "verified": False,
        })
    counts = Counter(n["type"] for n in nodes)
    if chosen != "auto":
        method = chosen
        method_reason = "Способ рассуждения выбран пользователем."
        method_status = "user_selected"
    elif data.get("formalPlan") is not None:
        method = "planning"
        method_reason = "В карте имеется явная формальная модель действий; проверьте её перед запуском."
        method_status = "provisional"
    elif data.get("mode") in ("research", "Исследовательское"):
        method = "investigation"
        method_reason = "Исследовательский режим предполагает проверку гипотез."
        method_status = "provisional"
    elif counts["Альтернатива"] >= 2:
        method = "decision"
        method_reason = "Есть несколько вариантов выбора; метод определён предварительно."
        method_status = "provisional"
    else:
        method = "undetermined"
        method_reason = "По одним карточкам нельзя надёжно установить способ решения. Выберите его вручную."
        method_status = "needs_review"
    ready = method == "planning" and isinstance(data.get("formalPlan"), dict)
    return {
        "task": {"question": question.strip(), "method": method,
                 "methodStatus": method_status, "methodReason": method_reason,
                 "scope": task_scope, "goal": "resolve_question"},
        "counts": {"cards": len(nodes), "edges": len(edges), "answers": len(dialogue),
                   "candidates": len(candidates), "constraints": len(constraints)},
        "claims": claims, "sources": source_list, "constraints": constraints,
        "candidates": candidates, "relations": relations,
        "formalPlanningReady": ready,
        "formalModel": {
            "scope": "task_model" if data.get("formalPlan") is not None else "not_declared",
            "status": ("user_defined_premises" if ready else
                       "pending_explicit_selection" if data.get("formalPlan") is not None else "absent"),
            "verifiedInWorld": False,
            "validated": False,  # validation happens in the deterministic solver
        },
        "warnings": [
            "Тип карточки «Факт» и слова пользователя не подтверждают техническую достоверность.",
            "Смысловые связи карты не считаются доказанными автоматически.",
        ],
        "mapChanged": False,
    }
