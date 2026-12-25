"""Настройка Dropbox API, OAuth-подключение и локальный статус."""
from __future__ import annotations

import argparse
import getpass
import os
import socket
import sys
import time
import uuid
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lifegraph.config import Config, default_data_dir
from lifegraph.storage import (
    CredentialVault, StorageError, build_authorization_request, build_profile,
    exchange_authorization_code, load_profile, parse_authorization_response,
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
            "Профиль Dropbox API уже существует. Заменить его? Введите ДА: "
        ).strip().casefold()
        if answer != "да":
            print("Текущий профиль оставлен без изменений.")
            return 2

    print("\nНастройка прямого подключения LifeGraph к Dropbox API")
    print("Создайте приложение Dropbox с доступом App Folder.")
    print("Разрешения: files.content.read, files.content.write, files.metadata.read.")
    client_id = input("Dropbox App key: ").strip()
    if not client_id:
        raise StorageError("Не указан Dropbox App key.")
    redirect_uri = input(
        "Redirect URI из настроек приложения (Enter — ручной ввод одноразового кода): "
    ).strip()
    root = input(
        "Подпапка относительно корня App Folder (Enter — корень приложения): "
    ).strip()

    profile = build_profile(
        "dropbox-api", client_id,
        redirect_uri=redirect_uri or None,
        root=root,
        device_id=uuid.uuid4().hex,
        device_name=socket.gethostname(),
    )
    path = save_profile(cfg.data_dir, profile)
    print("\nПрофиль сохранён:", path)
    print("Провайдер: Dropbox API")
    print("OAuth Client ID:", profile.client_id)
    print("Redirect URI:", profile.redirect_uri or "(ручной ввод кода)")
    print("Корень App Folder:", profile.root or "(корень приложения)")
    print("Объект:", profile.object_key)
    print("ID устройства:", profile.device_id)
    print("OAuth-разрешения:", ", ".join(profile.scopes))
    print("\nСледующая команда: provider-settings.bat --data <папка данных> connect")
    return 0


def command_connect(cfg: Config) -> int:
    profile = load_profile(cfg.data_dir)
    vault = CredentialVault(cfg.data_dir)
    request = build_authorization_request(
        profile.provider_id, profile.client_id,
        redirect_uri=profile.redirect_uri or None,
        scopes=profile.scopes,
    )
    print("\nОткройте официальную страницу авторизации Dropbox.")
    print("Вход в аккаунт и предоставление разрешений выполняются на стороне Dropbox.")
    print("\nURL авторизации:")
    print(request.authorization_url)
    try:
        webbrowser.open(request.authorization_url)
    except Exception:
        pass

    if request.redirect_uri:
        print("\nПосле подтверждения скопируйте полный URL перенаправления из адресной строки.")
        callback = getpass.getpass("Полный URL перенаправления (ввод скрыт): ").strip()
        code, returned_state = parse_authorization_response(request, callback)
    else:
        print("\nDropbox покажет одноразовый код авторизации.")
        code = input("Одноразовый код авторизации: ").strip()
        returned_state = None

    result = exchange_authorization_code(request, code, returned_state, vault)
    credentials = vault.load(profile.provider_id)
    if credentials is None:
        raise StorageError("Dropbox не сохранил OAuth-учётные данные.")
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

    print("\nАккаунт Dropbox подключён.")
    print("Провайдер:", result["provider"])
    print("Идентификатор аккаунта:", result.get("account_id") or "(не возвращён)")
    print("OAuth-разрешения:", result.get("scope") or "(проверьте настройки приложения)")
    print("Refresh token и пароль шифрования защищены средствами Windows DPAPI.")
    print("Значения секретов не отображаются.")
    return 0


def command_status(cfg: Config) -> int:
    profile = load_profile(cfg.data_dir)
    credentials = CredentialVault(cfg.data_dir).load(profile.provider_id)
    print("Провайдер: Dropbox API")
    print("OAuth Client ID:", profile.client_id)
    print("Redirect URI:", profile.redirect_uri or "(ручной ввод кода)")
    print("Объект:", profile.object_key)
    if credentials is None:
        print("Аккаунт Dropbox не подключён.")
        return 1
    print("Аккаунт Dropbox подключён.")
    print("Access token истекает (UTC):", time.strftime(
        "%Y-%m-%d %H:%M:%S", time.gmtime(credentials["expires_at"])
    ))
    print("Refresh token сохранён: ДА")
    print("Пароль шифрования снимка сохранён:",
          "ДА" if credentials.get("snapshot_password") else "НЕТ")
    print("Значения секретов не отображаются.")
    return 0


def command_forget(cfg: Config) -> int:
    profile_file = profile_path(cfg.data_dir)
    if not profile_file.is_file():
        print("Профиль Dropbox API отсутствует.")
        return 0
    answer = input(
        "Удалить локальный профиль Dropbox, OAuth-токены и пароль шифрования? Введите ДА: "
    ).strip().casefold()
    if answer != "да":
        print("Отменено. Ничего не изменено.")
        return 2
    CredentialVault(cfg.data_dir).delete("dropbox-api")
    profile_file.unlink(missing_ok=True)
    print("Удалены только локальные настройки подключения и защищённые учётные данные.")
    print("Объект в Dropbox и локальная база LifeGraph не изменялись.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Настройка и подключение LifeGraph к Dropbox API."
    )
    parser.add_argument("--data", help="Папка локальных данных LifeGraph")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="Создать локальный профиль Dropbox")
    commands.add_parser("connect", help="Подключить аккаунт Dropbox")
    commands.add_parser("status", help="Показать состояние подключения без секретов")
    commands.add_parser("forget", help="Удалить локальный профиль и OAuth-учётные данные")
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
    except (StorageError, OSError, ValueError) as exc:
        print("Операция не выполнена:", exc, file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
