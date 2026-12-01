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


def main() -> None:
    ap = argparse.ArgumentParser(description="LifeGraph — локальный сервер")
    ap.add_argument("--host", default="127.0.0.1", help="адрес (по умолчанию только этот компьютер)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", help="папка данных (по умолчанию data/ в проекте)")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--cloud-sync", action="store_true", help="обмен базой до запуска и после штатной остановки")
    args = ap.parse_args()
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

    from lifegraph import cloud_sync

    try:
        with cloud_sync.local_lock(cfg):
            # One password per session; it is not saved or passed as an argument.
            exchange = None
            if args.cloud_sync:
                settings = cloud_sync.read_json(cloud_sync.folder_config(cfg))
                if not settings.get("folder"):
                    raise cloud_sync.SyncError("Сначала настройте синхронизацию: sync.bat setup.")
                folder = Path(settings["folder"])
                if not cloud_sync.baseline_path(cfg).is_file():
                    raise cloud_sync.SyncError("Сначала подключите этот ПК к общей истории через sync.bat.")
                print("Убедитесь, что облачный клиент завершил загрузку общей папки.")
                password = getpass.getpass("Пароль общей истории: ")
                def exchange():
                    return cloud_sync.synchronize(cfg, folder, password, socket.gethostname())
                print("Перед запуском:", exchange())
            if not args.no_browser:
                threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
            app = create_app(cfg)
            app.state.cloud_sync_session = exchange is not None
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
                    print("Локальная база сохранена. Не заменяйте её; проверьте общую историю через sync.bat.", file=sys.stderr)
                    sys.exit(1)
    except (cloud_sync.SyncError, OSError, ValueError, sqlite3.Error) as e:
        print("Запуск/синхронизация остановлены:", e, file=sys.stderr)
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        print("\nСеанс прерван. При необходимости выполните sync.bat после остановки сервера.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
