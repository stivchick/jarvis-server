"""Один запущенный ассистент на компьютер. Повторный запуск не поднимает второй сервер, а просит
первый открыть окно. Объекты Windows (мьютекс и события) исчезают вместе с процессом, даже упавшим."""

import ctypes
import hashlib
import logging
import threading
from collections.abc import Callable
from ctypes import wintypes

from assistant.config import SERVER_DIR

log = logging.getLogger(__name__)

_ALREADY_EXISTS = 183
_SIGNALED = 0
_ANY_PROCESS = 0xFFFFFFFF
_POLL_MS = 200


def default_name() -> str:
    """Своё для каждой папки с ассистентом; порт не годится: его могли поменять при работающей копии."""
    return "JarvisAssistant-" + hashlib.sha256(str(SERVER_DIR).lower().encode()).hexdigest()[:16]


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


class SingleInstance:
    """first — этот запуск первый. Первый слушает просьбы показать окно, остальные только просят."""

    def __init__(self, name: str) -> None:
        self._kernel32 = _kernel32()
        self._handles: list[int] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Мьютекс не захватывается: важно только, существует ли он.
        self._create(self._kernel32.CreateMutexW, None, False, f"Local\\{name}")
        self.first = ctypes.get_last_error() != _ALREADY_EXISTS
        # Автосброс: просьба, пришедшая пока первый ещё запускается, дождётся его.
        self._show = self._create(self._kernel32.CreateEventW, None, False, False, f"Local\\{name}-show")
        self._quitting = self._create(self._kernel32.CreateEventW, None, True, False, f"Local\\{name}-quit")

    def _create(self, function, *args) -> int:
        handle = function(*args)
        if not handle:
            failure = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise failure
        self._handles.append(handle)
        return handle

    def ask_to_show(self) -> bool:
        """Из повторного запуска. False — первый уже выключается и окно не откроет."""
        if self._kernel32.WaitForSingleObject(self._quitting, 0) == _SIGNALED:
            return False
        # Право вывести окно вперёд есть у того, кого только что запустил пользователь: передаём его первому.
        ctypes.windll.user32.AllowSetForegroundWindow(_ANY_PROCESS)
        self._kernel32.SetEvent(self._show)
        return True

    def announce_quit(self) -> None:
        self._kernel32.SetEvent(self._quitting)

    def listen(self, on_show: Callable[[], None]) -> None:
        def run() -> None:
            while not self._stop.is_set():
                if self._kernel32.WaitForSingleObject(self._show, _POLL_MS) != _SIGNALED:
                    continue
                if self._stop.is_set():
                    break
                try:
                    on_show()
                except Exception:  # поток должен дождаться следующих запусков
                    log.exception("Не удалось показать окно по повторному запуску")

        self._thread = threading.Thread(target=run, name="instance", daemon=True)
        self._thread.start()

    def stop_listening(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)
            self._thread = None

    def close(self) -> None:
        self.stop_listening()
        while self._handles:
            self._kernel32.CloseHandle(self._handles.pop())
