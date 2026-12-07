"""Локальная защита LifeGraph паролем.

Конфигурация и хеш пароля хранятся отдельно от lifegraph.db, поэтому не
попадают в общую историю и не участвуют в облачном обмене.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from starlette.responses import JSONResponse


class AuthError(ValueError):
    """Ошибка проверки или настройки локального пароля."""


class AuthRateLimitError(AuthError):
    """Слишком много неудачных попыток входа."""


class LocalAuth:
    ITERATIONS = 600_000
    MIN_PASSWORD_LENGTH = 12
    MAX_PASSWORD_LENGTH = 1024
    MAX_FAILED_ATTEMPTS = 5
    FAILURE_WINDOW_SECONDS = 60

    def __init__(self, cfg):
        self.path = Path(cfg.data_dir) / "local-auth.json"
        self._lock = threading.RLock()
        self._sessions: set[str] = set()
        self._failed_attempts: list[float] = []
        self._settings = self._read_settings()

    @property
    def enabled(self) -> bool:
        with self._lock:
            return bool(self._settings and self._settings.get("enabled") is True)

    def _read_settings(self) -> dict[str, Any] | None:
        if not self.path.is_file():
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1 or data.get("enabled") is not True:
                raise ValueError("неподдерживаемая структура")
            salt = base64.b64decode(data["salt"], validate=True)
            digest = base64.b64decode(data["hash"], validate=True)
            iterations = int(data["iterations"])
            if len(salt) != 16 or len(digest) != 32 or not 100_000 <= iterations <= 2_000_000:
                raise ValueError("некорректные параметры хеша")
            return data
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                "Файл локальной защиты повреждён или имеет неизвестный формат: "
                + str(self.path)
            ) from exc

    @staticmethod
    def _derive(password: str, salt: bytes, iterations: int) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)

    @classmethod
    def _validate_new_password(cls, password: Any, confirmation: Any) -> str:
        if not isinstance(password, str) or not isinstance(confirmation, str):
            raise AuthError("Введите пароль и его подтверждение.")
        if len(password) < cls.MIN_PASSWORD_LENGTH:
            raise AuthError(f"Пароль должен содержать не менее {cls.MIN_PASSWORD_LENGTH} символов.")
        if len(password) > cls.MAX_PASSWORD_LENGTH:
            raise AuthError(f"Пароль не должен быть длиннее {cls.MAX_PASSWORD_LENGTH} символов.")
        if password != confirmation:
            raise AuthError("Пароли не совпадают.")
        return password

    @staticmethod
    def _password_value(password: Any) -> str:
        if not isinstance(password, str) or not password or len(password) > LocalAuth.MAX_PASSWORD_LENGTH:
            raise AuthError("Введите пароль.")
        return password

    def _save(self, settings: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(settings, ensure_ascii=False, separators=(",", ":"))
        temporary.write_text(payload, encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, self.path)

    def _new_settings(self, password: str) -> dict[str, Any]:
        salt = secrets.token_bytes(16)
        digest = self._derive(password, salt, self.ITERATIONS)
        return {
            "version": 1,
            "enabled": True,
            "iterations": self.ITERATIONS,
            "salt": base64.b64encode(salt).decode("ascii"),
            "hash": base64.b64encode(digest).decode("ascii"),
        }

    def _matches(self, password: Any) -> bool:
        if not self.enabled:
            return False
        try:
            candidate = self._password_value(password)
        except AuthError:
            return False
        settings = self._settings
        salt = base64.b64decode(settings["salt"], validate=True)
        expected = base64.b64decode(settings["hash"], validate=True)
        actual = self._derive(candidate, salt, int(settings["iterations"]))
        return hmac.compare_digest(actual, expected)

    def _check_password(self, password: Any) -> None:
        if not self._matches(password):
            raise AuthError("Неверный пароль.")

    def _record_failed_attempt(self) -> None:
        now = time.monotonic()
        self._failed_attempts = [
            stamp for stamp in self._failed_attempts
            if now - stamp < self.FAILURE_WINDOW_SECONDS
        ]
        self._failed_attempts.append(now)

    def login(self, password: Any) -> str:
        with self._lock:
            now = time.monotonic()
            self._failed_attempts = [
                stamp for stamp in self._failed_attempts
                if now - stamp < self.FAILURE_WINDOW_SECONDS
            ]
            if len(self._failed_attempts) >= self.MAX_FAILED_ATTEMPTS:
                raise AuthRateLimitError("Слишком много неверных попыток. Повторите вход через минуту.")
            if not self._matches(password):
                self._record_failed_attempt()
                raise AuthError("Неверный пароль.")
            self._failed_attempts.clear()
            return self.create_session()

    def setup(self, password: Any, confirmation: Any) -> str:
        with self._lock:
            if self.enabled:
                raise AuthError("Защита паролем уже включена.")
            value = self._validate_new_password(password, confirmation)
            settings = self._new_settings(value)
            self._save(settings)
            self._settings = settings
            self._failed_attempts.clear()
            return self.create_session()

    def change_password(self, current: Any, new_password: Any, confirmation: Any) -> str:
        with self._lock:
            if not self.enabled:
                raise AuthError("Защита паролем не включена.")
            self._check_password(current)
            value = self._validate_new_password(new_password, confirmation)
            settings = self._new_settings(value)
            self._save(settings)
            self._settings = settings
            self._sessions.clear()
            self._failed_attempts.clear()
            return self.create_session()

    def disable(self, current: Any) -> None:
        with self._lock:
            if not self.enabled:
                raise AuthError("Защита паролем не включена.")
            self._check_password(current)
            try:
                self.path.unlink(missing_ok=True)
            except OSError as exc:
                raise AuthError("Не удалось удалить локальные настройки защиты.") from exc
            self._settings = None
            self._sessions.clear()
            self._failed_attempts.clear()

    def create_session(self) -> str:
        with self._lock:
            if not self.enabled:
                raise AuthError("Защита паролем не включена.")
            token = secrets.token_urlsafe(32)
            self._sessions.add(hashlib.sha256(token.encode("ascii")).hexdigest())
            return token

    def is_authenticated(self, token: Any) -> bool:
        if not isinstance(token, str) or not token or len(token) > 256:
            return False
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self._lock:
            return self.enabled and digest in self._sessions

    def lock_all(self) -> None:
        with self._lock:
            self._sessions.clear()


class LocalAuthMiddleware:
    """Закрывает все API-маршруты, кроме проверки статуса и входа."""

    PUBLIC_API_PATHS = {
        "/api/health",
        "/api/auth/status",
        "/api/auth/login",
    }

    def __init__(self, app, auth: LocalAuth):
        self.app = app
        self.auth = auth

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if path.startswith("/api/") and path not in self.PUBLIC_API_PATHS and self.auth.enabled:
                headers = dict(scope.get("headers", ()))
                token = headers.get(b"x-lgr-session", b"").decode("ascii", "ignore")
                if not self.auth.is_authenticated(token):
                    response = JSONResponse(
                        {"ok": False, "code": "AUTH_REQUIRED", "error": "Требуется вход в LifeGraph."},
                        status_code=401,
                        headers={"Cache-Control": "no-store"},
                    )
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)
