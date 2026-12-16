"""PKCE authorization-code helpers for Dropbox and Yandex Disk."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlparse

from .base import StorageError
from .credentials import CredentialVault
from .http import UrllibTransport


@dataclass(frozen=True)
class AuthorizationRequest:
    provider: str
    client_id: str
    authorization_url: str
    state: str | None
    code_verifier: str
    redirect_uri: str | None
    created_at: float


_AUTHORIZATION_ENDPOINTS = {
    "dropbox-api": "https://www.dropbox.com/oauth2/authorize",
    "yandex-disk": "https://oauth.yandex.com/authorize",
}
_TOKEN_ENDPOINTS = {
    "dropbox-api": "https://api.dropboxapi.com/oauth2/token",
    "yandex-disk": "https://oauth.yandex.com/token",
}
DEFAULT_YANDEX_REDIRECT_URI = "https://oauth.yandex.ru/verification_code"


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _safe_oauth_field(value: object, limit: int) -> str:
    """Return a short, single-line OAuth diagnostic field without exposing tokens."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def build_authorization_request(
    provider: str,
    client_id: str,
    *,
    redirect_uri: str | None = None,
    scopes: tuple[str, ...] | list[str] = (),
    device_id: str | None = None,
    device_name: str | None = None,
    clock=time.time,
) -> AuthorizationRequest:
    """Build an offline OAuth authorization URL with PKCE and CSRF state.

    Yandex API-access apps use their verification-code URI. Dropbox can use
    either a registered callback URI or manual one-time-code entry without a
    redirect URI. PKCE binds either authorization code to this request.
    """
    if provider not in _AUTHORIZATION_ENDPOINTS:
        raise StorageError("Неизвестный OAuth-провайдер.")
    if not isinstance(client_id, str) or not client_id.strip():
        raise StorageError("Не указан идентификатор OAuth-приложения.")

    if provider == "yandex-disk" and redirect_uri is None:
        redirect_uri = DEFAULT_YANDEX_REDIRECT_URI

    state = secrets.token_urlsafe(32) if redirect_uri else None
    verifier, challenge = _pkce_pair()
    query = {
        "client_id": client_id.strip(),
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if redirect_uri:
        query["redirect_uri"] = redirect_uri
        query["state"] = state

    if provider == "dropbox-api":
        query["token_access_type"] = "offline"
        if scopes:
            query["scope"] = " ".join(scopes)
    else:
        if scopes:
            query["scope"] = ",".join(scopes)
        if device_id:
            query["device_id"] = device_id
        if device_name:
            query["device_name"] = device_name[:100]

    return AuthorizationRequest(
        provider=provider,
        client_id=client_id.strip(),
        authorization_url=_AUTHORIZATION_ENDPOINTS[provider] + "?" + urlencode(query),
        state=state,
        code_verifier=verifier,
        redirect_uri=redirect_uri,
        created_at=float(clock()),
    )


def parse_authorization_response(
    request: AuthorizationRequest,
    callback_url: str,
) -> tuple[str, str]:
    """Parse a complete registered redirect URL, returning code and state."""
    if not request.redirect_uri:
        raise StorageError("Для OAuth не настроен redirect URI.")
    try:
        actual = urlparse(callback_url.strip())
        expected = urlparse(request.redirect_uri)
        query = parse_qs(actual.query, keep_blank_values=True)
    except ValueError as exc:
        raise StorageError("Не удалось разобрать URL ответа OAuth.") from exc

    if (
        actual.scheme.lower() != expected.scheme.lower()
        or actual.netloc.lower() != expected.netloc.lower()
        or actual.path.rstrip("/") != expected.path.rstrip("/")
    ):
        raise StorageError("OAuth вернул неожиданный адрес перенаправления.")
    if "error" in query:
        raise StorageError(
            "Провайдер отменил или отклонил OAuth-авторизацию."
        )
    code_values = query.get("code", [])
    state_values = query.get("state", [])
    if len(code_values) != 1 or len(state_values) != 1:
        raise StorageError(
            "В URL ответа OAuth должны присутствовать ровно один code и state."
        )
    return code_values[0], state_values[0]


def exchange_authorization_code(
    request: AuthorizationRequest,
    authorization_code: str,
    returned_state: str | None,
    vault: CredentialVault,
    *,
    transport=None,
    device_id: str | None = None,
    device_name: str | None = None,
    clock=time.time,
) -> dict:
    """Exchange one authorization code and store the resulting tokens encrypted."""
    if request.redirect_uri:
        if not request.state or not secrets.compare_digest(
            request.state, str(returned_state or "")
        ):
            raise StorageError("Проверка OAuth state не пройдена. Подключение отменено.")
    if float(clock()) - request.created_at > 600:
        raise StorageError("Код авторизации истёк. Начните подключение заново.")
    if not isinstance(authorization_code, str) or not authorization_code.strip():
        raise StorageError("Не получен код авторизации.")

    form = {
        "grant_type": "authorization_code",
        "code": authorization_code.strip(),
        "client_id": request.client_id,
        "code_verifier": request.code_verifier,
    }
    if request.redirect_uri:
        form["redirect_uri"] = request.redirect_uri
    if device_id and request.provider == "yandex-disk":
        form["device_id"] = device_id
    if device_name and request.provider == "yandex-disk":
        form["device_name"] = device_name[:100]

    client = transport or UrllibTransport()
    try:
        response = client.request(
            "POST",
            _TOKEN_ENDPOINTS[request.provider],
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            body=urlencode(form).encode("ascii"),
            timeout=30,
        )
    except Exception as exc:
        raise StorageError("Не удалось завершить OAuth-подключение к провайдеру.") from exc

    if response.status < 200 or response.status >= 300:
        details = [
            f"Провайдер отклонил код авторизации (HTTP {response.status})"
        ]
        try:
            error_payload = json.loads(response.body.decode("utf-8"))
        except (UnicodeError, ValueError):
            error_payload = {}
        if isinstance(error_payload, dict):
            error_code = _safe_oauth_field(error_payload.get("error"), 100)
            error_description = _safe_oauth_field(
                error_payload.get("error_description"), 300
            )
            if error_code:
                details.append(f"error={error_code}")
            if error_description:
                details.append(f"error_description={error_description}")
        if request.provider == "dropbox-api":
            request_id = next(
                (
                    _safe_oauth_field(value, 120)
                    for key, value in response.headers.items()
                    if str(key).lower() == "x-dropbox-request-id"
                ),
                "",
            )
            if request_id:
                details.append(f"x-dropbox-request-id={request_id}")
        raise StorageError("; ".join(details) + ".")
    try:
        payload = json.loads(response.body.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise StorageError("Провайдер вернул некорректный ответ авторизации.") from exc

    if not isinstance(payload, dict):
        raise StorageError("Провайдер вернул неожиданный ответ авторизации.")
    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    expires_in = payload.get("expires_in")
    if not isinstance(access_token, str) or not access_token:
        raise StorageError("OAuth не вернул access token.")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise StorageError(
            "Провайдер не выдал refresh token. Проверьте запрос автономного доступа "
            "и настройки приложения; токен не сохранён."
        )
    if not isinstance(expires_in, (int, float)) or expires_in <= 0:
        raise StorageError("Провайдер вернул некорректный срок действия токена.")

    credentials = {
        "provider": request.provider,
        "client_id": request.client_id,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": float(clock()) + float(expires_in),
    }
    for key in ("scope", "account_id", "uid", "token_type"):
        if isinstance(payload.get(key), str):
            credentials[key] = payload[key]

    # Save the refresh token before telling the UI that account connection succeeded.
    vault.save(request.provider, credentials)
    return {
        "provider": request.provider,
        "account_id": credentials.get("account_id") or credentials.get("uid", ""),
        "scope": credentials.get("scope", ""),
        "expires_at": credentials["expires_at"],
    }
