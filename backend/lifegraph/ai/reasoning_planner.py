"""Deterministic finite-state planning for LGR.

A general binary-actions BFS engine and one explicit compiler for paired
transfer puzzles. Neither derives rules from natural language nor uses an LLM.
Claims of validity/minimality are scoped strictly to the supplied task model.
"""
from collections import deque
from itertools import combinations

from .reasoning_core import build_reasoning_case

MAX_VARIABLES = 10
MAX_ACTIONS = 160
MAX_CONSTRAINTS = 120


def _names(values):
    return (isinstance(values, list) and 1 <= len(values) <= MAX_VARIABLES
            and all(isinstance(x, str) and 0 < len(x) <= 60 for x in values)
            and len(set(values)) == len(values))


def _bits(value, variables, complete=False):
    if not isinstance(value, dict) or (complete and set(value) != set(variables)):
        raise ValueError("Начальное и целевое состояния должны задавать каждую переменную.")
    if any(k not in variables or type(v) is not int or v not in (0, 1)
           for k, v in value.items()):
        raise ValueError("Состояния и правила используют только 0 или 1 и объявленные переменные.")
    return value


def compile_transfer(spec):
    """Compile a shared-operator transfer puzzle to generic binary actions."""
    if set(spec) - {"kind", "participants", "operator", "capacity", "unsafePairs", "initial", "goal"}:
        raise ValueError("Неизвестное правило модели перевозок; оно не будет проигнорировано.")
    participants = spec.get("participants")
    if not _names(participants) or len(participants) < 2:
        raise ValueError("Укажите 2–10 разных участников.")
    operator = spec.get("operator")
    if operator not in participants:
        raise ValueError("Укажите перевозчика среди участников.")
    capacity = spec.get("capacity", 1)
    if type(capacity) is not int or not 0 <= capacity <= min(3, len(participants)-1):
        raise ValueError("Вместимость должна быть числом от 0 до 3 (без перевозчика).")
    pairs = spec.get("unsafePairs", [])
    if not isinstance(pairs, list) or len(pairs) > MAX_CONSTRAINTS // 2:
        raise ValueError("Некорректные запрещённые пары.")
    forbidden = []
    for ix, pair in enumerate(pairs):
        if (not isinstance(pair, list) or len(pair) != 2
                or any(not isinstance(x, str) or x not in participants or x == operator for x in pair)
                or pair[0] == pair[1]):
            raise ValueError("Каждая опасная пара должна содержать двух разных участников, не перевозчика.")
        for side in (0, 1):
            forbidden.append({"id": "unsafe-" + str(ix) + "-" + str(side),
                              "when": {operator: 1-side, pair[0]: side, pair[1]: side}})
    initial = spec.get("initial", {x: 0 for x in participants})
    goal = spec.get("goal", {x: 1 for x in participants})
    actions = []
    cargo = [x for x in participants if x != operator]
    for side in (0, 1):
        for count in range(capacity + 1):
            for batch in combinations(cargo, count):
                requires = {operator: side, **{x: side for x in batch}}
                effects = {k: 1-side for k in requires}
                label = ("На правую сторону" if side == 0 else "На левую сторону")
                label += ": " + (", ".join(batch) if batch else "без груза")
                actions.append({
                    "id": "move-" + str(side) + "-" + ("-".join(batch) or "alone"),
                    "title": label, "requires": requires, "effects": effects,
                })
    if len(actions) > MAX_ACTIONS:
        raise ValueError("Слишком много допустимых шаблонов действий.")
    return {"kind": "binary_actions", "variables": participants,
            "initial": initial, "goal": goal, "actions": actions,
            "forbidden": forbidden}


