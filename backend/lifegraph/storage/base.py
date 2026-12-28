"""Provider-neutral storage contract.

All providers expose the same revision-aware object operations. A provider must
never silently turn a conditional update into an unconditional overwrite.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
import re


class StorageError(RuntimeError):
    """Base error for remote-storage operations."""


class StorageUnavailable(StorageError):
    """The provider cannot currently be reached."""


class StorageConflict(StorageError):
    """The object changed since the caller last read it."""


class StorageLocked(StorageError):
    """Another LifeGraph writer currently owns the provider lock."""


@dataclass(frozen=True)
class ProviderCapabilities:
    """Concurrency guarantees offered by a provider adapter.

    compare_and_swap:
        The server atomically checks the expected revision on replacement.
    create_only:
        The server atomically refuses creation when the object already exists.
    cooperative_lock:
        All LifeGraph clients can serialize writers through a provider-side lock.
    multi_device_safe:
        Concurrent LifeGraph writers are protected by one of the mechanisms above.
    """

    compare_and_swap: bool
    create_only: bool
    cooperative_lock: bool
    multi_device_safe: bool


@dataclass(frozen=True)
class StorageMetadata:
    key: str
    revision: str
    size: int
    content_hash: str | None = None
    modified: str | None = None


def normalize_key(key: str) -> str:
    """Normalize a provider-relative object key and reject path traversal."""
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Storage object key must be a non-empty string.")
    value = key.replace("\\", "/").strip("/")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("Storage object key contains an unsafe path segment.")
    if any(":" in part for part in parts):
        raise ValueError("Storage object key must be provider-relative.")
    return "/".join(parts)


class StorageProvider(ABC):
    """Common interface for encrypted snapshot object storage."""

    provider_id: str
    capabilities: ProviderCapabilities

    @abstractmethod
    def stat(self, key: str) -> StorageMetadata | None:
        """Return metadata for an object, or None when it does not exist."""

    @abstractmethod
    def download(self, key: str, destination: Path) -> StorageMetadata:
        """Download one complete object and return the metadata observed."""

    @abstractmethod
    def publish(
        self,
        key: str,
        source: Path,
        *,
        expected_revision: str | None,
    ) -> StorageMetadata:
        """Create or replace an object under an explicit concurrency condition.

        expected_revision=None means create-only. A non-empty value means update
        only the exact revision previously observed by the caller.
        Implementations that cannot enforce this contract must expose that
        limitation in capabilities and reject unsafe multi-writer operation.
        """

    @abstractmethod
    def close(self) -> None:
        """Release provider resources. Must be safe to call more than once."""

    def require_multi_device_safety(self) -> None:
        if not self.capabilities.multi_device_safe:
            raise StorageError(
                f"Провайдер {self.provider_id} не гарантирует безопасную "
                "конкурентную запись с нескольких компьютеров."
            )


def ensure_file(source: Path) -> Path:
    path = Path(source)
    if not path.is_file():
        raise StorageError(f"Файл для публикации не найден: {path.name}")
    return path
