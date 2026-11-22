"""One-action, evidence-conservative orchestrator for LGR decision support.

The user starts ONE analysis. The orchestrator runs existing read-only stages:
case -> optional local LLM draft -> deterministic decision checks OR solver for
an explicitly user-approved planning model. It never alters the map, approves
AI claims, or turns a user report into verified real-world compliance.
"""
from .assistant import AIUnavailable
from .ollama import OllamaError
from .reasoning_core import build_reasoning_case
from .reasoning_formalization import propose_formalization
from .reasoning_decision_chain import build_decision_chain
from .reasoning_planner import solve_reasoning_plan


def _stage(name, status, note):
    return {"name": name, "status": status, "note": note}


WORK_GROUPS = {
    "input_needed": "external",
    "verification_needed": "external",
    "design_variable": "design",
    "analysis_needed": "analysis",
    "unclear": "unclassified",
}


def _dependency_review(chain, draft):
    """Validate hypotheses about work prerequisites, including acyclicity.

    A valid proposal is still NOT a causal fact. Never edit LGR edges.
    """
    items = chain.get("workItems", [])
    texts = {x["text"] for x in items}
    candidates = (draft or {}).get("workDependencies", [])
    warnings = []
    if not isinstance(candidates, list) or len(candidates) > 8:
        return {"edges": [], "roots": [], "layers": [], "cycle": False,
                "status": "invalid", "warnings": [
                    "ИИ передала некорректный список зависимостей."
                ], "verified": False}
    edges, pairs = [], set()
    for record in candidates:
        if not isinstance(record, dict):
            warnings.append("Некорректная зависимость исключена.")
            continue
        a, b, rationale = (record.get("before"),
                           record.get("after"), record.get("reason"))
        if (not all(isinstance(x, str) for x in (a, b, rationale))
                or a not in texts or b not in texts or a == b
                or not rationale.strip() or len(rationale) > 300
                or (a, b) in pairs):
            warnings.append("Связь без корректных концов и основания исключена.")
            continue
        pairs.add((a, b))
        edges.append({"before": a, "after": b, "reason": rationale.strip(),
                      "status": "ai_proposal", "verified": False})
    outgoing = {text: [] for text in texts}
    indegree = {text: 0 for text in texts}
    connected = set()
    for edge in edges:
        a, b = edge["before"], edge["after"]
        outgoing[a].append(b)
        indegree[b] += 1
        connected.update((a, b))
    roots = sorted(text for text in connected if indegree[text] == 0)
    frontier = roots[:]
    layers = []
    processed = 0
    while frontier:
        layers.append(frontier[:])
        processed += len(frontier)
        next_layer = []
        for node in frontier:
            for to in outgoing[node]:
                indegree[to] -= 1
                if indegree[to] == 0:
                    next_layer.append(to)
        frontier = sorted(next_layer)
    cycle = processed != len(connected)
    if cycle:
        warnings.append(
            "ИИ предложила цикл зависимостей. Этот порядок не используется."
        )
        return {"edges": edges, "roots": [], "layers": [], "cycle": True,
                "status": "cycle_needs_review", "warnings": warnings,
                "verified": False}
    return {"edges": edges, "roots": roots, "layers": layers, "cycle": False,
            "status": "ai_proposed" if edges else "not_proposed",
            "warnings": warnings, "verified": False}


