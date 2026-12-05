"""Read the existing current-user DPAPI connector; no login or credential writes."""
import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import os
from pathlib import Path
import re

HEADER = b"GOLDENBELL-TELEGRAM-DPAPI-1\0"
MAX_BYTES = 64 * 1024


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data, decrypt=False):
    if os.name != "nt":
        raise OSError("Windows DPAPI is required")
    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = _Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p if decrypt else wintypes.LPCWSTR,
                          ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                          wintypes.DWORD, ctypes.POINTER(_Blob)]
    operation.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    description = None if decrypt else "Golden Bell Telegram connector"
    if not operation(ctypes.byref(source), description, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Local credential protection failed")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel.LocalFree(result.pbData)


def _validate_credentials(document):
    fields = {"schema", "TG_API_ID", "TG_API_HASH", "TG_SESSION", "created_at"}
    if not isinstance(document, dict) or set(document) != fields or type(document["schema"]) is not int or document["schema"] != 1:
        raise ValueError("Invalid local credential document")
    if type(document["TG_API_ID"]) is not int or not 0 < document["TG_API_ID"] < 2**31:
        raise ValueError("Invalid local API ID")
    if not isinstance(document["TG_API_HASH"], str) or not re.fullmatch(r"[0-9a-fA-F]{32}", document["TG_API_HASH"]):
        raise ValueError("Invalid local API hash")
    session = document["TG_SESSION"]
    if not isinstance(session, str) or not session or len(session) > 8192 or not session.isascii() or not session.isprintable():
        raise ValueError("Invalid local session")
    try:
        timestamp = datetime.fromisoformat(document["created_at"])
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Invalid local credential timestamp") from None
    return dict(document)


def load_credentials(path, *, unprotector=None):
    """Never log or display the returned document or exceptions from DPAPI."""
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or not data.startswith(HEADER):
        raise ValueError("Invalid protected credential file")
    plain = (unprotector or (lambda value: _dpapi(value, decrypt=True)))(data[len(HEADER):])
    if not isinstance(plain, bytes) or len(plain) > MAX_BYTES:
        raise ValueError("Invalid local credential size")
    try:
        document = json.loads(plain.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError("Invalid local credential document") from None
    return _validate_credentials(document)
