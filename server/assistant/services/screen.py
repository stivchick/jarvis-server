"""Снимок экрана ПК по кнопке в приложении. Только в память: ни на диск, ни в чат, ни в Gemini.
Это не инструмент: модель не может ни вызвать снимок, ни увидеть его."""

import ctypes
import io
import logging
import os
import threading
from dataclasses import dataclass

from assistant.errors import ToolError

log = logging.getLogger(__name__)

JPEG_QUALITY = 80
PER_MONITOR_AWARE = -4  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
PRIMARY = 0x1           # MONITORINFOF_PRIMARY

_lock = threading.Lock()  # по одному: каждый снимок занимает десятки мегабайт


@dataclass(frozen=True)
class Monitor:
    """Прямоугольник в настоящих пикселях общего рабочего стола; левее и выше основного — отрицательные."""

    left: int
    top: int
    right: int
    bottom: int
    primary: bool

    @property
    def box(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.right, self.bottom


def monitors() -> list[Monitor]:
    """Основной первым, остальные слева направо. Номер монитора для клиента — место в этом списке с 1."""
    if os.name != "nt":
        raise ToolError("Эта функция работает только в Windows.")
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("area", wintypes.RECT), ("work", wintypes.RECT),
                    ("flags", wintypes.DWORD)]

    user32 = ctypes.WinDLL("user32")  # свой экземпляр: типы аргументов не задевают другие модули
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                       ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, callback_type, wintypes.LPARAM]
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(Info)]
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    found: list[Monitor] = []

    def visit(handle, _dc, _rect, _data):
        info = Info(size=ctypes.sizeof(Info))
        if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            area = info.area
            found.append(Monitor(area.left, area.top, area.right, area.bottom, bool(info.flags & PRIMARY)))
        return True

    # Иначе при масштабе 125–200 % Windows сообщает уменьшенные размеры, и снимок обрезался бы.
    previous = user32.SetThreadDpiAwarenessContext(PER_MONITOR_AWARE)
    try:
        user32.EnumDisplayMonitors(None, None, callback_type(visit), 0)
    finally:
        if previous:
            user32.SetThreadDpiAwarenessContext(previous)
    if not found:
        raise ToolError("Windows не сообщила ни об одном мониторе.")
    return sorted(found, key=lambda m: (not m.primary, m.left, m.top))


def capture(number: int) -> bytes:
    """JPEG одного монитора."""
    found = monitors()
    if not 1 <= number <= len(found):
        raise ToolError("Такого монитора нет: возможно, его отключили. Нажмите кнопку ещё раз.")
    from PIL import ImageGrab

    with _lock:
        try:
            image = ImageGrab.grab(bbox=found[number - 1].box, all_screens=True)
            out = io.BytesIO()
            image.save(out, "JPEG", quality=JPEG_QUALITY)
        except OSError as exc:
            log.warning("Снимок экрана не сделан: %s", exc)
            raise ToolError("Не удалось снять экран. Возможно, компьютер заблокирован.") from exc
    return out.getvalue()
