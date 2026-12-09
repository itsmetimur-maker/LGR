"""Обмен зашифрованными снимками LGR через папку облачного клиента."""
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
    parser.add_argument("command", nargs="?", choices=("setup", "init", "adopt", "sync", "migrate", "cleanup-legacy", "devices", "retire-device", "forget"), default="sync")
    parser.add_argument("target_device", nargs="?", help="ID устройства для команды retire-device")
    parser.add_argument("--data", type=Path, help="Та же папка данных, что при запуске LifeGraph")
    args = parser.parse_args()
    cfg = Config(args.data or default_data_dir())
    try:
        with sync.local_lock(cfg):
            if args.command == "forget":
                cloud_secret.forget(cfg)
                print("Сохранённый пароль удалён. Общая история и база не изменены.")
                return 0
            if args.command == "setup":
                print("Укажите отдельную локальную папку облачного клиента (Яндекс Диск, Google Диск или Dropbox).")
                folder = input("Путь к папке: ").strip().strip('"')
                if not folder:
                    raise sync.SyncError("Папка не указана.")
                sync.configure(cfg, Path(folder))
                print("Папка настроена. Пароль будет запрашиваться при обмене.")
                return 0
            db.migrate(cfg)

            settings = sync.read_json(sync.folder_config(cfg))
            if not settings.get("folder"):
                raise sync.SyncError("Сначала выполните sync.bat setup.")
            folder = Path(settings["folder"])
            print("Локальная база:", cfg.db_path)
            print("Общая папка:", folder)
            print("Убедитесь, что облачный клиент закончил загрузку предыдущих снимков.")
            if args.command == "init":
                print("Будет создана начальная общая версия из этой локальной базы.")
            elif args.command == "adopt":
                print("ВНИМАНИЕ: текущая локальная база будет заменена облачной с сохранением резервной копии.")
                print("Независимые изменения двух баз не объединяются. Используйте только после их сравнения.")
            elif args.command == "migrate":
                print("Будет создан инкрементальный журнал в постоянном файле.")
                print("Перед миграцией оба компьютера должны быть обновлены и синхронизированы.")
                print("Старые снимки останутся в папке Dropbox.")
            elif args.command == "cleanup-legacy":
                print("Будет удалена старая цепочка снимков и резервные копии прежнего формата из общей папки.")
                print("Операция разрешается только после подтверждения получения изменений обоими компьютерами.")
                print("Текущая база и постоянный инкрементальный файл сохраняются.")
            elif args.command == "devices":
                print("Будет показан реестр устройств, время последней активности и отставание подтверждений.")
            elif args.command == "retire-device":
                if not args.target_device:
                    raise sync.SyncError("Укажите ID устройства: sync.bat retire-device <ID>")
                print("Будет отключено устройство:", args.target_device)
                print("Его старые события останутся в истории, но новые публикации будут запрещены.")
            if args.command in ("init", "adopt", "migrate", "cleanup-legacy", "retire-device"):
                expected = ("ОТКЛЮЧИТЬ " + args.target_device) if args.command == "retire-device" else "ДА"
                if input(f"Для подтверждения введите {expected}: ").strip().casefold() != expected.casefold():
                    print("Отменено. Данные не изменены.")
                    return 0
            saved = cloud_secret.load(cfg) if args.command in ("sync", "migrate", "cleanup-legacy", "devices", "retire-device") else None
            password = saved if saved is not None else getpass.getpass("Пароль общей истории (минимум 12 символов): ")
            if args.command == "init":
                if password != getpass.getpass("Повторите пароль: "):
                    raise sync.SyncError("Пароли не совпадают.")
            if args.command == "migrate":
                from lifegraph.incremental_sync import migrate
                result = migrate(cfg, folder, password, socket.gethostname())
            elif args.command == "cleanup-legacy":
                from lifegraph.incremental_sync import cleanup_legacy
                result = cleanup_legacy(cfg, folder, password, socket.gethostname())
            elif args.command == "devices":
                from lifegraph.incremental_sync import device_status
                rows = device_status(folder, password)
                if not rows:
                    print("В журнале нет зарегистрированных устройств.")
                for item in rows:
                    lag = ", ".join(f"{key}: −{value}" for key, value in item["pending"].items()) or "нет"
                    print(
                        f"{item['status'].upper()} | {item['id']} | "
                        f"последняя активность: {item['lastSeen'] or 'неизвестно'} | "
                        f"отставание: {lag}"
                    )
                print(f"Обязательный минимум активных устройств: {rows[0]['requiredDeviceCount'] if rows else '—'}")
                return 0
            elif args.command == "retire-device":
                from lifegraph.incremental_sync import retire_device
                result = retire_device(cfg, folder, password, socket.gethostname(), args.target_device)
            else:
                result = sync.synchronize(cfg, folder, password, socket.gethostname(),
                                          initialize=args.command == "init", adopt=args.command == "adopt")
            print(result)
            return 0
    except (sync.SyncError, OSError, ValueError, RuntimeError, sqlite3.Error) as e:
        print("Синхронизация остановлена:", e, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nОтменено.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
