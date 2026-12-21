"""Interactive one-time setup and account connection for storage providers."""
from __future__ import annotations

import argparse
import getpass
import os
import socket
import sys
import time
import webbrowser
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lifegraph.config import Config, default_data_dir
from lifegraph.storage import (
    CredentialVault,
    StorageError,
    build_authorization_request,
    build_profile,
    exchange_authorization_code,
    load_profile,
    parse_authorization_response,
    save_profile,
)
from lifegraph.storage.profile import profile_path


def configure_data_dir(data_arg: str | None) -> Config:
    if data_arg:
        os.environ["LIFEGRAPH_DATA"] = data_arg
    cfg = Config(default_data_dir())
    cfg.ensure()
    return cfg


def command_setup(cfg: Config) -> int:
    if profile_path(cfg.data_dir).is_file():
        answer = input(
            "Локальный профиль провайдера уже существует. Заменить его? Введите ДА: "
        ).strip().casefold()
        if answer != "да":
            print("Текущий профиль оставлен без изменений.")
            return 2
    print("\nНастройка облачного провайдера LifeGraph")
    print("1 — Dropbox API (прямое подключение, без папки Dropbox на ПК)")
    print("2 — Яндекс Диск API")
    choice = input("Провайдер (1/2): ").strip()
    if choice == "1":
        provider_id = "dropbox-api"
        print("\nВ Dropbox App Console создайте приложение с доступом App folder.")
        print("Разрешения приложения: files.content.read, files.content.write, files.metadata.read.")
        client_id = input("Dropbox App key: ").strip()
        redirect_uri = input(
            "Redirect URI (Enter — ручной ввод одноразового кода; "
            "иначе укажите точный URI из Dropbox App Console): "
        ).strip()
        root = input(
            "Путь относительно корня приложения (Enter — корень App Folder): "
        ).strip()
    elif choice == "2":
        provider_id = "yandex-disk"
        print("\nВ Yandex OAuth зарегистрируйте приложение типа «Для API».")
        print("Разрешения: cloud_api:disk.read и cloud_api:disk.write.")
        client_id = input("ID приложения Yandex OAuth: ").strip()
        redirect_uri = input(
            "Redirect URI из настроек приложения "
            "(Enter — https://oauth.yandex.ru/verification_code): "
        ).strip() or None
        root = input("Корневая папка Диска (Enter — disk:/Apps/LifeGraph): ").strip() or None
    else:
        print("Настройка отменена.")
        return 2

    profile = build_profile(
        provider_id,
        client_id,
        redirect_uri=redirect_uri,
        root=root,
        device_id=uuid.uuid4().hex,
        device_name=socket.gethostname(),
    )
    path = save_profile(cfg.data_dir, profile)
    print("\nПрофиль сохранён:", path)
    print("Провайдер:", profile.provider_id)
    print("OAuth Client ID:", profile.client_id)
    print("Redirect URI:", profile.redirect_uri)
    print("Корень:", profile.root or "(App Folder)")
    print("Объект:", profile.object_key)
    print("ID устройства:", profile.device_id)
    print("Запрашиваемые разрешения:", ", ".join(profile.scopes))
    print("\nСледующая команда для подключения аккаунта:")
    print("  python backend/provider_sync.py connect")
    return 0


def command_connect(cfg: Config) -> int:
    profile = load_profile(cfg.data_dir)
    vault = CredentialVault(cfg.data_dir)
    request = build_authorization_request(
        profile.provider_id,
        profile.client_id,
        redirect_uri=profile.redirect_uri,
        scopes=profile.scopes,
        device_id=profile.device_id if profile.provider_id == "yandex-disk" else None,
        device_name=profile.device_name if profile.provider_id == "yandex-disk" else None,
    )

    print("\nОткройте страницу авторизации провайдера.")
    print("Вход и согласие на доступ выполняются на официальном сайте провайдера.")
    print("\nURL авторизации:")
    print(request.authorization_url)
    try:
        webbrowser.open(request.authorization_url)
    except Exception:
        pass

    if request.redirect_uri:
        print("\nПосле подтверждения скопируйте полный URL перенаправления из адресной строки.")
        print("Код авторизации кратковременно действует и будет использован только один раз.")
        callback = getpass.getpass("Полный URL перенаправления (ввод скрыт): ").strip()
        code, returned_state = parse_authorization_response(request, callback)
    else:
        print("\nDropbox настроен без Redirect URI.")
        print("После подтверждения доступа Dropbox покажет одноразовый код.")
        print("Введите только этот код, а не URL страницы.")
        code = input("Одноразовый код авторизации: ").strip()
        returned_state = None

    result = exchange_authorization_code(
        request,
        code,
        returned_state,
        vault,
        device_id=profile.device_id if profile.provider_id == "yandex-disk" else None,
        device_name=profile.device_name if profile.provider_id == "yandex-disk" else None,
    )

    credentials = vault.load(profile.provider_id)
    if credentials is None:
        raise StorageError("Провайдер не сохранил OAuth-учётные данные.")
    if not credentials.get("snapshot_password"):
        password = getpass.getpass(
            "Общий пароль шифрования снимков LifeGraph (минимум 12 символов): "
        )
        confirmation = getpass.getpass("Повторите пароль шифрования: ")
        if password != confirmation:
            raise StorageError("Пароли не совпадают. Повторите команду connect.")
        if len(password) < 12:
            raise StorageError("Пароль шифрования должен содержать не менее 12 символов.")
        credentials["snapshot_password"] = password
        vault.save(profile.provider_id, credentials)

    print("\nАккаунт подключён.")
    print("Провайдер:", result["provider"])
    print("Идентификатор аккаунта:", result.get("account_id") or "(провайдер не вернул)")
    print("OAuth-разрешения:", result.get("scope") or "(см. настройки приложения)")
    print("Refresh token и пароль шифрования сохранены в DPAPI-хранилище.")
    print("Значения секретов не отображаются.")
    return 0


