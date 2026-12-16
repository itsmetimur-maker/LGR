"""Yandex Disk REST adapter with a cooperative, fail-closed writer lock.

Yandex Disk exposes resource revisions and create-only uploads, but the public
REST interface used here does not document an atomic revision-conditional
replacement. Updates are therefore serialized by a lock object created with
overwrite=false. The lock is intentionally NOT auto-expired: after a crash it
must be inspected and explicitly removed by an operator.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from collections.abc import Callable
from urllib.parse import urlencode

from .base import (
    ProviderCapabilities,
    StorageConflict,
    StorageError,
    StorageLocked,
    StorageMetadata,
    StorageProvider,
    StorageUnavailable,
    ensure_file,
    normalize_key,
)
from .http import UrllibTransport


class YandexDiskStorage(StorageProvider):
    provider_id = "yandex-disk"
    capabilities = ProviderCapabilities(
        compare_and_swap=False,
        create_only=True,
        cooperative_lock=True,
        multi_device_safe=True,
    )

    API = "https://cloud-api.yandex.net/v1/disk"

    def __init__(
        self,
        access_token: str | Callable[[], str],
        *,
        root: str = "disk:/Apps/LifeGraph",
        device_name: str = "LifeGraph",
        transport=None,
        timeout: float = 45.0,
    ):
        if not callable(access_token) and (
            not isinstance(access_token, str) or not access_token.strip()
        ):
            raise ValueError("Yandex Disk OAuth token is required.")
        if not isinstance(root, str) or not root.startswith("disk:/"):
            raise ValueError("Yandex Disk root must start with 'disk:/'.")
        root_parts = root[len("disk:/"):].strip("/")
        if any(part in (".", "..") for part in root_parts.split("/") if part):
            raise ValueError("Yandex Disk root contains an unsafe path segment.")
        self._token_source = access_token if callable(access_token) else access_token.strip()
        self._root = "disk:/" + root_parts if root_parts else "disk:/"
        self._device = str(device_name)[:100]
        self._transport = transport or UrllibTransport()
        self._timeout = timeout
        self._closed = False

    def _path(self, key: str) -> str:
        return self._root + "/" + normalize_key(key)

    def _headers(self, **extra: str) -> dict[str, str]:
        result = {
            "Authorization": "OAuth " + self._current_token(),
            "Accept": "application/json",
        }
        result.update(extra)
        return result

    def _api(self, method: str, endpoint: str, *, params=None, body=None, headers=None):
        self._ensure_open()
        query = urlencode(params or {})
        url = self.API + endpoint + (("?" + query) if query else "")
        merged = self._headers()
        if headers:
            merged.update(headers)
        return self._transport.request(
            method,
            url,
            headers=merged,
            body=body,
            timeout=self._timeout,
        )

    @staticmethod
    def _json(response, operation: str) -> dict:
        try:
            value = json.loads(response.body.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise StorageError(f"Яндекс Диск вернул некорректный ответ ({operation}).") from exc
        if not isinstance(value, dict):
            raise StorageError(f"Яндекс Диск вернул неожиданный ответ ({operation}).")
        return value

    @staticmethod
    def _metadata(key: str, value: dict) -> StorageMetadata:
        revision = value.get("revision")
        if revision is None:
            raise StorageError("Яндекс Диск не вернул ревизию ресурса.")
        return StorageMetadata(
            key=key,
            revision=str(revision),
            size=int(value.get("size", 0)),
            content_hash=value.get("sha256"),
            modified=value.get("modified"),
        )

    def _ensure_parent(self, key: str) -> None:
        """Create the configured root and object parent folders idempotently."""
        parent = self._path(key).rsplit("/", 1)[0]
        if not parent.startswith("disk:/"):
            raise StorageError("Недопустимый корневой путь Яндекс Диска.")
        remainder = parent[len("disk:/"):].strip("/")
        current = "disk:/"
        for part in (value for value in remainder.split("/") if value):
            current = current.rstrip("/") + "/" + part
            response = self._api(
                "PUT", "/resources", params={"path": current}
            )
            if response.status == 409:
                # The destination folder already exists.
                continue
            if response.status == 202:
                href = self._json(response, "folder creation").get("href")
                if not isinstance(href, str):
                    raise StorageUnavailable(
                        "Яндекс Диск не вернул статус создания каталога."
                    )
                self._wait_operation(href)
                continue
            if response.status in (401, 403):
                raise StorageError(
                    "Яндекс Диск отклонил создание каталога или права доступа."
                )
            if response.status not in (200, 201):
                raise StorageUnavailable(
                    f"Не удалось создать каталог Яндекс Диска (HTTP {response.status})."
                )

    def stat(self, key: str) -> StorageMetadata | None:
        key = normalize_key(key)
        response = self._api(
            "GET",
            "/resources",
            params={
                "path": self._path(key),
                "fields": "name,path,size,sha256,revision,modified,type",
            },
        )
        if response.status == 404:
            return None
        if response.status in (401, 403):
            raise StorageError("Яндекс Диск отклонил авторизацию или права доступа.")
        if response.status < 200 or response.status >= 300:
            raise StorageUnavailable(f"Ошибка чтения метаданных Яндекс Диска (HTTP {response.status}).")
        return self._metadata(key, self._json(response, "resource metadata"))

    def _download_bytes(self, key: str) -> tuple[bytes, StorageMetadata]:
        key = normalize_key(key)
        before = self.stat(key)
        if before is None:
            raise StorageError("Файл на Яндекс Диске не найден.")
        response = self._api(
            "GET", "/resources/download", params={"path": self._path(key)}
        )
        if response.status < 200 or response.status >= 300:
            raise StorageUnavailable(f"Не удалось получить ссылку загрузки Яндекс Диска (HTTP {response.status}).")
        href = self._json(response, "download link").get("href")
        if not isinstance(href, str) or not href.startswith("https://"):
            raise StorageError("Яндекс Диск не вернул безопасную HTTPS-ссылку загрузки.")
        payload = self._transport.request(
            "GET", href, headers={"Accept": "application/octet-stream"},
            timeout=self._timeout,
        )
        if payload.status < 200 or payload.status >= 300:
            raise StorageUnavailable(f"Не удалось скачать файл с Яндекс Диска (HTTP {payload.status}).")
        after = self.stat(key)
        if after is None or after.revision != before.revision:
            raise StorageConflict("Файл на Яндекс Диске изменился во время загрузки.")
        if before.size and len(payload.body) != before.size:
            raise StorageError("Размер загруженного файла Яндекс Диска не совпал с метаданными.")
        if before.content_hash:
            actual = hashlib.sha256(payload.body).hexdigest()
            if actual.lower() != before.content_hash.lower():
                raise StorageError("Контрольная сумма файла Яндекс Диска не совпала.")
        return payload.body, after

    def download(self, key: str, destination: Path) -> StorageMetadata:
        key = normalize_key(key)
        body, metadata = self._download_bytes(key)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(body)
        return metadata

    def _upload_bytes(self, key: str, body: bytes, *, overwrite: bool) -> StorageMetadata:
        key = normalize_key(key)
        response = self._api(
            "GET",
            "/resources/upload",
            params={"path": self._path(key), "overwrite": "true" if overwrite else "false"},
        )
        if response.status == 409:
            if not overwrite:
                raise StorageConflict("Ресурс уже существует на Яндекс Диске.")
            raise StorageConflict("Яндекс Диск отклонил перезапись ресурса.")
        if response.status in (401, 403):
            raise StorageError("Яндекс Диск отклонил авторизацию или права записи.")
        if response.status < 200 or response.status >= 300:
            raise StorageUnavailable(f"Не удалось получить ссылку загрузки Яндекс Диска (HTTP {response.status}).")
        href = self._json(response, "upload link").get("href")
        if not isinstance(href, str) or not href.startswith("https://"):
            raise StorageError("Яндекс Диск не вернул безопасную HTTPS-ссылку записи.")
        try:
            uploaded = self._transport.request(
                "PUT",
                href,
                headers={"Content-Type": "application/octet-stream"},
                body=body,
                timeout=self._timeout,
            )
        except StorageUnavailable as exc:
            # The request may have reached Yandex even when its response was lost.
            # Keep the caller's lock instead of allowing a second writer in.
            raise StorageLocked(
                "Ответ Яндекс Диска на загрузку потерян; результат операции неизвестен. "
                "Облачная блокировка должна остаться до ручной проверки."
            ) from exc
        if uploaded.status == 409:
            raise StorageConflict("Яндекс Диск обнаружил конфликт записи.")
        if uploaded.status >= 500:
            raise StorageLocked(
                f"Яндекс Диск вернул HTTP {uploaded.status} после отправки файла; "
                "результат записи неизвестен, блокировка сохранена."
            )
        if uploaded.status < 200 or uploaded.status >= 300:
            raise StorageUnavailable(f"Не удалось передать файл на Яндекс Диск (HTTP {uploaded.status}).")

        # A successful PUT response can precede resource visibility. Confirm the
        # exact size/hash before allowing the writer lock to be released.
        import time

        expected_sha = hashlib.sha256(body).hexdigest()
        for _ in range(60):
            try:
                metadata = self.stat(key)
            except StorageUnavailable as exc:
                raise StorageLocked(
                    "Не удалось подтвердить завершение загрузки Яндекс Диска. "
                    "Блокировка сохранена для безопасного восстановления."
                ) from exc
            if (
                metadata is not None
                and metadata.size == len(body)
                and (
                    not metadata.content_hash
                    or metadata.content_hash.lower() == expected_sha
                )
            ):
                return metadata
            time.sleep(1)

        raise StorageLocked(
            "Яндекс Диск не подтвердил точный размер и контрольную сумму загруженного файла. "
            "Блокировка сохранена; повторную запись выполнять нельзя."
        )

    def _lock_key(self, key: str) -> str:
        return key + ".lgr-lock"

    def inspect_lock(self, key: str) -> dict | None:
        """Read a Yandex lock without changing it; returns only validated metadata."""
        import tempfile

        self._ensure_open()
        lock_key = self._lock_key(normalize_key(key))
        metadata = self.stat(lock_key)
        if metadata is None:
            return None
        with tempfile.TemporaryDirectory(prefix="lgr-yadisk-lock-inspect-") as temp:
            path = Path(temp) / "lock.json"
            self.download(lock_key, path)
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise StorageLocked(
                    "Файл облачной блокировки существует, но его содержимое нельзя проверить."
                ) from exc
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("owner"), str)
            or not payload["owner"]
            or not isinstance(payload.get("device"), str)
            or not isinstance(payload.get("created"), str)
            or payload.get("protocol") != 1
        ):
            raise StorageLocked(
                "Файл облачной блокировки имеет неизвестный формат; автоматическое удаление запрещено."
            )
        return {
            "owner": payload["owner"],
            "device": payload["device"],
            "created": payload["created"],
            "revision": metadata.revision,
        }

    def remove_stale_lock(self, key: str, expected_owner: str) -> None:
        """Remove a manually confirmed orphan lock only if its owner still matches."""
        import hmac

        if not isinstance(expected_owner, str) or not expected_owner:
            raise StorageLocked("Не указан ID владельца облачной блокировки.")
        lock_key = self._lock_key(normalize_key(key))
        info = self.inspect_lock(key)
        if info is None:
            raise StorageLocked("Облачная блокировка уже отсутствует.")
        if not hmac.compare_digest(info["owner"], expected_owner):
            raise StorageLocked(
                "ID владельца изменился или введён неверно. Блокировка оставлена."
            )
        self._release_lock(lock_key, expected_owner)

    def _acquire_lock(self, key: str) -> tuple[str, str]:
        import uuid
        from datetime import datetime, timezone

        lock_key = self._lock_key(key)
        owner = uuid.uuid4().hex
        body = json.dumps(
            {
                "owner": owner,
                "device": self._device,
                "created": datetime.now(timezone.utc).isoformat(),
                "protocol": 1,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        try:
            self._upload_bytes(lock_key, body, overwrite=False)
        except StorageConflict as exc:
            raise StorageLocked(
                "Облачная блокировка LifeGraph уже существует. Возможно, второй ПК "
                "выполняет обмен или предыдущий сеанс завершился аварийно. "
                "Не удаляйте блокировку, пока не проверите оба компьютера."
            ) from exc
        return lock_key, owner

    def _wait_operation(self, href: str) -> None:
        import time
        from urllib.parse import urlparse

        parsed = urlparse(href)
        if parsed.scheme != "https" or parsed.netloc != "cloud-api.yandex.net":
            raise StorageLocked("Яндекс Диск вернул неожиданный адрес операции удаления.")
        for _ in range(60):
            response = self._transport.request(
                "GET", href, headers=self._headers(), timeout=self._timeout
            )
            if response.status < 200 or response.status >= 300:
                raise StorageLocked("Не удалось проверить завершение операции Яндекс Диска.")
            state = self._json(response, "operation status").get("status")
            if state == "success":
                return
            if state in ("failed", "error"):
                raise StorageLocked("Яндекс Диск не смог завершить удаление блокировки.")
            time.sleep(1)
        raise StorageLocked("Истекло время ожидания удаления облачной блокировки.")

    def _release_lock(self, lock_key: str, owner: str) -> None:
        import tempfile

        metadata = self.stat(lock_key)
        if metadata is None:
            return
        with tempfile.TemporaryDirectory(prefix="lgr-yadisk-lock-") as temp:
            path = Path(temp) / "lock.json"
            self.download(lock_key, path)
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise StorageLocked("Не удалось проверить владельца облачной блокировки.") from exc
        if payload.get("owner") != owner:
            raise StorageLocked("Владение облачной блокировкой изменилось; блокировка не снята.")
        response = self._api(
            "DELETE",
            "/resources",
            params={"path": self._path(lock_key), "permanently": "true"},
        )
        if response.status == 202:
            href = self._json(response, "lock deletion").get("href")
            if not isinstance(href, str):
                raise StorageLocked("Яндекс Диск не вернул статус операции удаления блокировки.")
            self._wait_operation(href)
        elif response.status not in (200, 204, 404):
            raise StorageLocked("Запись завершена, но облачную блокировку не удалось снять.")
        if self.stat(lock_key) is not None:
            raise StorageLocked("Яндекс Диск подтвердил запрос, но блокировка всё ещё существует.")

    def publish(
        self,
        key: str,
        source: Path,
        *,
        expected_revision: str | None,
    ) -> StorageMetadata:
        key = normalize_key(key)
        source = ensure_file(source)
        self._ensure_parent(key)
        body = source.read_bytes()
        lock_key, owner = self._acquire_lock(key)
        result = None
        operation_error = None
        preserve_lock = False
        try:
            current = self.stat(key)
            if expected_revision is None:
                if current is not None:
                    raise StorageConflict("Файл уже существует на Яндекс Диске; создание отменено.")
                result = self._upload_bytes(key, body, overwrite=False)
            else:
                if current is None or current.revision != expected_revision:
                    raise StorageConflict(
                        "Ревизия Яндекс Диска изменилась. Локальные данные не опубликованы."
                    )
                result = self._upload_bytes(key, body, overwrite=True)
        except StorageLocked as exc:
            operation_error = exc
            preserve_lock = True
        except Exception as exc:
            operation_error = exc

        if preserve_lock:
            raise StorageLocked(
                "Результат облачной записи неизвестен. Блокировка LifeGraph оставлена; "
                "проверьте состояние файла перед ручным снятием блокировки."
            ) from operation_error

        try:
            self._release_lock(lock_key, owner)
        except Exception as release_error:
            if operation_error is not None:
                raise StorageLocked(
                    "Операция публикации не завершена и облачная блокировка осталась. "
                    "Обе версии сохранены; проверьте состояние блокировки."
                ) from operation_error
            raise StorageLocked(
                "Файл мог быть опубликован, но блокировка не снята. "
                "Не повторяйте запись до проверки облачного состояния."
            ) from release_error
        if operation_error is not None:
            raise operation_error
        assert result is not None
        return result

    def _current_token(self) -> str:
        if self._closed:
            raise StorageError("Yandex Disk storage adapter is already closed.")
        token = self._token_source() if callable(self._token_source) else self._token_source
        if not isinstance(token, str) or not token:
            raise StorageError("Yandex Disk OAuth token is unavailable.")
        return token

    def _ensure_open(self) -> None:
        if self._closed:
            raise StorageError("Yandex Disk storage adapter is already closed.")

    def close(self) -> None:
        self._closed = True
        self._token_source = None
