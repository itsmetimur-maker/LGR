"""Trusted bundled modules and their versioned data-exchange adapters.

Each module owns the export/import representation of its data. The application
server does not need to know the module's SQL tables or schema.
"""
from __future__ import annotations

from ..repo import ValidationError
from . import finance

MODULES = {finance.ID: finance}
MERGE_TABLES = tuple(t for module in MODULES.values() for t in module.TABLES)


def manifests():
    return [module.MANIFEST for module in MODULES.values()]


def validate(conn):
    for module in MODULES.values():
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (module.TABLES[0],),
        ).fetchone():
            module.validate(conn)


def export_data(conn):
    """Export each registered module through its own stable JSON contract."""
    result = {}
    for module_id, module in MODULES.items():
        exporter = getattr(module, "export_data", None)
        if not callable(exporter):
            raise RuntimeError(
                f"Модуль {module_id!r} не реализует export_data()."
            )
        result[module_id] = exporter(conn)
    return result


def validate_exchange_sections(payloads, module_ids):
    """Validate the module manifest before creating a restore point or writing."""
    if not isinstance(payloads, dict):
        raise ValidationError("Раздел modules должен быть объектом.")
    if not isinstance(module_ids, list) or any(
        not isinstance(item, str) or not item for item in module_ids
    ):
        raise ValidationError("Некорректный список модулей в манифесте JSON.")
    if len(module_ids) != len(set(module_ids)):
        raise ValidationError("В манифесте JSON повторяются идентификаторы модулей.")
    if set(payloads) != set(module_ids):
        raise ValidationError(
            "Состав модулей в манифесте не совпадает с содержимым JSON."
        )

    unknown = sorted(set(module_ids) - set(MODULES))
    if unknown:
        raise ValidationError(
            "Эта версия LifeGraph не поддерживает модули из файла: "
            + ", ".join(unknown)
            + ". Обновите LifeGraph перед импортом."
        )
    for module_id in module_ids:
        module = MODULES[module_id]
        if not callable(getattr(module, "replace_export_data", None)):
            raise ValidationError(
                f"Модуль {module_id!r} не поддерживает импорт JSON."
            )


def replace_export_data(conn, payloads, module_ids):
    """Restore only the modules explicitly present in the exchange manifest.

    Missing modules are deliberately left untouched. This lets a newer version
    add a module without making older exports destructive to that module's data.
    """
    validate_exchange_sections(payloads, module_ids)
    restored = {}
    for module_id in module_ids:
        restored[module_id] = MODULES[module_id].replace_export_data(
            conn, payloads[module_id]
        )
    return restored
