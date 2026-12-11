"""Ручное управление синхронизацией LifeGraph с атомарной заменой одного снимка."""
from __future__ import annotations

import argparse
import getpass
import socket
import sqlite3
import sys
from pathlib import Path

from lifegraph import cloud_secret, cloud_sync as sync, db
from lifegraph.config import Config, default_data_dir


def main():
    parser = argparse.ArgumentParser(description="Синхронизация базы LifeGraph")
    parser.add_argument(
        "command",
        nargs="?",
        choices=("setup", "sync", "init", "adopt", "status", "forget"),
        default="sync",
    )
    parser.add_argument("--data", type=Path, help="Та же папка данных, что при запуске LifeGraph")
    args = parser.parse_args()
    cfg = Config(args.data or default_data_dir())

    try:
        with sync.local_lock(cfg):
            if args.command == "forget":
                cloud_secret.forget(cfg)
                print("Сохранённый пароль удалён. Общая история и локальная база не изменены.")
                return 0

            if args.command == "setup":
                print("Укажите отдельную папку, синхронизируемую Dropbox или другим облачным клиентом.")
                folder = input("Путь к папке: ").strip().strip('"')
                if not folder:
                    raise sync.SyncError("Папка не указана.")
                sync.configure(cfg, Path(folder))
                print("Папка настроена. Старые файлы синхронизации не изменены.")
                return 0

            if args.command != "status":
                db.migrate(cfg)
            settings = sync.read_json(sync.folder_config(cfg))
            if not settings.get("folder"):
                raise sync.SyncError("Сначала выполните sync.bat setup.")
            folder = Path(settings["folder"])
            target = sync.snapshot_folder(folder)

            if args.command == "status":
                state = sync.status(cfg)
                canonical = target / "lifegraph.lgrsync"
                print("Локальная база:", cfg.db_path)
                print("Файл общей истории:", canonical)
                print("Состояние файла:", "доступен" if canonical.is_file() else "не создан")
                print("Локальная привязка:", "есть" if state["linked"] else "нет")
                print("Последний обмен:", state.get("last", {}).get("message", "не выполнялся"))
                print("Получение Dropbox подтверждено:", "нет (проверяется облачным клиентом)")
                return 0

            if not folder.is_dir():
                raise sync.SyncError("Общая папка недоступна. Проверьте путь и состояние Dropbox.")

            if args.command == "init":
                print("Будет создан или перезаписан один постоянный файл общей истории.")
                print("Сначала убедитесь, что выбранная локальная база содержит все нужные данные.")
            elif args.command == "adopt":
                print("ВНИМАНИЕ: локальная общая часть базы будет заменена данными новой облачной истории.")
                print("Перед заменой будет создана резервная копия локальной базы.")

            if args.command in ("init", "adopt"):
                if input("Для подтверждения введите ДА: ").strip().casefold() != "да":
                    print("Отменено. Данные не изменены.")
                    return 0

            saved = cloud_secret.load(cfg) if args.command == "sync" else None
            password = saved if saved is not None else getpass.getpass(
                "Пароль новой истории (минимум 12 символов): "
            )
            if args.command == "init":
                if password != getpass.getpass("Повторите пароль: "):
                    raise sync.SyncError("Пароли не совпадают.")

            result = sync.synchronize(
                cfg,
                folder,
                password,
                socket.gethostname(),
                initialize=args.command == "init",
                adopt=args.command == "adopt",
            )
            print(result)
            if args.command == "init":
                print("Теперь подключите второй компьютер через start-sync.bat.")
                print("Дождитесь полной передачи файла lifegraph-sync-v1/lifegraph.lgrsync.")
            return 0

    except (sync.SyncError, OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print("Синхронизация остановлена:", exc, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nОтменено.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
