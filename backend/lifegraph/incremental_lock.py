"""Cross-process lock for sync operations on one local LifeGraph data directory."""
from __future__ import annotations

import os
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Iterator, TypeVar

from .config import Config


_registry_guard = Lock()
_held_paths: set[str] = set()


class SyncLockError(RuntimeError):
    """Another LifeGraph sync process already owns the local sync lock."""


@contextmanager
def process_lock(cfg: Config) -> Iterator[None]:
    """Acquire a non-blocking OS lock; the lock file itself is persistent and harmless."""
    cfg.ensure()
    path = cfg.data_dir / ".lifegraph-sync-v2.lock"
    canonical = str(path.resolve()).casefold()
    with _registry_guard:
        if canonical in _held_paths:
            raise SyncLockError(
                "Другой процесс LifeGraph (приложение или синхронизация) уже использует локальную базу."
            )
        _held_paths.add(canonical)

    stream = None
    locked = False
    try:
        stream = path.open("a+b")
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise SyncLockError(
                    "Другой процесс LifeGraph уже выполняет синхронизацию."
                ) from exc
        else:
            import fcntl
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise SyncLockError(
                    "Другой процесс LifeGraph уже выполняет синхронизацию."
                ) from exc
        locked = True
        yield
    finally:
        try:
            if stream is not None:
                if locked:
                    try:
                        stream.seek(0)
                        if os.name == "nt":
                            import msvcrt
                            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
                    finally:
                        stream.close()
                else:
                    stream.close()
        finally:
            with _registry_guard:
                _held_paths.discard(canonical)


F = TypeVar("F", bound=Callable[..., Any])


def locked_sync(function: F) -> F:
    """Decorate a public sync operation whose first argument is Config."""
    @wraps(function)
    def wrapped(cfg: Config, *args: Any, **kwargs: Any) -> Any:
        with process_lock(cfg):
            return function(cfg, *args, **kwargs)
    return wrapped  # type: ignore[return-value]
