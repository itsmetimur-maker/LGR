"""Запуск LifeGraph в локальном режиме или с Dropbox API."""
from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lifegraph import VERSION  # noqa: E402


def is_loopback_host(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"


def port_busy(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def open_when_ready(url: str) -> None:
    for _ in range(50):
        try:
            with urllib.request.urlopen(url + "api/health", timeout=1) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            time.sleep(0.2)




def main() -> None:
    parser = argparse.ArgumentParser(description="LifeGraph — локальный сервер")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", help="Папка локальных данных")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--provider-sync", action="store_true",
                        help="Прямой обмен через Dropbox API с серверной проверкой версии")
    args = parser.parse_args()

    if not is_loopback_host(args.host):
        parser.error("Удалённый запуск запрещён: API не имеет аутентификации.")

    if args.data:
        os.environ["LIFEGRAPH_DATA"] = args.data
    url = f"http://{args.host}:{args.port}/"

    if port_busy(args.host, args.port):
        try:
            with urllib.request.urlopen(url + "api/health", timeout=2) as response:
                if response.status == 200 and b"LifeGraph" in response.read():
                    if args.provider_sync:
                        print("Сначала остановите уже запущенный сервер LGR. Обмен не выполнен.", file=sys.stderr)
                        raise SystemExit(1)
                    print(f"LifeGraph уже запущен: {url}")
                    if not args.no_browser:
                        webbrowser.open(url)
                    return
        except OSError:
            pass
        print(f"Порт {args.port} занят другой программой. Используйте --port 8800.", file=sys.stderr)
        raise SystemExit(1)

    import uvicorn
    from lifegraph import cloud_sync, db
    from lifegraph.app import create_app
    from lifegraph.config import Config, default_data_dir

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    cfg = Config(default_data_dir())
    print(f"LifeGraph {VERSION}")
    print(f"Данные:   {cfg.data_dir}")
    print(f"Адрес:    {url}")
    sync_enabled = args.provider_sync
    if args.provider_sync:
        print("Синхронизация: прямой API провайдера с серверной ревизией и подтверждением записи.")
        print("Облачный транспорт: только Dropbox API.")
        print("Локальная библиотека ИИ не передаётся.")
    else:
        print("Облачная синхронизация: выключена (локальный режим).")
        print("Локальный журнал изменений будет сохранён для последующего обмена.")
    print("Остановить сервер: Ctrl+C или закрыть это окно.\n")

    exchange = None
    provider = None
    try:
        # The same per-device lock protects every synchronization mode and
        # prevents a local-only LifeGraph session from racing a provider exchange.
        with cloud_sync.local_lock(cfg):
            db.migrate(cfg)
            if args.provider_sync:
                from lifegraph.storage.session import prepare_provider_session

                exchange, provider = prepare_provider_session(cfg)

            if not args.no_browser:
                threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
            app = create_app(cfg, cloud_sync_enabled=sync_enabled)
            try:
                uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
            except KeyboardInterrupt:
                if not getattr(app.state, "graceful_shutdown", False):
                    raise
            if exchange is not None:
                try:
                    print("\nПосле завершения:", exchange())
                except (cloud_sync.SyncError, OSError, ValueError, RuntimeError) as exc:
                    print("Обмен после завершения не выполнен:", exc, file=sys.stderr)
                    print("Локальная база и журнал изменений сохранены. Повторите обмен после проверки подключения.", file=sys.stderr)
                    raise SystemExit(1)
    except (cloud_sync.SyncError, OSError, ValueError, RuntimeError) as exc:
        print("Запуск/синхронизация остановлены:", exc, file=sys.stderr)
        raise SystemExit(1) from exc
    except (KeyboardInterrupt, EOFError):
        print("\nСеанс прерван. При необходимости выполните синхронизацию после остановки сервера.", file=sys.stderr)
        raise SystemExit(1)
    finally:
        if provider is not None:
            try:
                provider.close()
            except Exception:
                logging.exception("Не удалось корректно закрыть адаптер облачного провайдера.")



if __name__ == "__main__":
    main()
