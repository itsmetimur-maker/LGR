"""Non-secret per-device storage provider profile."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import StorageError, normalize_key


PROFILE_NAME = "storage-provider.json"
_ALLOWED_PROVIDERS = {"dropbox-api", "yandex-disk"}
_DEFAULT_OBJECT_KEY = "lifegraph-sync-v1/lifegraph.lgrsync"


@dataclass(frozen=True)
class ProviderProfile:
    provider_id: str
    client_id: str
    redirect_uri: str
    root: str
    object_key: str
    device_id: str
    device_name: str
    scopes: tuple[str, ...]


def profile_path(data_dir: Path) -> Path:
    return Path(data_dir) / PROFILE_NAME


def default_scopes(provider_id: str) -> tuple[str, ...]:
    if provider_id == "dropbox-api":
        return (
            "files.content.read",
            "files.content.write",
            "files.metadata.read",
        )
    if provider_id == "yandex-disk":
        return ("cloud_api:disk.read", "cloud_api:disk.write")
    raise StorageError("Неизвестный провайдер облачного хранилища.")


def build_profile(
    provider_id: str,
    client_id: str,
    *,
    redirect_uri: str | None = None,
    root: str | None = None,
    object_key: str = _DEFAULT_OBJECT_KEY,
    device_id: str,
    device_name: str,
    scopes: tuple[str, ...] | list[str] | None = None,
) -> ProviderProfile:
    if provider_id not in _ALLOWED_PROVIDERS:
        raise StorageError("Неизвестный провайдер облачного хранилища.")
    if not isinstance(client_id, str) or not client_id.strip():
        raise StorageError("Не указан ID OAuth-приложения.")
    if not isinstance(device_id, str) or not 6 <= len(device_id) <= 50:
        raise StorageError("ID устройства должен содержать от 6 до 50 символов.")
    if not device_id.isascii() or any(ord(char) < 32 or ord(char) > 126 for char in device_id):
        raise StorageError("ID устройства должен состоять из печатных ASCII-символов.")
    if not isinstance(device_name, str) or not device_name.strip():
        raise StorageError("Не указано имя устройства.")
    if not isinstance(object_key, str):
        raise StorageError("Некорректный ключ облачного объекта.")

    try:
        key = normalize_key(object_key)
    except ValueError as exc:
        raise StorageError("Ключ облачного объекта содержит небезопасный путь.") from exc
    selected_scopes = tuple(scopes or default_scopes(provider_id))
    if not selected_scopes or any(
        not isinstance(scope, str) or not scope.strip() for scope in selected_scopes
    ):
        raise StorageError("Список OAuth-разрешений пуст или некорректен.")

    if provider_id == "dropbox-api":
        root_value = (root or "").strip("/")
        if root_value:
            try:
                root_value = normalize_key(root_value)
            except ValueError as exc:
                raise StorageError("Корневой путь Dropbox содержит небезопасный сегмент.") from exc
        redirect = str(redirect_uri or "").strip()
        if not redirect:
            raise StorageError(
                "Для Dropbox укажите зарегистрированный redirect URI."
            )
        if not redirect.startswith("http://") and not redirect.startswith("https://"):
            raise StorageError("Redirect URI Dropbox должен использовать HTTP или HTTPS.")
    else:
        root_raw = root or "disk:/Apps/LifeGraph"
        root_value = "disk:/" if root_raw == "disk:/" else root_raw.rstrip("/")
        if not root_value.startswith("disk:/"):
            raise StorageError("Корень Яндекс Диска должен начинаться с disk:/.")
        remainder = root_value[len("disk:/"):]
        if any(part in (".", "..") for part in remainder.split("/")):
            raise StorageError("Путь Яндекс Диска содержит небезопасный сегмент.")
        redirect = str(
            redirect_uri or "https://oauth.yandex.ru/verification_code"
        ).strip()
        if not redirect.startswith("https://"):
            raise StorageError("Redirect URI Яндекс OAuth должен использовать HTTPS.")

    return ProviderProfile(
        provider_id=provider_id,
        client_id=client_id.strip(),
        redirect_uri=redirect,
        root=root_value,
        object_key=key,
        device_id=device_id,
        device_name=device_name.strip()[:100],
        scopes=selected_scopes,
    )


def save_profile(data_dir: Path, profile: ProviderProfile) -> Path:
    from ..cloud_sync import atomic_json

    path = profile_path(data_dir)
    atomic_json(path, {
        "provider": profile.provider_id,
        "client_id": profile.client_id,
        "redirect_uri": profile.redirect_uri,
        "root": profile.root,
        "object_key": profile.object_key,
        "device_id": profile.device_id,
        "device_name": profile.device_name,
        "scopes": list(profile.scopes),
        "version": 1,
    })
    return path


def load_profile(data_dir: Path) -> ProviderProfile:
    import json

    path = profile_path(data_dir)
    if not path.is_file():
        raise StorageError(
            "Провайдер не настроен. Выполните: python backend/provider_sync.py setup"
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StorageError("Не удалось прочитать настройки облачного провайдера.") from exc
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise StorageError("Неизвестный формат настроек облачного провайдера.")
    return build_profile(
        raw.get("provider", ""),
        raw.get("client_id", ""),
        redirect_uri=raw.get("redirect_uri"),
        root=raw.get("root"),
        object_key=raw.get("object_key", _DEFAULT_OBJECT_KEY),
        device_id=raw.get("device_id", ""),
        device_name=raw.get("device_name", ""),
        scopes=raw.get("scopes"),
    )
