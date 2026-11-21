"""Inspect one LGR claim against named source excerpts.

This API checks quote existence in the original source deterministically.
Semantic relations remain unverified AI proposals; this code never edits graphs.
"""
import json
import re

from .ollama import OllamaError


RELATIONS = ("supports", "contradicts", "irrelevant", "unclear")


def _space(text):
    return re.sub(r"\s+", " ", text).strip().casefold()


def inspect_claim(ai, data):
    if not isinstance(data, dict) or not isinstance(data.get("claim"), str):
        raise ValueError("Не передано утверждение для проверки.")
    claim = data["claim"].strip()
    if not claim or len(claim) > 1500:
        raise ValueError("Утверждение пустое или слишком длинное.")
    nodes, dialogue = data.get("nodes"), data.get("dialogue", [])
    refs = data.get("sourceIds")
    if not isinstance(nodes, list) or not isinstance(dialogue, list) or not isinstance(refs, list):
        raise ValueError("Некорректные карточки, история или источники.")
    if len(nodes) > 300 or len(dialogue) > 300 or not 1 <= len(refs) <= 5:
        raise ValueError("Для проверки укажите от одного до пяти источников.")
    if any(not isinstance(x, str) or not x for x in refs) or len(refs) != len(set(refs)):
        raise ValueError("Неверные идентификаторы источников.")
    source_index = {}
    all_node_ids = set()
    for n in nodes:
        if not isinstance(n, dict) or any(not isinstance(n.get(k), str)
               for k in ("id", "title", "type", "body")):
            raise ValueError("Некорректная карточка.")
        if not n["id"] or n["id"] in all_node_ids:
            raise ValueError("Повторяющиеся или пустые идентификаторы карточек.")
        all_node_ids.add(n["id"])
        if n["type"] in ("Факт", "Наблюдение", "Критерий", "Доказательство"):
            source_index[n["id"]] = {"sourceId": n["id"], "type": n["type"],
                                      "title": n["title"], "text": n["body"]}
    for d in dialogue:
        if not isinstance(d, dict) or not isinstance(d.get("question"), str) or not isinstance(d.get("answer", ""), str):
            raise ValueError("Некорректный ответ в истории.")
        sid = d.get("id")
        if sid:
            if not isinstance(sid, str) or sid in all_node_ids or sid in source_index:
                raise ValueError("Неоднозначный идентификатор истории.")
            source_index[sid] = {"sourceId": sid, "type": "Ответ пользователя",
                                 "title": d["question"], "text": d.get("answer", "")}
    if any(sid not in source_index for sid in refs):
        raise ValueError("Источник отсутствует в карте или относится к альтернативе.")
    sources = [source_index[sid] for sid in refs]
    settings = ai.settings()
    payload = json.dumps({"claim": claim, "sources": sources},
                         ensure_ascii=False, separators=(",", ":"))
    estimate = max((len(payload) + 1) // 2,
                   (len(payload.encode("utf-8")) + 2) // 3)
    if estimate + 1600 > settings["numCtx"]:
        raise ValueError("Источники не помещаются в контекст проверки. Уточните выбор источников.")
    schema = {
        "type": "object", "additionalProperties": False,
        "required": ["assessments"],
        "properties": {
            "assessments": {"type": "array", "minItems": len(refs), "maxItems": len(refs),
                "items": {"type": "object", "additionalProperties": False,
                    "required": ["sourceId", "quote", "relation", "explanation"],
                    "properties": {
                        "sourceId": {"type": "string", "enum": refs},
                        "quote": {"type": "string"},
                        "relation": {"type": "string", "enum": list(RELATIONS)},
                        "explanation": {"type": "string"},
                    }}}
        }
    }
    system = (
        "Проверь ОДНО утверждение по приведённым фрагментам источников. "
        "Для КАЖДОГО sourceId верни отношение: supports (поддерживает), "
        "contradicts (противоречит), irrelevant (не относится), unclear (недостаточно оснований). "
        "quote — ДОСЛОВНАЯ непрерывная выдержка из поля text, без пересказа, "
        "только если она важна для оценки отношения. Если нет подходящей цитаты, quote=''. "
        "Не считай совпадение слов доказательством. Не приписывай источнику сведения, "
        "которых там нет. Ответ пользователя и карточка «Факт» не являются "
        "подтверждённым нормативным документом. "
        "Если источник лишь упоминает предмет утверждения, но не обосновывает его, "
        "выбирай irrelevant или unclear. Для каждого sourceId одна оценка. "
        "JSON строго по схеме."
    )
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": payload}]
    ai._require()
    for attempt in range(2):
        reply = ai.client().chat(
            settings["model"], messages, schema=schema, think=False,
            temperature=0.1, num_ctx=settings["numCtx"],
            num_predict=1100, keep_alive=settings["keepAlive"],
        )
        try:
            if reply.get("doneReason") == "length":
                raise ValueError("Ответ модели обрезан")
            answer = json.loads(reply["content"])
            if not isinstance(answer, dict) or set(answer) != {"assessments"}:
                raise ValueError("Ответ не соответствует схеме")
            assessments = answer["assessments"]
            if not isinstance(assessments, list) or len(assessments) != len(refs):
                raise ValueError("Не все источники оценены")
            seen = set()
            normalized = []
            for item in assessments:
                if not isinstance(item, dict) or set(item) != {
                        "sourceId", "quote", "relation", "explanation"}:
                    raise ValueError("Некорректные поля оценки")
                sid, relation = item["sourceId"], item["relation"]
                if sid not in refs or sid in seen or relation not in RELATIONS:
                    raise ValueError("Неизвестный или повторный источник")
                if any(not isinstance(item[k], str) for k in ("quote", "explanation")) or not item["explanation"].strip():
                    raise ValueError("Не указан текст оценки")
                if len(item["quote"]) > 600 or len(item["explanation"]) > 1200:
                    raise ValueError("Слишком длинный ответ")
                seen.add(sid)
                source = source_index[sid]
                quote = item["quote"].strip()
                quote_found = bool(quote and _space(quote) in _space(source["text"]))
                effective = relation
                if relation in ("supports", "contradicts") and not quote_found:
                    effective = "unclear"
                    note = "Цитата не найдена в источнике; предполагаемая связь не принята."
                elif relation in ("supports", "contradicts"):
                    note = "Цитата найдена дословно. Смысловая связь предложена ИИ, но ещё не проверена."
                else:
                    note = ("Цитата найдена, но источник не подтверждает утверждение."
                            if quote_found else "Подходящего подтверждающего фрагмента нет.")
                normalized.append({
                    "sourceId": sid, "sourceTitle": source["title"],
                    "sourceType": source["type"], "quote": quote,
                    "quoteFound": quote_found, "modelRelation": relation,
                    "relation": effective, "explanation": item["explanation"],
                    "auditNote": note, "verified": False,
                })
            return {
                "claim": claim, "assessments": normalized,
                "verified": False,
                "warning": ("Наличие точной цитаты подтверждает только совпадение текста. "
                            "Отношение между цитатой и утверждением предложено ИИ "
                            "и не становится доказанным автоматически. Карта не изменена."),
            }
        except (ValueError, TypeError, KeyError) as exc:
            if attempt == 0:
                messages.append({"role": "user", "content":
                    "Неверный формат: " + str(exc)[:120] +
                    ". Исправь JSON: по одной оценке для каждого sourceId. "
                    "Точные цитаты, relation из supports/contradicts/irrelevant/unclear."})
                continue
            raise OllamaError(
                "Локальная модель дважды вернула некорректный разбор источников: "
                + str(exc)[:140]
            ) from exc
