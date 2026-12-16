"""Windows-user-bound, encrypted storage credentials and OAuth token refresh."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode

from .base import StorageError
from .http import UrllibTransport


_ALLOWED_PROVIDERS = {"dropbox-api", "yandex-disk"}
_PROVIDER_FILE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


class CredentialVault:
    """Store provider credentials as one DPAPI-protected blob per provider.

    DPAPI CurrentUser scope intentionally makes these credentials non-portable:
    each Windows user on each PC authorizes its own provider connection.
    Tests may inject protect/unprotect functions; production uses DPAPI.
    """

    def __init__(
        self,
        data_dir: Path,
        *,
        protect: Callable[[bytes], bytes] | None = None,
        unprotect: Callable[[bytes], bytes] | None = None,
    ):
        self.data_dir = Path(data_dir)
        if protect is None or unprotect is None:
            if os.name != "nt":
                raise StorageError(
                    "Защищённое хранилище OAuth-токенов доступно только в Windows."
                )
            from ..cloud_secret import _dpapi

            protect = protect or (lambda value: _dpapi(value, decrypt=False))
            unprotect = unprotect or (lambda value: _dpapi(value, decrypt=True))
        self._protect = protect
        self._unprotect = unprotect
        self._lock = threading.RLock()

    def _path(self, provider: str) -> Path:
        if provider not in _ALLOWED_PROVIDERS or not _PROVIDER_FILE.fullmatch(provider):
            raise StorageError("Неизвестный провайдер для хранилища учётных данных.")
        return self.data_dir / ("storage-credentials-" + provider + ".bin")

    @staticmethod
    def _validate(provider: str, value: dict) -> dict:
        if not isinstance(value, dict):
            raise StorageError("Некорректная запись учётных данных.")
        if value.get("provider") not in (None, provider):
            raise StorageError("Учётные данные принадлежат другому провайдеру.")
        client_id = value.get("client_id")
        access_token = value.get("access_token")
        refresh_token = value.get("refresh_token")
        if not isinstance(client_id, str) or not client_id.strip():
            raise StorageError("В учётных данных отсутствует идентификатор приложения.")
        if not isinstance(access_token, str) or not access_token:
            raise StorageError("В учётных данных отсутствует access token.")
        if refresh_token is not None and not isinstance(refresh_token, str):
            raise StorageError("Некорректный refresh token.")
        expires_at = value.get("expires_at", 0)
        if not isinstance(expires_at, (int, float)):
            raise StorageError("Некорректный срок действия OAuth-токена.")
        snapshot_password = value.get("snapshot_password")
        if snapshot_password is not None and (
            not isinstance(snapshot_password, str) or len(snapshot_password) < 12
        ):
            raise StorageError("Пароль шифрования снимка должен содержать не менее 12 символов.")
        return {
            **value,
            "provider": provider,
            "client_id": client_id.strip(),
            "expires_at": float(expires_at),
        }

    def save(self, provider: str, credentials: dict) -> None:
        path = self._path(provider)
        validated = self._validate(provider, credentials)
        raw = json.dumps(
            validated, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        try:
            encrypted = self._protect(raw)
        except Exception as exc:
            raise StorageError(
                "Windows не смогла защитить учётные данные облачного провайдера."
            ) from exc
        with self._lock:
            from ..cloud_sync import atomic_bytes
            atomic_bytes(path, encrypted)

    def load(self, provider: str) -> dict | None:
        path = self._path(provider)
        with self._lock:
            if not path.is_file():
                return None
            try:
                raw = self._unprotect(path.read_bytes())
                parsed = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise StorageError(
                    "Не удалось расшифровать учётные данные облачного провайдера. "
                    "Повторно подключите аккаунт."
                ) from exc
        return self._validate(provider, parsed)

    def delete(self, provider: str) -> None:
        path = self._path(provider)
        with self._lock:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                raise StorageError(
                    "Не удалось удалить локальные учётные данные провайдера."
                ) from exc


class OAuthTokenManager:
    """Refresh short-lived provider access tokens and persist rotations safely."""

    ENDPOINTS = {
        "dropbox-api": "https://api.dropboxapi.com/oauth2/token",
        "yandex-disk": "https://oauth.yandex.com/token",
    }

    def __init__(
        self,
        provider: str,
        vault: CredentialVault,
        *,
        transport=None,
        refresh_margin_seconds: int = 120,
        clock: Callable[[], float] = time.time,
    ):
        if provider not in self.ENDPOINTS:
            raise StorageError("Неизвестный OAuth-провайдер.")
        self.provider = provider
        self.vault = vault
        self.transport = transport or UrllibTransport()
        self.refresh_margin_seconds = max(0, int(refresh_margin_seconds))
        self.clock = clock
        self._lock = threading.RLock()

    def get_access_token(self) -> str:
        with self._lock:
            credentials = self.vault.load(self.provider)
            if credentials is None:
                raise StorageError("Аккаунт облачного хранилища ещё не подключён.")
            if (
                credentials["expires_at"] > self.clock() + self.refresh_margin_seconds
            ):
                return credentials["access_token"]
            refresh_token = credentials.get("refresh_token")
            if not refresh_token:
                raise StorageError(
                    "Срок действия OAuth-токена истёк. Повторно подключите аккаунт."
                )
            return self._refresh(credentials)

    def _refresh(self, credentials: dict) -> str:
        body = {
            "grant_type": "refresh_token",
            "refresh_token": credentials["refresh_token"],
            "client_id": credentials["client_id"],
        }
        client_secret = credentials.get("client_secret")
        if client_secret:
            body["client_secret"] = client_secret

        try:
            response = self.transport.request(
                "POST",
                self.ENDPOINTS[self.provider],
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                body=urlencode(body).encode("ascii"),
                timeout=30,
            )
        except Exception as exc:
            raise StorageError(
                "Не удалось обновить OAuth-токен облачного хранилища."
            ) from exc

        if response.status in (400, 401, 403):
            raise StorageError(
                "Провайдер отклонил обновление OAuth-токена. "
                "Проверьте подключение аккаунта."
            )
        if response.status < 200 or response.status >= 300:
            raise StorageError(
                f"Провайдер не смог обновить OAuth-токен (HTTP {response.status})."
            )
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise StorageError(
                "Провайдер вернул некорректный ответ обновления OAuth-токена."
            ) from exc
        access_token = payload.get("access_token") if isinstance(payload, dict) else None
        expires_in = payload.get("expires_in") if isinstance(payload, dict) else None
        if not isinstance(access_token, str) or not access_token:
            raise StorageError("Провайдер не выдал новый access token.")
        if not isinstance(expires_in, (int, float)) or expires_in <= 0:
            raise StorageError("Провайдер вернул некорректный срок действия токена.")

        updated = dict(credentials)
        updated["access_token"] = access_token
        updated["expires_at"] = self.clock() + float(expires_in)
        rotated_refresh = payload.get("refresh_token")
        if isinstance(rotated_refresh, str) and rotated_refresh:
            updated["refresh_token"] = rotated_refresh
        scope = payload.get("scope")
        if isinstance(scope, str):
            updated["scope"] = scope
        account_id = payload.get("account_id") or payload.get("uid")
        if isinstance(account_id, str):
            updated["account_id"] = account_id

        # Persist a rotated refresh token before exposing the new access token.
        self.vault.save(self.provider, updated)
        return access_token
