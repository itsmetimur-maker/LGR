"""Windows CurrentUser DPAPI for API credentials."""
from __future__ import annotations

import os
from .base import StorageError


def _dpapi(data: bytes, *, decrypt: bool) -> bytes:
    if os.name != "nt":
        raise StorageError("Запоминание пароля доступно только в Windows.")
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
        raise StorageError("Windows не смогла защитить или прочитать пароль. Повторите подключение через provider_sync.py connect.")
    try:
        return c.string_at(result.pbData, result.cbData)
    finally:
        if result.pbData:
            c.memset(result.pbData, 0, result.cbData)
            kernel.LocalFree(c.cast(result.pbData, c.c_void_p))