def _normalize_spec(spec):
    if not isinstance(spec, dict):
        raise ValueError("Формальная модель должна быть объектом.")
    if spec.get("kind") == "binary_transfer":
        spec = compile_transfer(spec)
    if spec.get("kind") != "binary_actions":
        raise ValueError("Пока поддерживаются модели binary_actions и binary_transfer.")
    if set(spec) - {"kind", "variables", "initial", "goal", "actions", "forbidden"}:
        raise ValueError("Неизвестное правило формальной модели; оно не будет проигнорировано.")
    variables = spec.get("variables")
    if not _names(variables):
        raise ValueError("Укажите от 1 до 10 уникальных переменных состояния.")
    initial = _bits(spec.get("initial"), variables, complete=True)
    goal = _bits(spec.get("goal"), variables, complete=True)
    actions = spec.get("actions", [])
    forbidden = spec.get("forbidden", [])
    if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_ACTIONS:
        raise ValueError("Нужен хотя бы один допустимый шаблон действия (до 160).")
    if not isinstance(forbidden, list) or len(forbidden) > MAX_CONSTRAINTS:
        raise ValueError("Слишком много запретных состояний.")
    used = set()
    for act in actions:
        if not isinstance(act, dict) or not isinstance(act.get("id"), str) or not act["id"] or act["id"] in used:
            raise ValueError("Идентификаторы действий должны быть уникальными.")
        used.add(act["id"])
        if set(act) - {"id", "title", "requires", "effects", "cost"}:
            raise ValueError("Неизвестное свойство действия.")
        if type(act.get("cost", 1)) is not int or act.get("cost", 1) != 1:
            raise ValueError("Пока поддерживаются только действия одинаковой стоимости 1.")
        if not isinstance(act.get("title"), str) or not act["title"].strip():
            raise ValueError("Каждому действию требуется название.")
        _bits(act.get("requires"), variables)
        effects = _bits(act.get("effects"), variables)
        if not effects:
            raise ValueError("Действие должно изменять хотя бы одну переменную.")
    for ban in forbidden:
        if not isinstance(ban, dict) or set(ban) != {"id", "when"} or not isinstance(ban.get("id"), str) or not ban["id"]:
            raise ValueError("У каждого запрета должен быть идентификатор и правило when.")
        if not _bits(ban.get("when"), variables):
            raise ValueError("Запрет должен описывать состояние.")
    return spec


def solve_binary_plan(spec):
    """BFS finds and verifies a shortest path over finite Boolean states."""
    spec = _normalize_spec(spec)
    variables = spec["variables"]
    index = {name: i for i, name in enumerate(variables)}
    start = tuple(spec["initial"][name] for name in variables)
    finish = tuple(spec["goal"][name] for name in variables)
    forbidden = [(x["id"], tuple((index[k], v) for k, v in x["when"].items()))
                 for x in spec.get("forbidden", [])]
    actions = [(act["id"], act["title"],
                tuple((index[k], v) for k, v in act["requires"].items()),
                tuple((index[k], v) for k, v in act["effects"].items()))
               for act in spec["actions"]]

    def violation(state):
        return next((cid for cid, cond in forbidden
                     if all(state[i] == value for i, value in cond)), None)
    if violation(start):
        raise ValueError("Начальное состояние нарушает ограничение: " + violation(start))
    if violation(finish):
        raise ValueError("Целевое состояние нарушает ограничение: " + violation(finish))
    queue = deque([start])
    before = {start: None}
    while queue:
        current = queue.popleft()
        if current == finish:
            break
        for aid, title, conditions, changes in actions:
            if not all(current[i] == v for i, v in conditions):
                continue
            nxt = list(current)
            for i, value in changes:
                nxt[i] = value
            nxt = tuple(nxt)
            if nxt == current or nxt in before or violation(nxt):
                continue
            before[nxt] = (current, aid, title)
            queue.append(nxt)
    found = finish in before
    route = []
    if found:
        position = finish
        while position != start:
            predecessor, aid, title = before[position]
            route.append({
                "actionId": aid, "action": title,
                "before": dict(zip(variables, predecessor)),
                "after": dict(zip(variables, position)),
            })
            position = predecessor
        route.reverse()
        for i, step in enumerate(route, 1):
            step["number"] = i
    # Each visited state has passed all declared forbidden-state checks.
    return {
        "method": "planning", "solver": "bfs_binary_states",
        "scope": "task_model", "solved": found,
        "verifiedWithinModel": True, "optimalWithinModel": found,
        "steps": route, "stepCount": len(route) if found else None,
        "statesExplored": len(before),
        "checkedConstraints": [x["id"] for x in spec.get("forbidden", [])],
        "initial": dict(zip(variables, start)), "goal": dict(zip(variables, finish)),
        "explanation": (
            "Найден кратчайший план по явным правилам и одинаковой цене каждого действия."
            if found else "Все достижимые состояния проверены: по заданным правилам план не найден."
        ),
        "warning": ("Проверена лишь формальная модель, предоставленная пользователем. "
                    "Корректность исходных правил и их применимость к реальному миру не проверялись."),
    }


def solve_reasoning_plan(data):
    case = build_reasoning_case(data)
    if data.get("taskKind") != "planning":
        raise ValueError("Для формального поиска явно выберите метод «Планирование».")
    spec = data.get("formalPlan")
    if not isinstance(spec, dict):
        raise ValueError("Сначала задайте и проверьте правила формальной модели.")
    result = solve_binary_plan(spec)
    result["task"] = case["task"]
    result["mapChanged"] = False
    return result