def command_status(cfg: Config) -> int:
    try:
        profile = load_profile(cfg.data_dir)
    except StorageError as exc:
        print(str(exc))
        return 2
    print("Провайдер:", profile.provider_id)
    print("OAuth Client ID:", profile.client_id)
    print("Redirect URI:", profile.redirect_uri)
    print("Объект:", profile.object_key)
    try:
        credentials = CredentialVault(cfg.data_dir).load(profile.provider_id)
    except StorageError as exc:
        print("Состояние учётных данных:", str(exc))
        return 1
    if credentials is None:
        print("Аккаунт не подключён.")
        return 1
    print("Аккаунт подключён.")
    print("Access token истекает:", time.strftime(
        "%Y-%m-%d %H:%M:%S UTC",
        time.gmtime(credentials["expires_at"]),
    ))
    print("Refresh token сохранён: ДА")
    print("Пароль шифрования снимка сохранён:",
          "ДА" if credentials.get("snapshot_password") else "НЕТ")
    print("Значения токенов и пароля не отображаются.")
    return 0


def command_forget(cfg: Config) -> int:
    profile_file = profile_path(cfg.data_dir)
    if not profile_file.is_file():
        print("Профиль провайдера отсутствует.")
        return 0
    profile = load_profile(cfg.data_dir)
    answer = input(
        f"Удалить локальные учётные данные и профиль {profile.provider_id}? Введите ДА: "
    ).strip().casefold()
    if answer != "да":
        print("Отменено.")
        return 2
    CredentialVault(cfg.data_dir).delete(profile.provider_id)
    profile_file.unlink(missing_ok=True)
    print("Удалены только локальные настройки подключения, OAuth-токены и пароль шифрования.")
    print("Облачный снимок и локальная база не изменялись.")
    return 0


def command_unlock(cfg: Config) -> int:
    profile = load_profile(cfg.data_dir)
    if profile.provider_id != "yandex-disk":
        raise StorageError("Облачная блокировка используется только адаптером Яндекс Диска.")
    vault = CredentialVault(cfg.data_dir)
    from lifegraph.storage import create_storage_provider

    provider, _manager = create_storage_provider(profile, vault)
    try:
        info = provider.inspect_lock(profile.object_key)
        if info is None:
            print("Облачная блокировка отсутствует.")
            return 0

        print("Обнаружена облачная блокировка LifeGraph.")
        print("Устройство:", info["device"])
        print("Создана (UTC):", info["created"])
        print("ID владельца:", info["owner"])
        print("Ревизия блокировки:", info["revision"])
        print("\nУдалять её можно только после проверки, что LifeGraph закрыт на ОБОИХ ПК.")
        print("Если другой компьютер ещё выполняет обмен, не продолжайте.")
        answer = input("Оба экземпляра LifeGraph закрыты и облачный обмен остановлен? Введите ДА: ").strip().casefold()
        if answer != "да":
            print("Блокировка оставлена без изменений.")
            return 2

        owner = getpass.getpass("Для подтверждения введите точный ID владельца (ввод скрыт): ").strip()
        provider.remove_stale_lock(profile.object_key, owner)
        print("Блокировка удалена после проверки владельца.")
        print("Основной снимок и локальная база не изменялись.")
        return 0
    finally:
        provider.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Настройка прямого Dropbox API / Яндекс Диск подключения LifeGraph."
    )
    parser.add_argument("--data", help="Папка локальных данных LifeGraph")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="Создать локальный профиль провайдера")
    sub.add_parser("connect", help="Выполнить OAuth-подключение аккаунта")
    sub.add_parser("status", help="Показать состояние подключения без секретов")
    sub.add_parser("forget", help="Удалить локальный профиль и OAuth-токены")
    sub.add_parser("unlock", help="Проверить и вручную снять подтверждённую аварийную блокировку Яндекс Диска")
    args = parser.parse_args()
    cfg = configure_data_dir(args.data)
    try:
        if args.command == "setup":
            return command_setup(cfg)
        if args.command == "connect":
            return command_connect(cfg)
        if args.command == "status":
            return command_status(cfg)
        if args.command == "forget":
            return command_forget(cfg)
        if args.command == "unlock":
            return command_unlock(cfg)
    except (StorageError, OSError, ValueError) as exc:
        print("Операция не выполнена:", exc, file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
