"""Read-only, evidence-conservative decision chain for LGR maps.

Transforms a decision task into explicit stages without pretending that a
card, an AI suggestion or a quoted user answer is a verified requirement.
No model call is made, no graph mutations or decisions are committed.
"""
from .reasoning_core import build_reasoning_case

MAX_OPTIONS = 20
MAX_CHECKS = 30
MAX_DRAFT_WORK = 30
CHECK_KINDS = {
    "claimed_requirement", "unclear", "preference",
    "process_dependency", "reported_parameter",
}
WORK_KINDS = {
    "input_needed", "verification_needed", "design_variable",
    "analysis_needed", "unclear",
}
WORK_PHASES = {"foundation", "design", "evaluation", "undetermined"}

REVIEW_FINDINGS = {"undetermined", "appears_met", "appears_unmet", "not_applicable"}
REVIEW_BASIS_KINDS = {"user_statement", "observation", "document", "calculation"}
MAX_REVIEWS = 400
MAX_CRITERION_REVIEWS = 100
CRITERION_KINDS = {"claimed_requirement", "preference", "process_dependency",
                   "reported_parameter", "unclear"}
CRITERION_FINDINGS = {"needs_evidence", "user_considers_applicable",
                      "user_considers_not_applicable", "contested"}


def _normalized_quote(value):
    return " ".join(value.split()).casefold()


def _criterion_reviews(data, checks):
    """Audit a user's *claims* about criterion sources, never certify them.

    Both criterion and cited source snapshots must match live map content.
    A verbatim match is provenance only, never proof of regulatory authority.
    """
    records = data.get("criterionReviews", [])
    if not isinstance(records, list) or len(records) > MAX_CRITERION_REVIEWS:
        raise ValueError("Некорректные записи проверки критериев.")
    criteria = {x["id"]: x for x in checks if x["origin"] == "criterion_card"}
    sources = {n["id"]: (n["title"], n["body"], n["type"])
               for n in data.get("nodes", [])}
    sources.update({d["id"]: (d["question"], d.get("answer", ""), "Ответ")
                    for d in data.get("dialogue", []) if d.get("id")})
    applied, stale, keys = {}, 0, set()
    required = {"checkId", "conditionText", "conditionDetail", "kind",
                "finding", "reference", "excerpt", "applicabilityReason",
                "sourceId", "sourceTitle", "sourceBody"}
    for record in records:
        if not isinstance(record, dict) or set(record) != required:
            raise ValueError("Неполная запись проверки критерия.")
        if (any(not isinstance(v, str) for v in record.values())
                or record["kind"] not in CRITERION_KINDS
                or record["finding"] not in CRITERION_FINDINGS
                or not record["applicabilityReason"].strip()
                or len(record["applicabilityReason"]) > 1600
                or len(record["reference"]) > 700
                or len(record["excerpt"]) > 1500
                or len(record["conditionText"]) > 700
                or len(record["conditionDetail"]) > 5000
                or len(record["sourceTitle"]) > 700
                or len(record["sourceBody"]) > 5000):
            raise ValueError("Некорректные поля проверки критерия.")
        if record["checkId"] in keys:
            raise ValueError("Повторная проверка одной карточки-критерия.")
        keys.add(record["checkId"])
        check = criteria.get(record["checkId"])
        if (not check or check["text"] != record["conditionText"]
                or check["detail"] != record["conditionDetail"]):
            stale += 1
            continue
        source = sources.get(record["sourceId"]) if record["sourceId"] else None
        if (record["sourceId"] and
                (not source or source[:2] !=
                 (record["sourceTitle"], record["sourceBody"]))):
            stale += 1
            continue
        if not record["sourceId"] and (record["sourceTitle"] or record["sourceBody"]):
            raise ValueError("Снимок источника не связан с карточкой.")
        quoted = bool(source and record["excerpt"].strip() and
                      _normalized_quote(record["excerpt"]) in
                      _normalized_quote(source[0] + "\n" + source[1]))
        claimed = record["finding"] == "user_considers_applicable"
        if claimed and not record["reference"].strip() and not record["sourceId"]:
            raise ValueError("Для заявления о применимости укажите источник или документ.")
        source_kind = source[2] if source else ""
        is_candidate_source = source_kind in ("Альтернатива", "Гипотеза", "Критерий")
        applied[record["checkId"]] = {
            "kind": record["kind"],
            "finding": record["finding"],
            "reference": record["reference"].strip(),
            "excerpt": record["excerpt"].strip(),
            "applicabilityReason": record["applicabilityReason"].strip(),
            "sourceId": record["sourceId"],
            "sourceTitle": record["sourceTitle"],
            "sourceKind": source_kind,
            "sourceQuoted": quoted,
            "sourceWarning": ("Источник — карточка-кандидат, а не независимое основание."
                              if is_candidate_source else
                              "Ссылка или цитата ещё не подтверждают истинность требования."),
            "status": "user_reported",
            "independentlyVerified": False,
        }
    return applied, stale


