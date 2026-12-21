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
CORE_FORMAT_VERSION = 1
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
    """Validate the envelope and normalize both current and legacy exports.

    Legacy files used a flat root object with schemaVersion and an optional
    top-level finance section. They remain importable for backward compatibility.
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
        if type(core_version) is not int or core_version != CORE_FORMAT_VERSION:
            raise ExchangeError(
                f"Версия формата основных данных {core_version!r} не поддерживается."
            )
        core = data.get("core")
        module_data = data.get("modules")
        module_ids = manifest.get("modules")
        if not isinstance(core, dict):
            raise ExchangeError("Раздел data.core должен быть объектом.")
        if not isinstance(module_data, dict):
            raise ExchangeError("Раздел data.modules должен быть объектом.")
        _validate_core(core)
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

    # Legacy format: {"format":"lifegraph","schemaVersion":2,..., "nodes":...}
    # schemaVersion here was the old JSON export version, not SQLite user_version.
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


def _validate_core(core: dict[str, Any]) -> None:
    if not isinstance(core.get("nodes"), list) or not isinstance(core.get("edges"), list):
        raise ExchangeError("В файле нет обязательных списков nodes и edges.")