def _decision_agenda(chain, draft=None):
    """Prioritize proposed prerequisites without trusting order of source cards.

    'kind' tells who/what must do the work; 'phase' (proposed separately
    by the model) tells when it may be needed. Neither establishes truth.
    If priorities are ambiguous, say so rather than choose the first entry.
    """
    dependency_review = _dependency_review(chain, draft)
    agenda = {
        "external": [], "design": [], "analysis": [],
        "unclassified": [], "criterionChecks": [],
        "foundation": [], "designPhase": [], "evaluationPhase": [],
        "undeterminedPhase": [], "phaseConflicts": [],
    }
    phase_keys = {
        "foundation": "foundation", "design": "designPhase",
        "evaluation": "evaluationPhase", "undetermined": "undeterminedPhase",
    }
    for item in chain.get("workItems", []):
        kind = item.get("kind", "unclear")
        group = WORK_GROUPS.get(kind, "unclassified")
        proposed_phase = item.get("phase", "undetermined")
        phase = proposed_phase
        conflict_reason = ""
        if proposed_phase == "foundation" and kind == "design_variable":
            conflict_reason = (
                "ИИ назвала искомое проектное значение исходной предпосылкой. "
                "Без подтверждённой зависимости это нельзя требовать заранее."
            )
        elif proposed_phase == "foundation" and kind in (
                "verification_needed", "analysis_needed"):
            conflict_reason = (
                "Не показано, что эта проверка или оценка является исходной "
                "предпосылкой, а не выполняется при сравнении вариантов."
            )
        if conflict_reason:
            phase = "undetermined"
        entry = {
            "text": item["text"], "kind": kind, "phase": phase,
            "proposedPhase": proposed_phase,
            "phaseStatus": ("needs_dependency_review" if conflict_reason else
                            item.get("phaseStatus", "needs_review")),
            "phaseWarning": conflict_reason,
            "classification": item.get("classification", "ai_proposal"),
            "verified": False,
        }
        agenda[group].append(entry)
        agenda[phase_keys.get(phase, "undeterminedPhase")].append(entry)
        if conflict_reason:
            agenda["phaseConflicts"].append({
                "text": item["text"], "kind": kind, "proposedPhase": proposed_phase,
                "reason": conflict_reason, "verified": False,
            })
    for item in chain.get("unresolvedChecks", []):
        agenda["criterionChecks"].append({
            "text": item["text"], "action": item["action"],
            "checkId": item["checkId"], "verified": False,
        })
    agenda["classificationWarning"] = (
        "Вид работы и её предполагаемая очередность — разные признаки. "
        "Классификация, в том числе пользовательская, не подтверждает "
        "истинность требования или правильность зависимости."
    )
    agenda["coverageWarning"] = (
        "Количество карточек-критериев не доказывает полноту условий выбора."
    )
    agenda["dependencyWarning"] = (
        "Порядок «предпосылки → проектирование → оценка» является "
        "гипотезой. Связи ИИ между действиями не удостоверяют причинность."
    )
    agenda["dependencies"] = dependency_review
    agenda["next"] = None
    agenda["orderStatus"] = "undetermined"

    foundations = agenda["foundation"]
    if foundations:
        agenda["orderStatus"] = "ai_proposed"
        if len(foundations) == 1:
            first = foundations[0]
            action = (
                "Сначала получить или проверить исходное основание: «" +
                first["text"] + "»."
            )
            item_type = ("external" if first["kind"] in
                         ("input_needed", "verification_needed")
                         else "prerequisite")
            item_text = first["text"]
        else:
            connected = set()
            for edge in dependency_review["edges"]:
                connected.update((edge["before"], edge["after"]))
            first_roots = [
                x for x in foundations if x["text"] in dependency_review["roots"]
            ]
            if (dependency_review["status"] == "ai_proposed" and
                    len(first_roots) == 1 and
                    all(x["text"] in connected for x in foundations)):
                # Every proposed foundation participates in a DAG and exactly
                # one is its root. This explains a *suggested*, not verified,
                # first step; no map graph edge is created.
                item_text = first_roots[0]["text"]
                action = (
                    "По предложенной ИИ зависимости сначала рассмотреть: «" +
                    item_text + "». Причинную необходимость нужно проверить."
                )
                item_type = "dependency_proposal"
                agenda["orderStatus"] = "ai_dependency_proposed"
            else:
                action = (
                    "Сначала установить исходные предпосылки для выбора: " +
                    "; ".join("«" + x["text"] + "»" for x in foundations[:3]) +
                    ("; и другие (" + str(len(foundations) - 3) + ")"
                     if len(foundations) > 3 else "") + "."
                )
                item_type = "prerequisites"
                item_text = "Исходные предпосылки для выбора"
        agenda["next"] = {
            "type": item_type, "text": item_text, "action": action,
            "rationale": (
                "ИИ предложила предварительную очередность задач; "
                "зависимости ещё не проверены и не доказывают нормативную силу."
            ),
            "verified": False,
        }
    elif agenda["phaseConflicts"]:
        agenda["orderStatus"] = "needs_dependency_review"
        agenda["next"] = {
            "type": "priority_unclear",
            "text": "Проверка очередности",
            "action": (
                "Нужно подтвердить зависимости между работами: модель "
                "отнесла проектные решения или проверки вариантов к исходным "
                "предпосылкам без доказанного основания."
            ),
            "rationale": (
                "Вместо автоматического переноса проектных решений "
                "в обязательные входные данные требуется проверка зависимостей."
            ),
            "verified": False,
        }
    elif len(agenda["external"]) > 1:
        # No independent evidence establishes which of these needs to happen
        # first. In particular, don't pick the first 'verification_needed'
        # solely because it appears first in the Qwen list.
        agenda["next"] = {
            "type": "priority_unclear", "text": "Порядок внешних проверок",
            "action": (
                "Нельзя обоснованно выбрать первую проверку: неизвестны "
                "зависимости между " + str(len(agenda["external"])) +
                " задачами получения или проверки сведений."
            ),
            "rationale": (
                "Модель не определила исходные предпосылки. "
                "Порядок элементов списка не является приоритетом."
            ),
            "verified": False,
        }
    elif len(agenda["external"]) == 1:
        first = agenda["external"][0]
        verb = (
            "Получить необходимые исходные сведения"
            if first["kind"] == "input_needed" else
            "Установить источник и проверить применимость сведений"
        )
        agenda["next"] = {
            "type": "external", "text": first["text"],
            "action": verb + ": «" + first["text"] + "».",
            "rationale": (
                "Выделена единственная внешняя задача. "
                "Её приоритет перед другими работами ещё не подтверждён."
            ),
            "verified": False,
        }
    elif agenda["criterionChecks"]:
        first = agenda["criterionChecks"][0]
        agenda["next"] = {
            "type": "criterion", "text": first["text"],
            "action": first["text"] + ": " + first["action"],
            "rationale": (
                "По списку дальнейшей работы нет внешних задач; "
                "требуется проверка условия-кандидата."
            ),
            "verified": False,
        }
    elif agenda["designPhase"] or agenda["evaluationPhase"]:
        first = (agenda["designPhase"] or agenda["evaluationPhase"])[0]
        agenda["next"] = {
            "type": "system_work", "text": first["text"],
            "action": "Проработать вариант решения: «" + first["text"] + "».",
            "rationale": (
                "Это предложенный этап работы системы, не подтверждённый факт."
            ),
            "verified": False,
        }
    elif agenda["design"] or agenda["analysis"]:
        first = (agenda["design"] or agenda["analysis"])[0]
        agenda["next"] = {
            "type": "system_work", "text": first["text"],
            "action": "Проработать вариант решения: «" + first["text"] + "».",
            "rationale": (
                "Очередность не определена. Проектные переменные — "
                "не заранее известные ответы пользователя."
            ),
            "verified": False,
        }
    elif agenda["unclassified"]:
        agenda["next"] = {
            "type": "classification", "text": agenda["unclassified"][0]["text"],
            "action": "Уточнить назначение следующей работы: «" +
                      agenda["unclassified"][0]["text"] + "».",
            "rationale": "Не установлен вид необходимой работы.",
            "verified": False,
        }
    return agenda


