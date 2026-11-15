"""Настройки конкретного компьютера (не синхронизируются): data/device.json.

ИИ на домашнем ПК включён, на рабочем — выключен; поэтому это не общие настройки в базе.
"""
from __future__ import annotations

import json
from copy import deepcopy

from .config import Config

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
}


def _merge(base: dict, over: dict) -> dict:
    out = deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(cfg: Config) -> dict:
    p = cfg.data_dir / "device.json"
    try:
        return _merge(DEFAULTS, json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return deepcopy(DEFAULTS)


def save(cfg: Config, data: dict) -> dict:
    cfg.ensure()
    merged = _merge(load(cfg), data)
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
    (cfg.data_dir / "device.json").write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged
