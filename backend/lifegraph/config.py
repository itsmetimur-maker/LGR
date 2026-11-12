"""Пути и настройки сервера.

Папка данных выбирается так:
1. переменная окружения LIFEGRAPH_DATA, если задана;
2. для собранной программы (exe) — %LOCALAPPDATA%\\LifeGraph;
3. при разработке — папка data/ в корне проекта.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def default_data_dir() -> Path:
    env = os.environ.get("LIFEGRAPH_DATA")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "LifeGraph"
    return PROJECT_ROOT / "data"


def frontend_dir() -> Path:
    if getattr(sys, "frozen", False):  # PyInstaller кладёт файлы рядом с exe
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "frontend"
    return PROJECT_ROOT / "frontend"


@dataclass
class Config:
    data_dir: Path
    backups_keep: int = 14

    @property
    def db_path(self) -> Path:
        return self.data_dir / "lifegraph.db"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    def ensure(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
