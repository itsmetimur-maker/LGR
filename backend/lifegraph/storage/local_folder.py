"""Legacy local-folder transport for desktop cloud-sync clients.

This adapter preserves compatibility with a locally synchronized folder. It
intentionally does NOT claim distributed compare-and-swap: Dropbox/Drive desktop
clients replicate files asynchronously and a local os.replace() is not a
server-side concurrency primitive.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from .base import (
    ProviderCapabilities,
    StorageConflict,
    StorageError,
    StorageMetadata,
    StorageProvider,
    ensure_file,
    normalize_key,
)


class LocalFolderStorage(StorageProvider):
    provider_id = "local-folder"
    capabilities = ProviderCapabilities(
        compare_and_swap=False,
        create_only=False,
        cooperative_lock=False,
        multi_device_safe=False,
    )

    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise StorageError("Локальная папка облачного клиента недоступна.")

    def _path(self, key: str) -> Path:
        relative = normalize_key(key)
        candidate = (self.root / Path(*relative.split("/"))).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("Storage object key escapes the configured folder.")
        return candidate

    @staticmethod
    def _metadata(key: str, path: Path) -> StorageMetadata:
        raw = path.read_bytes()
        return StorageMetadata(
            key=key,
            revision=hashlib.sha256(raw).hexdigest(),
            size=len(raw),
            content_hash=hashlib.sha256(raw).hexdigest(),
        )

    def stat(self, key: str) -> StorageMetadata | None:
        key = normalize_key(key)
        path = self._path(key)
        if not path.is_file():
            return None
        return self._metadata(key, path)

    def download(self, key: str, destination: Path) -> StorageMetadata:
        key = normalize_key(key)
        source = self._path(key)
        if not source.is_file():
            raise StorageError("Облачный файл не найден.")
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as src, destination.open("wb") as dst:
            while True:
                block = src.read(1024 * 1024)
                if not block:
                    break
                dst.write(block)
        return self._metadata(key, source)

    def publish(
        self,
        key: str,
        source: Path,
        *,
        expected_revision: str | None,
    ) -> StorageMetadata:
        key = normalize_key(key)
        source = ensure_file(source)
        target = self._path(key)
        current = self.stat(key)
        if expected_revision is None:
            if current is not None:
                raise StorageConflict("Файл уже существует; создание отменено.")
        elif current is None or current.revision != expected_revision:
            raise StorageConflict("Локальная копия облачного файла устарела.")

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix="." + target.name + ".", suffix=".tmp", dir=str(target.parent)
        )
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as stream, source.open("rb") as src:
                while True:
                    block = src.read(1024 * 1024)
                    if not block:
                        break
                    stream.write(block)
                stream.flush()
                os.fsync(stream.fileno())
            # This rename is atomic only on this machine. It is not a distributed CAS.
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        return self._metadata(key, target)

    def close(self) -> None:
        return None
