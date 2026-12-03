"""Запуск LifeGraph: поднимает локальный сервер и открывает приложение в браузере.

    python backend/run.py                 # обычный запуск
    python backend/run.py --no-browser    # без открытия браузера
    python backend/run.py --port 8800 --data D:\\LifeGraphData
"""
from __future__ import annotations

import argparse
import getpass
import ipaddress
import logging
import os
import socket
import sqlite3
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lifegraph import VERSION  # noqa: E402


def is_loopback_host(host: str) -> bool:
    """Разрешает только loopback; удалённый API пока не имеет аутентификации."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"


def port_busy(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def open_when_ready(url: str) -> None:
    for _ in range(50):
        try:
            with urllib.request.urlopen(url + "api/health", timeout=1) as r:
                if r.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            time.sleep(0.2)


def prepare_cloud_session(cfg, *, interactive_setup: bool, remember_password: bool = False):
    """Run first connection under the local lock; return a session exchange function.

    Never adopt an independent local database automatically. The ordinary launcher
    remains available if the user chooses to stop or a cloud exchange fails.
    """
    from lifegraph import cloud_secret, cloud_sync

    settings = cloud_sync.read_json(cloud_sync.folder_config(cfg))
    linked = cloud_sync.baseline_path(cfg).is_file()
    if not settings.get("folder"):
        if not interactive_setup or linked:
            raise cloud_sync.SyncError("Сначала настройте синхронизацию: sync.bat setup.")
        print("\nПервое подключение LifeGraph к облачной папке.")
        print("Создайте отдельную папку LifeGraph-Sync в Яндекс Диске, Google Диске или Dropbox.")
        print("Она должна быть доступна локально на обоих ПК; рабочая база остаётся вне облака.")
        path = input("Полный путь к облачной папке (Enter — отмена): ").strip().strip('"')
        if not path:
            raise cloud_sync.SyncError("Подключение отменено. База не изменена.")
        folder = Path(path).expanduser()
        if not folder.is_absolute():
            raise cloud_sync.SyncError("Укажите полный абсолютный путь к папке.")
        cloud_sync.configure(cfg, folder)
        settings = cloud_sync.read_json(cloud_sync.folder_config(cfg))
    folder = Path(settings["folder"])
    print("Общая папка:", folder)
    if not folder.is_dir():
        raise cloud_sync.SyncError("Облачная папка недоступна. Проверьте клиент облачного диска.")
    initialize = False
    if not linked:
        if not interactive_setup:
            raise cloud_sync.SyncError("Сначала подключите этот ПК к общей истории через sync.bat.")
        print("\n1 — Создать общую историю из базы этого компьютера.")
        print("2 — Подключиться к истории, созданной на другом компьютере.")
        print("Enter — отменить подключение.")
        choice = input("Выбор: ").strip()
        if choice not in ("1", "2"):
            raise cloud_sync.SyncError("Подключение отменено. База не изменена.")
        initialize = choice == "1"
        if initialize:
            print("Локальная база:", cfg.db_path)
            print("Создавайте общую историю только на ПК с выбранной основной базой.")
            if not cfg.db_path.is_file():
                raise cloud_sync.SyncError("Локальной базы нет. Сначала создайте её обычным запуском LGR.")
            if input("Подтвердите создание общей истории (ДА): ").strip().casefold() != "да":
                raise cloud_sync.SyncError("Создание общей истории отменено.")
        else:
            print("При отличающихся базах будет выполнено безопасное объединение. При конфликте обе базы сохранятся.")
    print("Убедитесь, что облачный клиент завершил загрузку общей папки.")
    if interactive_setup and not linked:
        if input("Облачная папка полностью загружена? (ДА): ").strip().casefold() != "да":
            raise cloud_sync.SyncError("Подключение отменено до завершения загрузки.")
    saved = cloud_secret.load(cfg) if linked else None
    password = saved if saved is not None else getpass.getpass("Пароль общей истории: ")
    if initialize and password != getpass.getpass("Повторите пароль: "):
        raise cloud_sync.SyncError("Пароли не совпадают.")
    device = socket.gethostname()
    print("Перед запуском:", cloud_sync.synchronize(cfg, folder, password, device, initialize=initialize))
    if saved is None and remember_password and cloud_secret.supported():
        if input("Запомнить пароль для текущего пользователя Windows? (ДА/нет): ").strip().casefold() == "да":
            try:
                cloud_secret.save(cfg, password)
                print("Пароль защищён средствами Windows. Повторный ввод не потребуется.")
            except (cloud_sync.SyncError, OSError):
                print("Не удалось запомнить пароль; обмен выполнен. В следующий раз пароль будет запрошен.", file=sys.stderr)

    exchange_lock = threading.Lock()

    def exchange(*, publish_only=False):
        with exchange_lock:
            return cloud_sync.synchronize(cfg, folder, password, device, publish_only=publish_only)

    return exchange


def main() -> None:
    ap = argparse.ArgumentParser(description="LifeGraph — локальный сервер")
    ap.add_argument("--host", default="127.0.0.1", help="адрес (по умолчанию только этот компьютер)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", help="папка данных (по умолчанию data/ в проекте)")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--local-only", action="store_true", help="явно отключить автоматический обмен на этот сеанс")
    ap.add_argument("--cloud-sync", action="store_true", help="обмен базой до запуска и после штатной остановки")
    ap.add_argument("--cloud-setup", action="store_true", help="интерактивное первичное подключение в режиме обмена")
    ap.add_argument("--remember-cloud-password", action="store_true", help="предложить запомнить пароль в Windows")
    args = ap.parse_args()
    if args.local_only and args.cloud_sync:
        ap.error("--local-only несовместим с --cloud-sync")
    if args.cloud_setup and not args.cloud_sync:
        ap.error("--cloud-setup требует --cloud-sync")
    if not is_loopback_host(args.host):
        ap.error("удалённый запуск запрещён: API пока не защищён аутентификацией; используйте 127.0.0.1 или localhost")

    if args.data:
        os.environ["LIFEGRAPH_DATA"] = args.data
    url = f"http://{args.host}:{args.port}/"

    if port_busy(args.host, args.port):
        try:
            with urllib.request.urlopen(url + "api/health", timeout=2) as r:
                if b"LifeGraph" in r.read():
                    if args.cloud_sync:
                        print("Сначала остановите уже запущенный сервер LGR. Новый обмен не выполнен.", file=sys.stderr)
                        sys.exit(1)
                    print(f"LifeGraph уже запущен: {url}")
                    if not args.no_browser:
                        webbrowser.open(url)
                    return
        except OSError:
            pass
        print(f"Порт {args.port} занят другой программой. Запустите с другим портом: --port 8800")
        sys.exit(1)

    import uvicorn
    from lifegraph.app import create_app
    from lifegraph.config import Config, default_data_dir

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    cfg = Config(default_data_dir())
    print(f"LifeGraph {VERSION}")
    print(f"Данные:   {cfg.data_dir}")
    print(f"Адрес:    {url}")
    print("Остановить сервер: Ctrl+C или закрыть это окно.\n")

    from lifegraph import cloud_sync, cloud_secret, manual_snapshot

    try:
        with cloud_sync.local_lock(cfg):
            if manual_snapshot.pending(cfg).exists():
                if args.cloud_sync:
                    raise cloud_sync.SyncError("Подготовлен ручной импорт. Запустите start.bat для его применения.")
                try:
                    print(manual_snapshot.apply_pending(cfg))
                except (cloud_sync.SyncError, OSError, sqlite3.Error, ValueError) as e:
                    # Do not continue if a rollback itself could not be verified.
                    if "Ошибка восстановления" in str(e):
                        raise
                    print("Ручной импорт не выполнен:", e, file=sys.stderr)
            # A previously connected Windows PC starts exchange even via start.bat.
            # First setup and password storage remain explicit; never prompt on an ordinary start.
            exchange = None
            auto_linked = (not args.local_only and cloud_sync.baseline_path(cfg).is_file()
                           and not manual_snapshot.pending(cfg).exists())
            if auto_linked:
                try:
                    password = cloud_secret.load(cfg)
                    settings = cloud_sync.read_json(cloud_sync.folder_config(cfg))
                    if password is None or not settings.get("folder"):
                        if args.cloud_sync:
                            exchange = prepare_cloud_session(cfg, interactive_setup=args.cloud_setup,
                                                             remember_password=args.remember_cloud_password)
                        else:
                            cloud_sync.record_status(cfg, "error", "Автоматический обмен не настроен: один раз запустите start-sync.bat и сохраните пароль.")
                    else:
                        folder = Path(settings["folder"])
                        exchange_lock = threading.Lock()
                        def exchange(*, publish_only=False):
                            with exchange_lock:
                                return cloud_sync.synchronize(cfg, folder, password, socket.gethostname(),
                                                              publish_only=publish_only)
                        try:
                            print("Перед запуском:", exchange())
                        except (cloud_sync.SyncError, OSError, ValueError, sqlite3.Error) as e:
                            if "Ошибка восстановления" in str(e) or not cfg.db_path.is_file():
                                raise
                            print("Обмен отложен; локальная база доступна:", e, file=sys.stderr)
                except (cloud_sync.SyncError, OSError, ValueError, sqlite3.Error) as e:
                    if args.cloud_sync or "Ошибка восстановления" in str(e) or not cfg.db_path.is_file():
                        raise
                    cloud_sync.record_status(cfg, "error", "Не удалось подключить автоматический обмен. Локальная база сохранена.")
                    print("Автоматический обмен недоступен:", e, file=sys.stderr)
            elif args.cloud_sync:
                exchange = prepare_cloud_session(cfg, interactive_setup=args.cloud_setup, remember_password=args.remember_cloud_password)
            if not args.no_browser:
                threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
            app = create_app(cfg)
            app.state.cloud_sync_session = exchange is not None
            if exchange is not None:
                app.state.cloud_publish = lambda: exchange(publish_only=True)
                app.state.cloud_auto_publish = app.state.cloud_publish
            try:
                uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
            except KeyboardInterrupt:
                # Newer Uvicorn may re-raise SIGINT after graceful lifespan shutdown.
                # Only exchange if shutdown really completed.
                if not getattr(app.state, "graceful_shutdown", False):
                    raise
            if exchange is not None:
                try:
                    print("После завершения:", exchange())
                    print("Дождитесь окончания передачи файлов облачным клиентом, прежде чем работать на другом ПК.")
                except (cloud_sync.SyncError, OSError, ValueError, sqlite3.Error) as e:
                    print("Обмен после завершения не выполнен:", e, file=sys.stderr)
                    print("Локальная база сохранена. При следующем запуске обмен будет повторён.", file=sys.stderr)
                    if "Ошибка восстановления" in str(e):
                        sys.exit(1)
    except (cloud_sync.SyncError, OSError, ValueError, sqlite3.Error) as e:
        print("Запуск/синхронизация остановлены:", e, file=sys.stderr)
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        print("\nСеанс прерван. При необходимости выполните sync.bat после остановки сервера.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