def _review_records(data, options, checks):
    """Read user-written evaluations without endorsing their truth.

    Matching labels and descriptions makes a record stale after either
    card changes. Only stable card criteria can receive durable reviews.
    """
    raw = data.get("decisionAssessments", [])
    if not isinstance(raw, list) or len(raw) > MAX_REVIEWS:
        raise ValueError("Некорректный список оценок вариантов.")
    options_by_id = {o["id"]: o for o in options}
    checks_by_id = {x["id"]: x for x in checks if x["origin"] == "criterion_card"}
    nodes_by_id = {n["id"]: n for n in data.get("nodes", [])}
    source_index = {
        n["id"]: (n["title"], n["body"])
        for n in data.get("nodes", [])
    }
    source_index.update({
        d["id"]: (d["question"], d.get("answer", ""))
        for d in data.get("dialogue", []) if d.get("id")
    })
    applied, stale = {}, 0
    for record in raw:
        if not isinstance(record, dict):
            raise ValueError("Некорректная запись оценки.")
        required = {
            "optionId", "checkId", "optionTitle", "optionDescription",
            "conditionText", "conditionDetail", "finding", "basis",
            "basisKind", "sourceId", "sourceTitle", "sourceBody",
        }
        if set(record) != required:
            raise ValueError("Оценка должна содержать основание и снимки карточек.")
        if (any(not isinstance(record[k], str) for k in required)
                or record["finding"] not in REVIEW_FINDINGS
                or record["basisKind"] not in REVIEW_BASIS_KINDS
                or not record["basis"].strip() or len(record["basis"]) > 1800
                or len(record["optionTitle"]) > 700
                or len(record["optionDescription"]) > 5000
                or len(record["conditionText"]) > 700
                or len(record["conditionDetail"]) > 5000
                or len(record["sourceTitle"]) > 700
                or len(record["sourceBody"]) > 5000):
            raise ValueError("Недопустимая оценка или неизвестный источник.")
        if record["sourceId"]:
            if (source_index.get(record["sourceId"]) !=
                    (record["sourceTitle"], record["sourceBody"])):
                stale += 1
                continue
        elif record["sourceTitle"] or record["sourceBody"]:
            raise ValueError("Без источника нельзя сохранять его снимок.")
        option = options_by_id.get(record["optionId"])
        condition = checks_by_id.get(record["checkId"])
        if (option is None or condition is None or
                option["title"] != record["optionTitle"] or
                option["description"] != record["optionDescription"] or
                condition["text"] != record["conditionText"] or
                condition["detail"] != record["conditionDetail"]):
            stale += 1
            continue
        key = (record["optionId"], record["checkId"])
        if key in applied:
            raise ValueError("Повторяющаяся оценка одной пары вариант — условие.")
        source = nodes_by_id.get(record["sourceId"])
        candidate_source = bool(source and source["type"] in ("Альтернатива", "Гипотеза"))
        applied[key] = {
            "finding": record["finding"], "basis": record["basis"].strip(),
            "basisKind": record["basisKind"], "sourceId": record["sourceId"],
            "sourceTitle": record["sourceTitle"],
            "sourceReliability": ("candidate_not_independent" if candidate_source
                                  else "not_independently_verified"),
            "status": "user_reported", "verified": False,
            "warning": ("Это записанная пользователем оценка, а не "
                        "независимая проверка соблюдения требования."),
        }
    return applied, stale