def run_reasoning_session(ai, data, allow_ai=True):
    """Produce a complete synchronous snapshot, never work in background.

    LLM failure is nonfatal: a deterministic case and decision chain remain
    available. Only confirmed *user-defined* formal plans may be solved.
    """
    case = build_reasoning_case(data)   # Validate first; never swallow map errors.
    method = case["task"]["method"]
    selected = data.get("taskKind", "auto")
    if type(allow_ai) is not bool:
        raise ValueError("Неверная настройка использования ИИ.")
    stages = [_stage("Структура задачи", "done",
                     "Исходные карточки и ссылки классифицированы; истинность не проверена.")]
    messages = []
    draft = None
    model_error = ""

    # A single local model request at most; no recursive loops or auto-accept.
    # A user-defined formal model already has a suitable deterministic solver.
    do_draft = allow_ai and not (
        method == "planning" and selected == "planning"
        and isinstance(data.get("formalPlan"), dict))
    if do_draft:
        try:
            draft = propose_formalization(ai, data)
            stages.append(_stage("Черновик ИИ", "proposed",
                                 "Формулировки и классификации являются предположениями."))
        except (AIUnavailable, OllamaError, ValueError) as exc:
            model_error = str(exc)[:350]
            stages.append(_stage("Черновик ИИ", "unavailable",
                                 "Не получен; доступные формальные проверки продолжены."))
            messages.append("ИИ-черновик недоступен: " + model_error)
    else:
        stages.append(_stage("Черновик ИИ", "skipped",
                             "Используется уже заданная пользователем модель либо ИИ отключён."))

    method_source = case["task"]["methodStatus"]
    if method == "undetermined" and selected == "auto" and draft is not None:
        proposed = draft.get("method")
        if proposed in ("decision", "planning", "investigation", "diagnosis"):
            method = proposed
            method_source = "ai_proposed"
            stages.append(_stage(
                "Выбор способа решения", "proposed",
                "Метод предложен ИИ для предварительного анализа, пользователь его не утверждал."
            ))
            messages.append(
                "ИИ предварительно предложила метод задачи. Его корректность не доказана."
            )

    result = {
        "task": {"question": case["task"]["question"], "method": method,
                 "scope": case["task"]["scope"],
                 "methodStatus": method_source},
        "case": case, "draft": draft, "chain": None, "plan": None,
        "stages": stages, "messages": messages, "modelError": model_error,
        "mapChanged": False, "worldVerified": False,
        "requiresReview": True, "canConcludeInWorld": False,
    }

    if method == "decision":
        # Keep existing source provenance and assessments supplied with the case.
        chain_input = dict(data)
        if method_source == "ai_proposed":
            # A provisional method applies to this read-only run only.
            chain_input["taskKind"] = "decision"
        if draft is not None and draft["method"] == "decision":
            chain_input["draft"] = draft
        chain = build_decision_chain(chain_input)
        result["chain"] = chain
        agenda = _decision_agenda(chain, draft)
        result["agenda"] = agenda
        stages.append(_stage("Следующие работы", "organized",
                             "Проверки источников отделены от проектных переменных и анализа."))
        stages.append(_stage("Оценка вариантов", "pending_verification",
                             "Критерии, их применимость и выполнение не подтверждены."))
        if not chain["options"]:
            state = "needs_alternatives"
            action = "Нужно сформировать альтернативы для сравнения."
        elif not chain["conditions"]:
            state = "needs_conditions"
            focus = agenda["next"]
            action = (
                focus["action"] if focus and focus["type"] == "external" else
                "Нужно выделить и проверить условия допустимости вариантов."
            )
        else:
            state = "needs_verification"
            focus = agenda["next"]
            action = (focus["action"] if focus else
                      "Проверить применимость требований и варианты.")
        stages.append(_stage("Обоснованное решение", "blocked",
                             "До проверки источников и соответствия рекомендация невозможна."))
        result.update(status=state, headline="Сформирован предварительный план решения",
                      nextAction=action)
    elif method == "planning":
        if selected == "planning" and isinstance(data.get("formalPlan"), dict):
            # Even previously accepted rules may become invalid after edits.
            # Show the exact error rather than aborting all other stage output.
            try:
                plan = solve_reasoning_plan(data)
            except ValueError as exc:
                stages.append(_stage("Формальный решатель", "needs_correction",
                                     "Заданная модель не прошла проверку правил."))
                result.update(status="needs_model_correction",
                              headline="Нужно исправить формальную модель",
                              nextAction="Проверьте исходные правила: " + str(exc)[:280])
            else:
                result["plan"] = plan
                stages.append(_stage("Формальный решатель", "done",
                                     "Проверены состояния только внутри принятой модели."))
                stages.append(_stage("Применимость к реальному миру", "not_verified",
                                     "Модель не доказывает реальные свойства объекта."))
                result.update(
                    status="formal_plan_found" if plan["solved"] else "formal_plan_not_found",
                    headline="Получен результат внутри формальной модели",
                    nextAction=(
                        "Проверьте исходные правила и применимость найденного плана."
                        if plan["solved"] else
                        "Проверьте правила и ограничения: в принятой модели путь не найден."
                    ),
                )
        else:
            proposed = bool(draft and draft.get("formalPlanValid"))
            stages.append(_stage(
                "Формальный решатель", "awaiting_approval" if proposed else "not_ready",
                "Правила ИИ нельзя применять без проверки и принятия пользователем."
            ))
            result.update(status="needs_plan_approval" if proposed else "needs_model",
                          headline="Нужна проверенная модель действий",
                          nextAction=(
                              "Проверьте предложенные ИИ правила и примите их "
                              "в экспертном режиме, прежде чем искать план."
                              if proposed else
                              "Нужно уточнить явные состояния, допустимые действия "
                              "и ограничения задачи планирования."
                          ))
    elif method == "undetermined":
        stages.append(_stage("Выбор способа решения", "needs_review",
                             "По одной карте пока нельзя надёжно установить метод."))
        result.update(status="needs_method", headline="Требуется определить способ решения",
                      nextAction="Уточните, что требуется: выбор, план, исследование или диагностика.")
    else:
        # Investigation and diagnosis: structured questions, but no independent
        # evidence engine for causal truth or final diagnosis yet.
        stages.append(_stage("Проверка гипотез", "not_implemented",
                             "Проверка причин и доказательств пока не автоматизирована."))
        result.update(status="needs_evidence", headline="Получен предварительный разбор",
                      nextAction=(
                          "Проверьте гипотезы по независимым источникам; "
                          "обоснованный вывод пока недоступен."
                      ))
    return result
