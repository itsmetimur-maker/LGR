"""Conservative, deterministic provenance audit for proposed comparison matrices.

A referenced card is *traceability*, not proof. Current LGR cards carry no
authenticated verification metadata; therefore mandatory constraints remain
unverified even when the model cites a card. No domain-specific heuristics.
"""


def audit_matrix(answer, nodes, dialogue):
    node_index = {n["id"]: n for n in nodes}
    dialogue_index = {d["id"]: d for d in dialogue if d.get("id")}
    sources = {}
    for source_id, n in node_index.items():
        sources[source_id] = {
            "id": source_id, "kind": "card", "title": n["title"],
            "type": n["type"], "text": n["body"][:400],
            "verified": False,
        }
    for source_id, d in dialogue_index.items():
        if source_id in sources:
            raise ValueError("Идентификатор ответа совпадает с идентификатором карточки.")
        sources[source_id] = {
            "id": source_id, "kind": "dialogue",
            "title": d["question"][:140], "type": "Ответ пользователя",
            "text": d.get("answer", "")[:400], "verified": False,
        }
    warnings = []
    criteria_by_id = {c["id"]: c for c in answer["criteria"]}
    for criterion in answer["criteria"]:
        refs = criterion["sourceIds"]
        if criterion["kind"] == "hard":
            # An LGR criterion may be a user preference, not a verified norm.
            criterion["verification"] = "unverified"
            criterion["verificationNote"] = (
                "Обязательность требования не подтверждена внешней проверкой. "
                "Ссылка на карточку или ответ пользователя не доказывает нормативность."
            )
            warnings.append("Требование «" + criterion["name"] + "» требует проверки обязательности.")
        elif not refs:
            criterion["verification"] = "unsubstantiated"
            criterion["verificationNote"] = "Для критерия не указаны карточки-основания."
        else:
            criterion["verification"] = "traceable"
            criterion["verificationNote"] = "Есть ссылка на исходное сведение, но не доказательство."
    for row in answer["rows"]:
        for cell in row["assessments"]:
            criterion = criteria_by_id[cell["criterionId"]]
            refs = cell["sourceIds"]
            original = cell["status"]
            cell["modelStatus"] = original
            cell["evidenceStatus"] = "traceable" if refs else "unsubstantiated"
            if not refs and original != "unknown":
                cell["status"] = "unknown"
                cell["auditNote"] = "ИИ не указал основания в карте; оценка сброшена в «Недостаточно данных»."
            elif criterion["kind"] == "hard" and original == "satisfied":
                cell["status"] = "unknown"
                cell["auditNote"] = (
                    "Выполнение обязательного требования не доказано. "
                    "Связанные карточки не являются подтверждённым результатом проверки."
                )
            else:
                cell["auditNote"] = (
                    "Основания указаны, но достоверность и применимость не проверены."
                    if refs else "Оснований в карте не указано."
                )
    return {
        "sources": sources,
        "warnings": warnings,
        "verified": False,
        "decision": "not_established",
    }
