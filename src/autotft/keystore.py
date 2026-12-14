"""The Riot API key in the Windows Credential Manager instead of settings.env in plain text.

Windows encrypts the credential with the user's login (DPAPI): a copy of the AutoTFT folder no
longer carries the key. AutoTFT.exe moves a key found in settings.env there at launch, and
settings.env then only says ``AUTOTFT_KEY_STORE=windows``. Elsewhere (Linux, macOS, the source
install) the key stays where it was: ``.env`` or the environment.
"""

from __future__ import annotations

import sys

TARGET = "AutoTFT/RiotApiKey"
MARKER = "AUTOTFT_KEY_STORE"
WINDOWS = "windows"


class _WindowsCredentials:
    """CredReadW / CredWriteW / CredDeleteW from advapi32, through ctypes: no extra package."""

    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2
    ERROR_NOT_FOUND = 1168

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        self.ctypes = ctypes
        self.CREDENTIAL = CREDENTIAL
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self.read_fn = advapi.CredReadW
        self.read_fn.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
        self.read_fn.restype = wintypes.BOOL
        self.write_fn = advapi.CredWriteW
        self.write_fn.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
        self.write_fn.restype = wintypes.BOOL
        self.delete_fn = advapi.CredDeleteW
        self.delete_fn.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self.delete_fn.restype = wintypes.BOOL
        self.free_fn = advapi.CredFree
        self.free_fn.argtypes = [ctypes.c_void_p]

    def read(self, target: str) -> str | None:
        ctypes = self.ctypes
        found = ctypes.POINTER(self.CREDENTIAL)()
        if not self.read_fn(target, self.CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
            if ctypes.get_last_error() == self.ERROR_NOT_FOUND:
                return None
            raise OSError(ctypes.get_last_error(), "CredReadW failed")
        try:
            cred = found.contents
            return ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize).decode("utf-8")
        finally:
            self.free_fn(found)

    def write(self, target: str, secret: str) -> None:
        ctypes = self.ctypes
        blob = secret.encode("utf-8")
        buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = self.CREDENTIAL()
        cred.Type = self.CRED_TYPE_GENERIC
        cred.TargetName = target
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = self.CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = "AutoTFT"
        if not self.write_fn(ctypes.byref(cred), 0):
            raise OSError(ctypes.get_last_error(), "CredWriteW failed")

    def delete(self, target: str) -> None:
        if not self.delete_fn(target, self.CRED_TYPE_GENERIC, 0):
            if self.ctypes.get_last_error() != self.ERROR_NOT_FOUND:
                raise OSError(self.ctypes.get_last_error(), "CredDeleteW failed")


_backend = None


def backend():
    """The Windows Credential Manager, or ``None`` on another system."""
    global _backend
    if _backend is None and sys.platform == "win32":
        _backend = _WindowsCredentials()
    return _backend


def available() -> bool:
    return backend() is not None


def read_key() -> str | None:
    store = backend()
    if store is None:
        return None
    try:
        return store.read(TARGET)
    except OSError:
        return None


def write_key(key: str) -> bool:
    """Save the key; ``True`` once it reads back the same."""
    store = backend()
    if store is None:
        return False
    try:
        store.write(TARGET, key)
    except OSError:
        return False
    return read_key() == key


def delete_key() -> None:
    store = backend()
    if store is not None:
        try:
            store.delete(TARGET)
        except OSError:
            pass
