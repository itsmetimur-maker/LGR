"""Настройки конкретного компьютера (не синхронизируются): data/device.json.

Настройки ИИ и интерфейса принадлежат устройству, а не общей модели LifeGraph.
"""
from __future__ import annotations

import json
from copy import deepcopy

from .config import Config

OVERVIEW_BLOCK_IDS = ("quick-entry", "quick-action", "goals", "inbox")
DEFAULT_OVERVIEW_LAYOUT = ("quick-action", "goals", "quick-entry", "inbox")


def normalize_overview_layout(value) -> list[str]:
    """Return a complete, duplicate-free order of the supported Overview blocks."""
    if not isinstance(value, list):
        return list(DEFAULT_OVERVIEW_LAYOUT)
    result = []
    for item in value:
        if item in OVERVIEW_BLOCK_IDS and item not in result:
            result.append(item)
    return result + [item for item in DEFAULT_OVERVIEW_LAYOUT if item not in result]


DEFAULTS = {
    "name": "",
    "ai": {
        "mode": "auto",                       # auto — включить, если Ollama доступна; on; off
        "url": "http://127.0.0.1:11434",
        "model": "qwen3:8b",
        "embedModel": "bge-m3",
        "embedOnCpu": True,                   # модель поиска — на процессоре, видеокарта остаётся основной модели
        "keepAlive": "5m",                    # сколько держать модель в видеопамяти после ответа
        "numCtx": 8192,                       # окно контекста модели, токенов
        "timeout": 300,                       # секунд на один ответ
        "library": True,                      # использовать библиотеку знаний
        "web": False,                         # поиск в интернете (по умолчанию выключен)
        "webProvider": "wikipedia",           # wikipedia | duckduckgo
        "webBase": "",                        # для тестов: адрес вместо настоящего сайта
        "autoSuggest": True,                  # периодически предлагать структурные улучшения
        "autoSuggestIntervalDays": 1,          # 1, 3, 7, 14 или 30 дней
        "autoDaily": True,                     # короткий фоновый анализ новых записей
    },
    "ui": {
        "overviewLayout": list(DEFAULT_OVERVIEW_LAYOUT),
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(cfg: Config) -> dict:
    p = cfg.data_dir / "device.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return _merge(DEFAULTS, raw) if isinstance(raw, dict) else deepcopy(DEFAULTS)
    except (OSError, ValueError):
        return deepcopy(DEFAULTS)


def save(cfg: Config, data: dict) -> dict:
    cfg.ensure()
    merged = _merge(load(cfg), data)
    if not isinstance(merged.get("ai"), dict):
        merged["ai"] = deepcopy(DEFAULTS["ai"])
    if not isinstance(merged.get("ui"), dict):
        merged["ui"] = deepcopy(DEFAULTS["ui"])
    a = merged["ai"]
    if a["mode"] not in ("auto", "on", "off"):
        raise ValueError("Режим ИИ: auto, on или off")
    if a["webProvider"] not in ("wikipedia", "duckduckgo"):
        raise ValueError("Источник поиска: wikipedia или duckduckgo")
    for k in ("library", "web", "autoSuggest", "autoDaily"):
        a[k] = bool(a[k])
    try:
        interval = int(a.get("autoSuggestIntervalDays", 1))
    except (TypeError, ValueError):
        raise ValueError("Периодичность анализа ИИ: 1, 3, 7, 14 или 30 дней") from None
    if interval not in (1, 3, 7, 14, 30):
        raise ValueError("Периодичность анализа ИИ: 1, 3, 7, 14 или 30 дней")
    a["autoSuggestIntervalDays"] = interval
    a["numCtx"] = max(2048, min(int(a["numCtx"]), 32768))
    a["timeout"] = max(30, min(int(a["timeout"]), 1800))
    merged["ui"]["overviewLayout"] = normalize_overview_layout(
        merged["ui"].get("overviewLayout")
    )
    path = cfg.data_dir / "device.json"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.replace(path)
    return merged


def ui_load(cfg: Config) -> dict:
    """Expose only the UI preferences needed by the browser."""
    ui = load(cfg).get("ui")
    return {"overviewLayout": normalize_overview_layout(
        ui.get("overviewLayout") if isinstance(ui, dict) else None
    )}


def ui_save(cfg: Config, data: dict) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("overviewLayout"), list):
        raise ValueError("Порядок блоков Обзора должен быть списком.")
    saved = save(cfg, {"ui": {"overviewLayout": data["overviewLayout"]}})
    return {"overviewLayout": saved["ui"]["overviewLayout"]}


def preserve_legacy_overview_layout(conn, cfg: Config) -> bool:
    """Move the legacy shared DB property to device.json before migration 019 removes it."""
    row = conn.execute("SELECT value FROM settings WHERE key='app'").fetchone()
    if not row:
        return False
    try:
        app_settings = json.loads(row[0])
    except (TypeError, ValueError):
        return False
    if not isinstance(app_settings, dict) or not isinstance(app_settings.get("overviewLayout"), list):
        return False

    path = cfg.data_dir / "device.json"
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(
                "Не удалось перенести порядок блоков Обзора: файл device.json повреждён."
            ) from exc
        if not isinstance(raw, dict):
            raise ValueError(
                "Не удалось перенести порядок блоков Обзора: корень device.json должен быть объектом."
            )
        if (
            isinstance(raw.get("ui"), dict)
            and isinstance(raw["ui"].get("overviewLayout"), list)
        ):
            return False

    save(cfg, {"ui": {"overviewLayout": app_settings["overviewLayout"]}})
    return True
