"""Command-line entry point for the v2 LifeGraph cloud sync prototype.

Run from the repository root:
    python backend/sync_v2.py init --folder "D:\\Dropbox\\LifeGraph-Sync"
    python backend/sync_v2.py exchange --folder "D:\\Dropbox\\LifeGraph-Sync"
"""
from __future__ import annotations

import argparse
import getpass
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

from lifegraph import db
from lifegraph.config import Config, default_data_dir
from lifegraph import incremental_admin as admin
from lifegraph import incremental_engine as engine
from lifegraph import incremental_exchange as exchange
from lifegraph.incremental_lock import process_lock


FIXED_FILENAME = "lifegraph.lgrsync"
CONFLICT_COPY = re.compile(r"(conflict|conflicted|копи[яи]|конфликт)", re.IGNORECASE)


class CliError(RuntimeError):
    """The command cannot safely continue."""


def _config(args: argparse.Namespace) -> Config:
    path = Path(args.data).expanduser() if args.data else default_data_dir()
    cfg = Config(path)
    cfg.ensure()
    return cfg


def _ensure_schema(cfg: Config) -> None:
    latest = max((number for number, _ in db.available_migrations()), default=0)
    if not cfg.db_path.exists():
        db.migrate(cfg)
        return
    with db.reader(cfg) as conn:
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if current < latest:
        db.migrate(cfg)
    elif current > latest:
        raise CliError(
            f"База данных имеет схему {current}, а эта версия программы поддерживает {latest}."
        )


def _folder(args: argparse.Namespace) -> Path:
    if not args.folder:
        raise CliError("Не указана общая папка. Добавьте параметр --folder.")
    folder = Path(args.folder).expanduser()
    if not folder.exists() or not folder.is_dir():
        raise CliError("Общая папка не существует или недоступна: " + str(folder))
    return folder


def _log_path(folder: Path) -> Path:
    fixed = folder / FIXED_FILENAME
    # Any second sync-log file is ambiguous. Dropbox conflict copies do not
    # have one stable naming convention across clients and locales, so do not
    # rely only on words such as "conflicted copy" in the filename.
    extra_logs = [
        item for item in folder.glob("*.lgrsync")
        if item.resolve() != fixed.resolve()
    ]
    if extra_logs:
        names = ", ".join(sorted(item.name for item in extra_logs))
        raise CliError(
            "В общей папке обнаружен дополнительный файл синхронизации: "
            + names
            + ". Автоматический обмен остановлен; проверьте копии вручную."
        )
    return fixed


def _ensure_new_cloud_folder(folder: Path) -> None:
    existing = sorted(folder.glob("lifegraph*.lgrsync"))
    if existing:
        names = ", ".join(item.name for item in existing[:8])
        raise CliError(
            "В папке уже есть файлы прежней или другой синхронизации: "
            + names
            + ". Команда init работает только с новой пустой папкой; существующие файлы сохранены."
        )


def _password(confirm: bool = False) -> str:
    value = getpass.getpass("Пароль шифрования LifeGraph: ")
    if confirm:
        repeated = getpass.getpass("Повторите пароль: ")
        if value != repeated:
            raise CliError("Пароли не совпадают.")
    if len(value) < 12:
        raise CliError("Пароль должен содержать не менее 12 символов.")
    return value


def _print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Инкрементальная зашифрованная синхронизация LifeGraph v2"
    )
    parser.add_argument(
        "--data",
        help="Локальная папка данных LifeGraph (по умолчанию используется стандартная).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="Создать новый облачный файл на основном компьютере.")
    init.add_argument("--folder", required=True, help="Общая папка Dropbox.")

    run = sub.add_parser("exchange", help="Опубликовать и получить изменения.")
    run.add_argument("--folder", required=True, help="Общая папка Dropbox.")

    status = sub.add_parser("status", help="Проверить целостность журнала и подтверждения устройств.")
    status.add_argument("--folder", required=True, help="Общая папка Dropbox.")

    compact = sub.add_parser("compact", help="Уплотнить журнал после подтверждения всеми устройствами.")
    compact.add_argument("--folder", required=True, help="Общая папка Dropbox.")

    adopt = sub.add_parser("adopt", help="Принять новую контрольную точку после уплотнения.")
    adopt.add_argument("--folder", required=True, help="Общая папка Dropbox.")

    retire = sub.add_parser("retire", help="Отключить утратившее актуальность устройство.")
    retire.add_argument("--folder", required=True, help="Общая папка Dropbox.")
    retire.add_argument("--device-id", required=True, help="ID отключаемого устройства.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        folder = _folder(args)
        log_path = _log_path(folder)
        if args.command == "init":
            _ensure_new_cloud_folder(folder)
        password = _password(confirm=args.command == "init")

        if args.command == "status":
            _print(admin.inspect_sync_state(log_path, password))
            return 0

        cfg = _config(args)
        confirmation = None
        if args.command == "retire":
            confirmation = input(
                f"Отключить устройство {args.device_id}? Введите ДА для подтверждения: "
            ).strip()

        # The app holds this same OS lock for its whole lifetime. Acquire it
        # before migrations as well as the sync command, so no schema change
        # can run while the server is using the database.
        with process_lock(cfg):
            _ensure_schema(cfg)

            if args.command == "init":
                result = engine.initialize_log.__wrapped__(cfg, log_path, password)
                _print({
                    "created": True,
                    "file": str(log_path),
                    "file_id": result.file_id,
                    "file_size": result.file_size,
                    "frame_count": result.frame_count,
                    "message": "Первичный файл создан. Дождитесь полной синхронизации Dropbox перед подключением второго компьютера.",
                })
            elif args.command == "exchange":
                _print(exchange.exchange.__wrapped__(cfg, log_path, password))
            elif args.command == "compact":
                _print(admin.compact_log.__wrapped__(cfg, log_path, password))
            elif args.command == "adopt":
                _print(admin.adopt_compacted_log.__wrapped__(cfg, log_path, password))
            elif args.command == "retire":
                _print(admin.retire_device.__wrapped__(
                    cfg, log_path, password, args.device_id, confirmation=confirmation
                ))
            else:
                raise CliError("Неизвестная команда.")
        return 0
    except (CliError, ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        print("Ошибка синхронизации: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
