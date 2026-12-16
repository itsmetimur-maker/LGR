"""Запуск локального LifeGraph с обменом неизменяемыми снимками."""
from __future__ import annotations

import argparse
import getpass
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


def prepare_cloud_session(cfg, *, interactive_setup: bool, remember_password: bool = False):
    """Connect and exchange before server startup; return the post-session exchange."""
    from lifegraph import cloud_secret, cloud_sync
    from lifegraph.config import Config

    settings = cloud_sync.read_json(cloud_sync.folder_config(cfg))
    linked = cloud_sync.snapshot_baseline_path(cfg).is_file()
    if not settings.get("folder"):
        if not interactive_setup or linked:
            raise cloud_sync.SyncError("Сначала настройте синхронизацию командой sync.bat setup.")
        print("\nПервое подключение LifeGraph к общей папке.")
        print("Укажите отдельную папку, синхронизируемую Dropbox, Яндекс Диском или другим облачным клиентом.")
        path = input("Полный путь к существующей локальной папке (Enter — отмена): ").strip().strip('"')
        if not path:
            raise cloud_sync.SyncError("Подключение отменено. Локальная база не изменена.")
        folder = Path(path).expanduser()
        if not folder.is_absolute():
            raise cloud_sync.SyncError("Укажите полный абсолютный путь к папке.")
        cloud_sync.configure(cfg, folder)
        settings = cloud_sync.read_json(cloud_sync.folder_config(cfg))

    folder = Path(settings["folder"])
    if not folder.is_dir():
        raise cloud_sync.SyncError("Общая папка недоступна. Проверьте путь и состояние облачного клиента.")

    initialize = False
    snapshot_folder = cloud_sync.snapshot_folder(folder)
    canonical_snapshot = snapshot_folder / "lifegraph.lgrsync"
    has_snapshots = canonical_snapshot.is_file()
    orphaned_sync_files = (
        sorted(path for path in snapshot_folder.glob("*.lgrsync") if path != canonical_snapshot)
        if snapshot_folder.is_dir() else []
    )
    if not has_snapshots and orphaned_sync_files:
        names = ", ".join(path.name for path in orphaned_sync_files[:3])
        raise cloud_sync.SyncError(
            "Основной файл lifegraph.lgrsync отсутствует, но найдены другие файлы "
            f"синхронизации: {names}. Автоматическая инициализация запрещена."
        )
    legacy_root = (
        (folder / "lifegraph.lgrsync").is_file()
        or any(folder.glob("lifegraph.lgrsync.seg-*"))
    )
    if legacy_root and not has_snapshots:
        print("Обнаружены файлы прежнего протокола синхронизации.")
        print("Они останутся без изменений; новая история будет создана отдельно в:")
        print(" ", snapshot_folder)

    if linked and not has_snapshots:
        raise cloud_sync.SyncError(
            "Локальная привязка новой истории есть, но её облачные снимки не найдены. "
            "Проверьте Dropbox; старая история не изменена."
        )
    if not linked and not has_snapshots:
        if not interactive_setup:
            raise cloud_sync.SyncError("Новая история ещё не создана. Запустите start-sync.bat для первичной настройки.")
        if not cfg.db_path.is_file():
            raise cloud_sync.SyncError("Локальная база не найдена. Сначала запустите LifeGraph обычным способом.")
        print("\n1 — Создать новую общую историю из базы этого компьютера.")
        print("2 — Подключить этот компьютер к уже созданной новой истории.")
        choice = input("Выбор (Enter — отмена): ").strip()
        if choice not in ("1", "2"):
            raise cloud_sync.SyncError("Подключение отменено. Локальная база не изменена.")
        initialize = choice == "1"
        if initialize:
            print("Локальная база:", cfg.db_path)
            if input("Создать новую общую историю из этой базы? Введите ДА: ").strip().casefold() != "да":
                raise cloud_sync.SyncError("Создание общей истории отменено.")
        elif not has_snapshots:
            raise cloud_sync.SyncError(
                "В каталоге новой истории пока нет основного файла. Сначала создайте историю на основном ПК."
            )

    if initialize and not cfg.db_path.is_file():
        raise cloud_sync.SyncError("Локальная база не найдена.")

    print("Общая папка:", folder)
    print("Перед обменом убедитесь, что облачный клиент завершил предыдущую передачу файлов.")
    saved = cloud_secret.load(cfg) if linked else None
    password = saved if saved is not None else getpass.getpass("Пароль общей истории (минимум 12 символов): ")
    if initialize and password != getpass.getpass("Повторите пароль: "):
        raise cloud_sync.SyncError("Пароли не совпадают.")

    device = socket.gethostname()
    print("Перед запуском:", cloud_sync.synchronize(
        cfg, folder, password, device, initialize=initialize
    ))

    if initialize:
        print("Создан основной файл новой общей истории.")
        print("Подключите второй компьютер через start-sync.bat.")
        print("Перед переходом на другой компьютер дождитесь полной передачи файла")
        print("lifegraph-sync-v1/lifegraph.lgrsync в Dropbox.")

    if saved is None and remember_password and cloud_secret.supported():
        if input("Запомнить пароль для текущего пользователя Windows? (ДА/нет): ").strip().casefold() == "да":
            cloud_secret.save(cfg, password)
            print("Пароль защищён средствами Windows и остаётся только на этом компьютере.")

    def exchange():
        return cloud_sync.synchronize(cfg, folder, password, device)

    return exchange


