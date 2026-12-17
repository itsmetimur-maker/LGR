"""Dropbox API adapter with server-side revision-conditional writes.

Uses the official files API directly. It does not depend on the Dropbox desktop
client or on the local Dropbox synchronization state.
"""
from __future__ import annotations

import http.client
import json
import time
from pathlib import Path
from collections.abc import Callable
from urllib.parse import quote

from .base import (
    ProviderCapabilities,
    StorageConflict,
    StorageError,
    StorageMetadata,
    StorageProvider,
    StorageUnavailable,
    ensure_file,
    normalize_key,
)
from .http import UrllibTransport


class DropboxApiStorage(StorageProvider):
    provider_id = "dropbox-api"
    capabilities = ProviderCapabilities(
        compare_and_swap=True,
        create_only=True,
        cooperative_lock=False,
        multi_device_safe=True,
    )

    API = "https://api.dropboxapi.com/2"
    CONTENT = "https://content.dropboxapi.com/2"

    def __init__(self, access_token: str | Callable[[], str], *, root: str = "", transport=None, timeout: float = 45.0):
        if not callable(access_token) and (
            not isinstance(access_token, str) or not access_token.strip()
        ):
            raise ValueError("Dropbox access token is required.")
        self._token_source = access_token if callable(access_token) else access_token.strip()
        root_value = root.strip("/")
        self._root = "/" + normalize_key(root_value) if root_value else ""
        self._transport = transport or UrllibTransport()
        self._timeout = timeout
        self._closed = False

    def _path(self, key: str) -> str:
        value = normalize_key(key)
        return self._root + "/" + value

    def _headers(self, **extra: str) -> dict[str, str]:
        result = {
            "Authorization": "Bearer " + self._current_token(),
            "Accept": "application/json",
        }
        result.update(extra)
        return result

    @staticmethod
    def _json(response, operation: str) -> dict:
        try:
            result = json.loads(response.body.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise StorageError(f"Dropbox вернул некорректный ответ ({operation}).") from exc
        if not isinstance(result, dict):
            raise StorageError(f"Dropbox вернул неожиданный ответ ({operation}).")
        return result

    @staticmethod
    def _metadata(key: str, value: dict) -> StorageMetadata:
        revision = value.get("rev")
        if not isinstance(revision, str) or not revision:
            raise StorageError("Dropbox не вернул ревизию файла.")
        return StorageMetadata(
            key=key,
            revision=revision,
            size=int(value.get("size", 0)),
            content_hash=value.get("content_hash"),
            modified=value.get("server_modified"),
        )

    def _ensure_parent(self, key: str) -> None:
        """Create every missing parent folder; existing folders are harmless."""
        parent = self._path(key).rsplit("/", 1)[0]
        current = ""
        for part in (value for value in parent.split("/") if value):
            current += "/" + part
            response = self._transport.request(
                "POST",
                self.API + "/files/create_folder_v2",
                headers=self._headers(**{"Content-Type": "application/json"}),
                body=json.dumps(
                    {"path": current, "autorename": False},
                    separators=(",", ":"),
                ).encode("utf-8"),
                timeout=self._timeout,
            )
            if response.status == 409:
                # The folder already exists. If the path is a file instead,
                # the subsequent upload fails without replacing that object.
                continue
            if response.status in (401, 403):
                raise StorageError("Dropbox отклонил создание каталога или права доступа.")
            if response.status < 200 or response.status >= 300:
                raise StorageUnavailable(
                    f"Не удалось создать каталог Dropbox (HTTP {response.status})."
                )

    def stat(self, key: str) -> StorageMetadata | None:
        self._ensure_open()
        key = normalize_key(key)
        response = self._transport.request(
            "POST",
            self.API + "/files/get_metadata",
            headers=self._headers(**{"Content-Type": "application/json"}),
            body=json.dumps({"path": self._path(key)}, separators=(",", ":")).encode(),
            timeout=self._timeout,
        )
        if response.status == 409:
            detail = response.body.decode("utf-8", "replace")
            if "not_found" in detail or "path/not_found" in detail:
                return None
            raise StorageConflict("Dropbox не подтвердил доступность файла.")
        if response.status in (401, 403):
            raise StorageError("Dropbox отклонил авторизацию или права доступа.")
        if response.status < 200 or response.status >= 300:
            raise StorageUnavailable(f"Ошибка чтения метаданных Dropbox (HTTP {response.status}).")
        return self._metadata(key, self._json(response, "get_metadata"))

    def _download_response(self, key: str):
        """Fetch and validate one complete Dropbox object, retrying transient failures."""
        args = json.dumps({"path": self._path(key)}, separators=(",", ":"))
        for attempt in range(4):
            try:
                response = self._transport.request(
                    "POST",
                    self.CONTENT + "/files/download",
                    headers=self._headers(**{
                        "Dropbox-API-Arg": args,
                        "Content-Type": "application/octet-stream",
                    }),
                    body=b"",
                    timeout=self._timeout,
                )
            except (
                http.client.IncompleteRead,
                http.client.RemoteDisconnected,
                TimeoutError,
                OSError,
                StorageUnavailable,
            ) as exc:
                if attempt == 3:
                    raise StorageUnavailable(
                        "Не удалось полностью получить файл из Dropbox после повторных попыток."
                    ) from exc
                time.sleep(0.25 * (2 ** attempt))
                continue

            if response.status in (408, 429) or response.status >= 500:
                if attempt == 3:
                    raise StorageUnavailable(
                        f"Dropbox временно недоступен при скачивании (HTTP {response.status})."
                    )
                time.sleep(0.25 * (2 ** attempt))
                continue

            if response.status < 200 or response.status >= 300:
                return response, None

            raw_meta = response.headers.get("dropbox-api-result")
            if not raw_meta:
                raise StorageError("Dropbox не вернул метаданные загруженного файла.")
            try:
                meta = json.loads(raw_meta)
            except ValueError as exc:
                raise StorageError("Dropbox вернул некорректные метаданные файла.") from exc
            if not isinstance(meta, dict):
                raise StorageError("Dropbox вернул неожиданные метаданные файла.")

            expected_size = meta.get("size")
            if (
                not isinstance(expected_size, int)
                or isinstance(expected_size, bool)
                or expected_size < 0
            ):
                raise StorageError("Dropbox не вернул корректный размер загруженного файла.")
            if len(response.body) != expected_size:
                if attempt == 3:
                    raise StorageUnavailable(
                        "Dropbox неоднократно возвращал неполный файл; локальная копия не заменена."
                    )
                time.sleep(0.25 * (2 ** attempt))
                continue

            return response, meta

        raise StorageUnavailable("Не удалось скачать полный файл из Dropbox.")

    def download(self, key: str, destination: Path) -> StorageMetadata:
        self._ensure_open()
        key = normalize_key(key)
        response, meta = self._download_response(key)
        if response.status == 409:
            raise StorageConflict("Файл в Dropbox не найден или недоступен.")
        if response.status in (401, 403):
            raise StorageError("Dropbox отклонил авторизацию или права доступа.")
        if response.status < 200 or response.status >= 300:
            raise StorageUnavailable(f"Ошибка загрузки из Dropbox (HTTP {response.status}).")
        if meta is None:
            raise StorageError("Dropbox не вернул метаданные загруженного файла.")

        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(response.body)
        return self._metadata(key, meta)

    def publish(
        self,
        key: str,
        source: Path,
        *,
        expected_revision: str | None,
    ) -> StorageMetadata:
        self._ensure_open()
        key = normalize_key(key)
        source = ensure_file(source)
        self._ensure_parent(key)
        size = source.stat().st_size
        if size > 150 * 1024 * 1024:
            raise StorageError(
                "Снимок превышает лимит прямой загрузки Dropbox API (150 MiB). "
                "Для больших файлов требуется upload session."
            )
        mode = (
            {".tag": "add"}
            if expected_revision is None
            else {".tag": "update", "update": expected_revision}
        )
        args = {
            "path": self._path(key),
            "mode": mode,
            "autorename": False,
            "mute": True,
            "strict_conflict": True,
        }
        response = self._transport.request(
            "POST",
            self.CONTENT + "/files/upload",
            headers=self._headers(**{
                "Dropbox-API-Arg": json.dumps(args, separators=(",", ":")),
                "Content-Type": "application/octet-stream",
            }),
            body=source.read_bytes(),
            timeout=self._timeout,
        )
        if response.status == 409:
            raise StorageConflict(
                "Ревизия Dropbox изменилась или файл уже создан другим клиентом. "
                "Повторите чтение и слияние; перезапись не выполнена."
            )
        if response.status in (401, 403):
            raise StorageError("Dropbox отклонил авторизацию или права записи.")
        if response.status < 200 or response.status >= 300:
            raise StorageUnavailable(f"Ошибка публикации в Dropbox (HTTP {response.status}).")
        metadata = self._metadata(key, self._json(response, "upload"))
        if metadata.size != size:
            raise StorageError("Размер опубликованного файла Dropbox не совпал с исходным.")
        return metadata

    def _current_token(self) -> str:
        if self._closed:
            raise StorageError("Dropbox storage adapter is already closed.")
        token = self._token_source() if callable(self._token_source) else self._token_source
        if not isinstance(token, str) or not token:
            raise StorageError("Dropbox OAuth token is unavailable.")
        return token

    def _ensure_open(self) -> None:
        if self._closed:
            raise StorageError("Dropbox storage adapter is already closed.")

    def close(self) -> None:
        self._closed = True
        self._token_source = None
