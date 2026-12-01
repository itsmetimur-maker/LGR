"""Opt-in password storage using Windows DPAPI, current user scope.

Never stores plaintext on disk; never sends password to the browser or cloud.
A copy of the encrypted file on another PC is not a portable password backup.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import cloud_sync
from .config import Config


def supported() -> bool:
    return os.name == "nt"


def path(cfg: Config) -> Path:
    return cfg.data_dir / "cloud-sync-secret.bin"


def _dpapi(data: bytes, *, decrypt: bool) -> bytes:
    if not supported():
        raise cloud_sync.SyncError("Запоминание пароля доступно только в Windows.")
    import ctypes as c
    from ctypes import wintypes as w

    class Blob(c.Structure):
        _fields_ = [("cbData", w.DWORD), ("pbData", c.POINTER(c.c_ubyte))]

    crypt = c.WinDLL("crypt32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    buffer = (c.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), c.cast(buffer, c.POINTER(c.c_ubyte)))
    result = Blob()
    func = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    # The second argument is optional description output on decrypt, input on encrypt.
    func.argtypes = [c.POINTER(Blob), c.c_void_p, c.POINTER(Blob), c.c_void_p,
                     c.c_void_p, w.DWORD, c.POINTER(Blob)]
    func.restype = w.BOOL
    kernel.LocalFree.argtypes = [c.c_void_p]
    kernel.LocalFree.restype = c.c_void_p
    # CRYPTPROTECT_UI_FORBIDDEN; no LOCAL_MACHINE flag (bound to current user).
    if not func(c.byref(source), None, None, None, None, 1, c.byref(result)):
        raise cloud_sync.SyncError("Windows не смогла защитить или прочитать пароль. Используйте sync.bat forget и повторите подключение.")
    try:
        return c.string_at(result.pbData, result.cbData)
    finally:
        if result.pbData:
            c.memset(result.pbData, 0, result.cbData)
            kernel.LocalFree(c.cast(result.pbData, c.c_void_p))


def load(cfg: Config) -> str | None:
    p = path(cfg)
    if not supported() or not p.exists():
        return None
    try:
        return _dpapi(p.read_bytes(), decrypt=True).decode("utf-8")
    except (OSError, UnicodeError) as e:
        raise cloud_sync.SyncError("Не удалось прочитать сохранённый пароль. Используйте sync.bat forget.") from e


def save(cfg: Config, password: str):
    cloud_sync.atomic_bytes(path(cfg), _dpapi(password.encode("utf-8"), decrypt=False))


def forget(cfg: Config):
    path(cfg).unlink(missing_ok=True)
