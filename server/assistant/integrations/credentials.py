"""Секреты интеграций (токены Google, токен GitHub) — только в Диспетчере учётных данных Windows.

Диспетчер хранит запись зашифрованной DPAPI для текущего пользователя Windows (не файл в папке проекта): её не видят
поиск файлов, чтение, «Файлы», поиск по смыслу и отправка на телефон. Своей криптографии здесь нет. Если хранилище
недоступно (не Windows, сбой API), секрет не сохраняется вовсе — запасного варианта «в открытом виде» нет.

Оговорка: любая программа, запущенная от имени того же пользователя Windows, может прочитать такую запись. Поэтому
локальные MCP-серверы подключаются только проверенные (server/MCP.md)."""

import ctypes
import json
import logging
import os
import threading
from typing import Any, Protocol

log = logging.getLogger(__name__)

PREFIX = "Jarvis/integration/"
MAX_BLOB = 5 * 512           # CRED_MAX_CREDENTIAL_BLOB_SIZE
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class SecretStoreError(Exception):
    """Без текста секрета: сообщение безопасно показывать."""


class SecretStore(Protocol):
    available: bool

    def get(self, name: str) -> dict[str, Any] | None: ...
    def put(self, name: str, value: dict[str, Any]) -> None: ...
    def delete(self, name: str) -> None: ...


class UnavailableStore:
    """Нет безопасного хранилища: интеграции честно отказываются сохранять долгоживущие секреты."""

    available = False

    def get(self, name: str) -> dict[str, Any] | None:
        return None

    def put(self, name: str, value: dict[str, Any]) -> None:
        raise SecretStoreError("Защищённое хранилище Windows недоступно: секрет не сохранён.")

    def delete(self, name: str) -> None:
        return None


class MemorySecrets:
    """Для тестов: в памяти процесса, на диск ничего не пишет."""

    available = True

    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def get(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            value = self.items.get(name)
            return dict(value) if value is not None else None

    def put(self, name: str, value: dict[str, Any]) -> None:
        if len(json.dumps(value).encode()) > MAX_BLOB:
            raise SecretStoreError("Секрет слишком большой для хранилища Windows.")
        with self._lock:
            self.items[name] = dict(value)

    def delete(self, name: str) -> None:
        with self._lock:
            self.items.pop(name, None)


class WindowsCredentials:
    """CredWriteW / CredReadW / CredDeleteW (advapi32): тип GENERIC, хранится для этого пользователя на этом ПК."""

    def __init__(self) -> None:
        self.available = False
        self._lock = threading.Lock()
        if os.name != "nt":
            return
        try:
            self._setup()
            self.available = True
        except (OSError, AttributeError) as exc:
            log.warning("Диспетчер учётных данных Windows недоступен: %s", type(exc).__name__)

    def _setup(self) -> None:
        from ctypes import wintypes

        class Credential(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                        ("UserName", wintypes.LPWSTR)]

        self._Credential = Credential
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self._write = advapi.CredWriteW
        self._write.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
        self._write.restype = wintypes.BOOL
        self._read = advapi.CredReadW
        self._read.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(Credential))]
        self._read.restype = wintypes.BOOL
        self._delete = advapi.CredDeleteW
        self._delete.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._delete.restype = wintypes.BOOL
        self._free = advapi.CredFree
        self._free.argtypes = [ctypes.c_void_p]

    def get(self, name: str) -> dict[str, Any] | None:
        if not self.available:
            return None
        found = ctypes.POINTER(self._Credential)()
        with self._lock:
            if not self._read(PREFIX + name, CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
                code = ctypes.get_last_error()
                if code != ERROR_NOT_FOUND:
                    log.warning("Секрет %s не прочитан: код %s", name, code)
                return None
            try:
                size = found.contents.CredentialBlobSize
                raw = bytes(found.contents.CredentialBlob[:size])
            finally:
                self._free(found)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            log.warning("Секрет %s повреждён: считается отсутствующим", name)
            return None
        return value if isinstance(value, dict) else None

    def put(self, name: str, value: dict[str, Any]) -> None:
        if not self.available:
            raise SecretStoreError("Защищённое хранилище Windows недоступно: секрет не сохранён.")
        raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
        if len(raw) > MAX_BLOB:
            raise SecretStoreError("Секрет слишком большой для хранилища Windows.")
        blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        credential = self._Credential()
        credential.Type = CRED_TYPE_GENERIC
        credential.TargetName = PREFIX + name
        credential.CredentialBlobSize = len(raw)
        credential.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
        credential.Persist = CRED_PERSIST_LOCAL_MACHINE
        credential.UserName = "jarvis"
        with self._lock:
            if not self._write(ctypes.byref(credential), 0):
                raise SecretStoreError(f"Секрет не сохранён в хранилище Windows (код {ctypes.get_last_error()}).")

    def delete(self, name: str) -> None:
        if not self.available:
            return
        with self._lock:
            if not self._delete(PREFIX + name, CRED_TYPE_GENERIC, 0):
                code = ctypes.get_last_error()
                if code != ERROR_NOT_FOUND:
                    raise SecretStoreError(f"Секрет не удалён из хранилища Windows (код {code}).")
