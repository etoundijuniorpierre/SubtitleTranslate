"""Clé API dans le Gestionnaire d'identification de Windows, sans bibliothèque tierce."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

TARGET = "TraducteurSousTitres/claude"
_GENERIC, _LOCAL_MACHINE = 1, 2


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.c_void_p), ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


def _library():
    library = ctypes.WinDLL("advapi32", use_last_error=True)
    library.CredReadW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_Credential))]
    library.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
    library.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    library.CredFree.argtypes = [ctypes.c_void_p]
    library.CredFree.restype = None
    return library


def load_key(target: str = TARGET) -> str:
    if sys.platform != "win32":
        return ""
    library = _library()
    found = ctypes.POINTER(_Credential)()
    if not library.CredReadW(target, _GENERIC, 0, ctypes.byref(found)):
        return ""
    try:
        credential = found.contents
        return ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize).decode("utf-8", "replace")
    finally:
        library.CredFree(found)


def store_key(key: str, target: str = TARGET) -> bool:
    """Enregistre la clé, ou l'efface si elle est vide. Faux si Windows refuse."""
    if sys.platform != "win32":
        return False
    library = _library()
    if not key:
        return bool(library.CredDeleteW(target, _GENERIC, 0)) or not load_key(target)
    data = ctypes.create_string_buffer(key.encode("utf-8"))
    credential = _Credential(
        Type=_GENERIC, TargetName=target, UserName="claude", Persist=_LOCAL_MACHINE,
        CredentialBlob=ctypes.cast(data, ctypes.c_void_p), CredentialBlobSize=len(data) - 1,
    )
    return bool(library.CredWriteW(ctypes.byref(credential), 0))
