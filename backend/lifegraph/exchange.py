"""Versioned, database-independent JSON exchange format for LifeGraph.

The exchange format describes application data, not SQLite tables or the
current SQL schema. Core data and bundled modules own separate contracts.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from . import modules, repo

FORMAT_NAME = "lifegraph"
FORMAT_VERSION = 1
CORE_FORMAT_VERSION = 3
SUPPORTED_CORE_FORMAT_VERSIONS = {1, 2, 3}
LEGACY_SCHEMA_VERSIONS = {1, 2}


class ExchangeError(ValueError):
    """An unsupported or malformed LifeGraph exchange document."""


def export_document(conn, app_version: str) -> dict[str, Any]:
    """Build a portable snapshot independent of the current SQLite schema."""
    module_data = modules.export_data(conn)
    return {
        "format": FORMAT_NAME,
        "formatVersion": FORMAT_VERSION,
        "exportedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "producer": {
            "application": "LifeGraph",
            "version": str(app_version),
        },
        "manifest": {
            "coreFormatVersion": CORE_FORMAT_VERSION,
            "modules": sorted(module_data),
        },
        "data": {
            "core": repo.load_state(conn),
            "modules": module_data,
        },
    }


def normalize_import(payload: Any) -> dict[str, Any]:
    """Validate an exchange document and normalize all historical PM models.

    Core v1 had no Thought Fields. Core v2 stored one thoughtFieldId on each
    inbox row. Core v3 stores a many-to-many thoughtFieldMemberships collection.
    """
    if not isinstance(payload, dict):
        raise ExchangeError("Файл обмена должен содержать JSON-объект.")

    document_format = payload.get("format")
    if document_format not in (None, FORMAT_NAME):
        raise ExchangeError("Это не файл обмена LifeGraph.")

    if "formatVersion" in payload:
        if document_format != FORMAT_NAME:
            raise ExchangeError("В файле не указан формат LifeGraph.")
        version = payload.get("formatVersion")
        if type(version) is not int or version != FORMAT_VERSION:
            raise ExchangeError(
                f"Версия формата JSON {version!r} не поддерживается. "
                f"Поддерживается версия {FORMAT_VERSION}."
            )

        manifest = payload.get("manifest")
        data = payload.get("data")
        if not isinstance(manifest, dict) or not isinstance(data, dict):
            raise ExchangeError("В файле отсутствует манифест или раздел data.")

        core_version = manifest.get("coreFormatVersion")
        if type(core_version) is not int or core_version not in SUPPORTED_CORE_FORMAT_VERSIONS:
            raise ExchangeError(
                f"Версия формата основных данных {core_version!r} не поддерживается."
            )
        core = data.get("core")
        module_data = data.get("modules")
        module_ids = manifest.get("modules")
        if not isinstance(core, dict):
            raise ExchangeError("Раздел data.core должен быть объектом.")
        if core_version >= 2 and "thoughtFields" not in core:
            raise ExchangeError("В data.core отсутствует обязательный раздел thoughtFields.")
        if core_version >= 3 and "thoughtFieldMemberships" not in core:
            raise ExchangeError(
                "В data.core отсутствует обязательный раздел thoughtFieldMemberships."
            )
        if not isinstance(module_data, dict):
            raise ExchangeError("Раздел data.modules должен быть объектом.")
        _validate_core(core, strict=True, core_version=core_version)

        if core_version == 2:
            field_ids = {field["id"] for field in core.get("thoughtFields", [])}
            if len(field_ids) != len(core.get("thoughtFields", [])):
                raise ExchangeError("В файле повторяются идентификаторы полей мыслей.")
            memberships = []
            for thought in core.get("inbox", []):
                field_id = thought.get("thoughtFieldId")
                if field_id is None:
                    continue
                if not isinstance(field_id, str) or field_id not in field_ids:
                    raise ExchangeError("Запись ссылается на отсутствующее поле мыслей.")
                thought_id = thought.get("id")
                if not isinstance(thought_id, str) or not thought_id:
                    raise ExchangeError("Каждая мысль в старом файле должна иметь идентификатор.")
                memberships.append({"thoughtId": thought_id, "fieldId": field_id})
                thought.pop("thoughtFieldId", None)
            core["thoughtFieldMemberships"] = memberships
        elif core_version == 3:
            if any("thoughtFieldId" in thought for thought in core.get("inbox", [])):
                raise ExchangeError(
                    "В формате core v3 принадлежность к ПМ должна храниться в thoughtFieldMemberships."
                )

        try:
            modules.validate_exchange_sections(module_data, module_ids)
        except repo.ValidationError as exc:
            raise ExchangeError(str(exc)) from exc
        return {
            "core": core,
            "modules": module_data,
            "module_ids": list(module_ids),
            "legacy": False,
        }

    # Legacy format: {"format":"lifegraph","schemaVersion":2,...}.
    legacy_version = payload.get("schemaVersion")
    if legacy_version is not None and (
        type(legacy_version) is not int or legacy_version not in LEGACY_SCHEMA_VERSIONS
    ):
        raise ExchangeError(
            f"Устаревшая версия JSON {legacy_version!r} не поддерживается."
        )

    core = {
        key: value
        for key, value in payload.items()
        if key not in {"format", "schemaVersion", "exported", "exportedAt", "finance"}
    }
    _validate_core(core)

    fields = core.get("thoughtFields", [])
    if not isinstance(fields, list):
        raise ExchangeError("Раздел thoughtFields должен быть списком.")
    field_ids = set()
    for field in fields:
        if not isinstance(field, dict) or not isinstance(field.get("id"), str) or not field["id"]:
            raise ExchangeError("Некорректное поле мыслей в старом файле обмена.")
        if field["id"] in field_ids:
            raise ExchangeError("В файле повторяются идентификаторы полей мыслей.")
        field_ids.add(field["id"])

    memberships = list(core.get("thoughtFieldMemberships") or [])
    for thought in core.get("inbox", []):
        field_id = thought.get("thoughtFieldId")
        if field_id is None:
            continue
        if not isinstance(field_id, str) or field_id not in field_ids:
            raise ExchangeError("Запись ссылается на отсутствующее поле мыслей.")
        memberships.append({"thoughtId": thought.get("id"), "fieldId": field_id})
        thought.pop("thoughtFieldId", None)
    core["thoughtFieldMemberships"] = memberships
    _validate_core(core, core_version=3)

    module_data = {}
    module_ids = []
    if "finance" in payload:
        module_data["finance"] = payload["finance"]
        module_ids.append("finance")
    try:
        modules.validate_exchange_sections(module_data, module_ids)
    except repo.ValidationError as exc:
        raise ExchangeError(str(exc)) from exc

    return {
        "core": core,
        "modules": module_data,
        "module_ids": module_ids,
        "legacy": True,
    }


def _validate_core(
    core: dict[str, Any], *, strict: bool = False, core_version: int = CORE_FORMAT_VERSION
) -> None:
    # The versioned core contract is intentionally allow-listed. When a future
    # build adds a persisted field, it must bump CORE_FORMAT_VERSION; an older
    # importer then rejects it rather than silently dropping newer data.
    if strict:
        allowed = {
            "version", "nodes", "edges", "checks", "metricValues", "journal",
            "discoveries", "inbox", "thoughtBranches", "thoughtEvents",
            "thoughtLinks", "reviews", "log", "settings",
        }
        if core_version >= 2:
            allowed.add("thoughtFields")
        if core_version >= 3:
            allowed.add("thoughtFieldMemberships")
        unknown = sorted(set(core) - allowed)
        if unknown:
            raise ExchangeError(
                "Файл содержит поля основных данных, неизвестные этой версии LifeGraph: "
                + ", ".join(unknown)
                + ". Обновите LifeGraph перед импортом."
            )
    required = ("nodes", "edges")
    for key in required:
        if not isinstance(core.get(key), list):
            raise ExchangeError(f"В файле нет обязательного списка {key}.")

    expected = {
        "checks": dict,
        "metricValues": dict,
        "journal": dict,
        "discoveries": list,
        "inbox": list,
        "thoughtBranches": list,
        "thoughtEvents": list,
        "thoughtLinks": list,
        "reviews": dict,
        "log": list,
        "settings": dict,
    }
    if core_version >= 2:
        expected["thoughtFields"] = list
    if core_version >= 3:
        expected["thoughtFieldMemberships"] = list
    for key, expected_type in expected.items():
        if key in core and not isinstance(core[key], expected_type):
            label = "объектом" if expected_type is dict else "списком"
            raise ExchangeError(f"Раздел data.core.{key} должен быть {label}.")

    collections = ["nodes", "edges", "discoveries", "inbox",
                   "thoughtBranches", "thoughtEvents", "thoughtLinks", "log"]
    if core_version >= 2:
        collections.append("thoughtFields")
    if core_version >= 3:
        collections.append("thoughtFieldMemberships")
    for key in collections:
        value = core.get(key, [])
        if any(not isinstance(item, dict) for item in value):
            raise ExchangeError(f"Каждый элемент data.core.{key} должен быть объектом.")
    for field in core.get("thoughtFields", []):
        title = field.get("title")
        if (not isinstance(field.get("id"), str) or not field["id"]
                or not isinstance(title, str) or not title.strip() or len(title.strip()) > 120
                or type(field.get("created")) is not int
                or type(field.get("updated")) is not int
                or not 0 < field["created"] <= field["updated"]):
            raise ExchangeError("Некорректное поле мыслей в data.core.thoughtFields.")

    metric_values = core.get("metricValues", {})
    if any(not isinstance(values, dict) for values in metric_values.values()):
        raise ExchangeError("Каждая группа data.core.metricValues должна быть объектом.")

    checks = core.get("checks", {})
    if any(not isinstance(item, dict) for item in checks.values()):
        raise ExchangeError("Каждый элемент data.core.checks должен быть объектом.")

    journal = core.get("journal", {})
    if any(not isinstance(item, dict) for item in journal.values()):
        raise ExchangeError("Каждая запись data.core.journal должна быть объектом.")

    reviews = core.get("reviews", {})
    if any(not isinstance(item, (dict, list, str, int, float, bool, type(None)))
           for item in reviews.values()):
        raise ExchangeError("Некорректное значение в data.core.reviews.")

    if core_version >= 3:
        thought_ids = set()
        for thought in core.get("inbox", []):
            ident = thought.get("id")
            if not isinstance(ident, str) or not ident:
                raise ExchangeError("Каждая мысль должна иметь идентификатор.")
            thought_ids.add(ident)
        field_ids = {field["id"] for field in core.get("thoughtFields", [])}
        seen_memberships = set()
        for membership in core.get("thoughtFieldMemberships", []):
            thought_id = membership.get("thoughtId")
            field_id = membership.get("fieldId")
            if (not isinstance(thought_id, str) or not thought_id
                    or not isinstance(field_id, str) or not field_id):
                raise ExchangeError("Каждая привязка ПМ должна содержать thoughtId и fieldId.")
            key = (thought_id, field_id)
            if key in seen_memberships:
                raise ExchangeError("В файле повторяется привязка мысли к ПМ.")
            seen_memberships.add(key)
            if thought_id not in thought_ids:
                raise ExchangeError("Привязка ссылается на отсутствующую мысль.")
            if field_id not in field_ids:
                raise ExchangeError("Привязка ссылается на отсутствующее поле мыслей.")