def _draft_items(data, available_ids):
    """Validate only the supplied preview's structure; do not trust its labels."""
    draft = data.get("draft")
    if draft is None:
        return [], []
    if not isinstance(draft, dict) or draft.get("method") != "decision":
        raise ValueError("Черновик не относится к задаче выбора.")
    constraints = draft.get("constraints", [])
    work = draft.get("workItems", [])
    if not isinstance(constraints, list) or len(constraints) > MAX_CHECKS:
        raise ValueError("Некорректные ограничения черновика.")
    if not isinstance(work, list) or len(work) > MAX_DRAFT_WORK:
        raise ValueError("Некорректные дальнейшие действия черновика.")
    clean_conditions = []
    for item in constraints:
        if not isinstance(item, dict):
            raise ValueError("Некорректное ограничение черновика.")
        title = item.get("text")
        kind = item.get("kind", "unclear")
        refs = item.get("sourceIds", [])
        if (not isinstance(title, str) or not title.strip() or len(title) > 700
                or kind not in CHECK_KINDS
                or not isinstance(refs, list) or len(refs) > 4
                or any(not isinstance(ref, str) or ref not in available_ids
                       for ref in refs)):
            raise ValueError("Неподдерживаемая структура ограничения.")
        clean_conditions.append({
            "text": title.strip(), "kind": kind, "sourceRefs": refs,
        })
    clean_work = []
    for item in work:
        if not isinstance(item, dict):
            raise ValueError("Некорректное следующее действие.")
        title = item.get("text")
        kind = item.get("kind", "unclear")
        phase = item.get("phase", "undetermined")
        if (not isinstance(title, str) or not title.strip()
                or len(title) > 250 or kind not in WORK_KINDS
                or not isinstance(phase, str) or phase not in WORK_PHASES):
            raise ValueError("Некорректная классификация следующего действия.")
        clean_work.append({
            "text": title.strip(), "kind": kind,
            "phase": phase,
            "phaseStatus": ("ai_proposal" if phase != "undetermined"
                            else "needs_review"),
            "classification": ("user_classified"
                               if item.get("status") == "user_classified"
                               else "ai_proposal"),
            "verified": False,
        })
    return clean_conditions, clean_work