def main() -> None:
    parser = argparse.ArgumentParser(description="LifeGraph — локальный сервер")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", help="Папка локальных данных")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--cloud-sync", action="store_true",
                        help="Совместимый обмен через локальную папку облачного клиента")
    parser.add_argument("--provider-sync", action="store_true",
                        help="Прямой обмен через Dropbox API или Яндекс Диск API с серверной проверкой версии")
    parser.add_argument("--cloud-setup", action="store_true",
                        help="Интерактивная первичная настройка синхронизации")
    parser.add_argument("--remember-cloud-password", action="store_true",
                        help="Предложить защитить пароль средствами Windows DPAPI")
    args = parser.parse_args()

    if args.cloud_setup and not args.cloud_sync:
        parser.error("--cloud-setup требует --cloud-sync")
    if args.cloud_sync and args.provider_sync:
        parser.error("--cloud-sync и --provider-sync нельзя использовать одновременно")
    if not is_loopback_host(args.host):
        parser.error("Удалённый запуск запрещён: API не имеет аутентификации.")

    if args.data:
        os.environ["LIFEGRAPH_DATA"] = args.data
    url = f"http://{args.host}:{args.port}/"

    if port_busy(args.host, args.port):
        try:
            with urllib.request.urlopen(url + "api/health", timeout=2) as response:
                if response.status == 200 and b"LifeGraph" in response.read():
                    if args.cloud_sync or args.provider_sync:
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
    sync_enabled = args.cloud_sync or args.provider_sync
    if args.provider_sync:
        print("Синхронизация: прямой API провайдера с серверной ревизией и подтверждением записи.")
        print("Поддерживаются отдельные адаптеры Dropbox API и Яндекс Диск API.")
        print("Локальная библиотека ИИ не передаётся.")
    elif args.cloud_sync:
        print("Синхронизация: один зашифрованный снимок через локальную папку облачного клиента.")
        print("Локальная замена файла не является серверным подтверждением доставки.")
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
            if args.cloud_sync:
                exchange = prepare_cloud_session(
                    cfg,
                    interactive_setup=args.cloud_setup,
                    remember_password=args.remember_cloud_password,
                )
            elif args.provider_sync:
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
                    if args.cloud_sync:
                        print("Дождитесь полной передачи файла облачным клиентом перед работой на другом компьютере.")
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