def build_decision_chain(data):
    """Build an explainable evaluation path, not an automatic recommendation."""
    case = build_reasoning_case(data)
    if case["task"]["method"] != "decision":
        raise ValueError("Цепочка оценки вариантов доступна для метода «Выбор решения».")
    nodes = data.get("nodes", [])
    options = [
        {"id": n["id"], "title": n["title"], "description": n["body"],
         "source": "alternative_card", "verified": False}
        for n in nodes if n["type"] == "Альтернатива"
    ]
    if len(options) > MAX_OPTIONS:
        raise ValueError("Слишком много альтернатив для одной проверки (максимум 20).")

    available_ids = {n["id"] for n in nodes}
    available_ids.add("task:question")
    available_ids.update(d["id"] for d in data.get("dialogue", []) if d.get("id"))
    draft_constraints, work = _draft_items(data, available_ids)

    checks = []
    by_card = {}
    for n in nodes:
        if n["type"] != "Критерий":
            continue
        entry = {
            "id": n["id"], "text": n["title"], "detail": n["body"],
            "kind": "unclear", "kindStatus": "needs_review",
            "sourceRefs": [n["id"]], "origin": "criterion_card",
            "authority": "unverified", "applicability": "unknown",
            "strength": "unclassified", "verified": False,
        }
        checks.append(entry)
        by_card[n["id"]] = entry

    other = {"process_dependency": [], "preference": [],
             "reported_parameter": []}
    # A language-model interpretation of a fact, a dialogue response or a
    # quoted excerpt cannot become an independent evaluation condition merely
    # because it was labelled "claimed_requirement". Preserve suggestions
    # separately; only explicitly identified criterion cards have stable
    # semantics for a per-option evaluation matrix.
    proposed_checks = []
    ignored_candidate_refs = 0
    candidate_ids = {x["id"] for x in nodes
                     if x["type"] in ("Альтернатива", "Гипотеза")}
    for index, item in enumerate(draft_constraints):
        refs = item["sourceRefs"]
        # Quoted candidate descriptions have no independent normative force.
        if refs and all(ref in candidate_ids for ref in refs):
            ignored_candidate_refs += 1
            continue
        if item["kind"] in other:
            other[item["kind"]].append({
                **item, "origin": "ai_draft", "verified": False,
            })
            continue
        criteria_refs = [ref for ref in refs if ref in by_card]
        if criteria_refs:
            for ref in criteria_refs:
                # AI-proposed meaning, not authority: the original card stays
                # the source and remains an unverified criterion candidate.
                target = by_card[ref]
                target["suggestedKind"] = item["kind"]
                target["draftWording"] = item["text"]
                target["kindStatus"] = "ai_proposal"
            continue
        proposed_checks.append({
            "id": "draft:proposal:" + str(index),
            "text": item["text"], "kind": item["kind"],
            "sourceRefs": refs, "origin": "ai_draft",
            "status": "requires_semantic_review",
            "reason": (
                "ИИ предложила условие на основании текста, который не оформлен "
                "как самостоятельный критерий. Пока неизвестно, является ли "
                "это требованием, текущим фактом или зависимостью действий."
            ),
            "authority": "unverified", "verified": False,
        })
    if len(checks) > MAX_CHECKS:
        raise ValueError("Слишком много критериев для одной проверки (максимум 30).")

    reviews, stale_conditions = _criterion_reviews(data, checks)
    for check in checks:
        review = reviews.get(check["id"])
        check["criterionReview"] = review
        check["reviewStatus"] = ("user_reported" if review else "not_reviewed")
        # Separate user-attested applicability from verified world facts.
        check["authority"] = "unverified"
        check["verified"] = False
        if review:
            check["suggestedKind"] = review["kind"]

    # A connection may suggest relevance, but never satisfaction.
    linked = set()
    for edge in data.get("edges", []):
        a, b = edge["source"], edge["target"]
        if a in {o["id"] for o in options} and b in {x["id"] for x in checks}:
            linked.add((a, b))
        if b in {o["id"] for o in options} and a in {x["id"] for x in checks}:
            linked.add((b, a))
    saved_reviews, stale_reviews = _review_records(data, options, checks)
    evaluations = []
    for opt in options:
        for check in checks:
            review = saved_reviews.get((opt["id"], check["id"]))
            evaluations.append({
                "optionId": opt["id"], "checkId": check["id"],
                "status": "user_reported" if review else "not_evaluated",
                "applicability": "user_claimed_not_applicable"
                                 if review and review["finding"] == "not_applicable"
                                 else "unknown",
                "evidenceStatus": "user_supplied_unverified"
                                  if review else "no_verified_evidence",
                "linkedInMap": (opt["id"], check["id"]) in linked,
                "review": review,
                "criterionReviewStatus": check["reviewStatus"],
                "verified": False,
                "nextAction": (
                    "Проверить корректность основания, применимость условия "
                    "и достоверность результата оценки."
                    if review else
                    "Установить применимость критерия и проверить его "
                    "выполнение для данного варианта."
                ),
            })

    next_checks = []
    for check in checks:
        review = check.get("criterionReview")
        if not review:
            action = "Получить и проверить источник и применимость условия."
        elif review["finding"] == "contested":
            action = "Разобрать противоречия до использования условия."
        elif review["finding"] == "needs_evidence":
            action = "Получить дополнительные основания и подтвердить применимость."
        elif review["sourceId"] and review["excerpt"] and not review["sourceQuoted"]:
            action = "Уточнить цитату: она не найдена в связанном источнике."
        else:
            action = (
                "Независимо проверить документ и применимость заявленного условия."
            )
        next_checks.append({
            "checkId": check["id"], "text": check["text"],
            "action": action, "verified": False,
        })
    pending_evaluations = sum(not row["verified"] for row in evaluations)

    if not options:
        next_reason = "Альтернативы для сравнения ещё не зафиксированы."
        readiness = "needs_alternatives"
    elif not checks:
        next_reason = "Применимые условия выбора ещё не подтверждены и не выделены."
        readiness = "needs_criteria"
    else:
        next_reason = (
            "Условия выбора не подтверждены; выполнение каждого условия "
            "для каждого варианта ещё не проверено."
        )
        readiness = "needs_verification"

    stages = [
        {"id": "goal", "title": "Определить цель", "dependsOn": [],
         "status": "reported", "note": "Исходный вопрос задан пользователем."},
        {"id": "options", "title": "Определить альтернативы",
         "dependsOn": ["goal"], "status": "proposed" if options else "missing",
         "note": "Наличие варианта не доказывает его пригодность."},
        {"id": "constraints", "title": "Подтвердить условия допустимости",
         "dependsOn": ["goal"], "status": "unverified" if checks else "missing",
         "note": "Сначала проверить применимость и источник каждого требования."},
        {"id": "evaluations", "title": "Проверить варианты по условиям",
         "dependsOn": ["options", "constraints"],
         "status": "partly_reviewed" if saved_reviews else "not_started",
         "note": ("Есть записи пользовательских оценок, но их основания "
                  "независимо не подтверждены." if saved_reviews else
                  "Установить выполнение условий отдельно для каждого варианта.")},
        {"id": "resolution", "title": "Обосновать решение",
         "dependsOn": ["evaluations"], "status": "blocked",
         "note": "Без проверок нельзя выбирать победителя автоматически."},
    ]
    return {
        "task": {"goal": case["task"]["question"],
                 "method": "decision", "scope": case["task"]["scope"]},
        "options": options, "conditions": checks, "evaluations": evaluations,
        "proposedConditions": proposed_checks,
        "workItems": work, "otherConsiderations": other, "stages": stages,
        "unresolvedChecks": next_checks,
        "unresolvedEvaluationCount": pending_evaluations,
        "reviewSummary": {
            "userReported": len(saved_reviews),
            "stale": stale_reviews,
            "verified": 0,
            "criteriaReported": len(reviews),
            "criteriaStale": stale_conditions,
            "criteriaVerified": 0,
        },
        "suppressedCandidateRequirements": ignored_candidate_refs,
        "resolution": {
            "status": readiness, "recommendedOptionId": None,
            "canConclude": False, "reason": next_reason,
        },
        "warnings": [
            "Карточки-критерии остаются неподтверждёнными кандидатами; "
            "предложения ИИ без карточки-критерия показаны отдельно "
            "и не включены в матрицу проверки вариантов.",
            "Связь карточек или цитата не подтверждает выполнение условия.",
            "Порядок проверки общий; зависимости конкретных проектных "
            "действий требуют отдельного подтверждения.",
            "Записанные пользовательские оценки не считаются независимо "
            "проверенными техническими заключениями.",
        ],
        "mapChanged": False, "verified": False,
    }
