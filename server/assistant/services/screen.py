"""Снимок экрана ПК. Два разных назначения с разными правами:
- capture — «Показать экран» на телефоне (право screen): только в память, ни на диск, ни в чат, ни в Gemini;
- png — анализ экрана JARVIS Vision (право vision_screen): только по явной просьбе, дальше — vision/."""

import ctypes
import io
import logging
import os
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

from assistant.errors import ToolError

if TYPE_CHECKING:
    from PIL import Image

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


def grab(number: int) -> "Image.Image":
    """Пиксели одного монитора без сжатия (для анализа нужен чёткий текст). Только выбранный монитор, не все."""
    found = monitors()
    if not 1 <= number <= len(found):
        raise ToolError("Такого монитора нет: возможно, его отключили. Выберите монитор ещё раз.")
    from PIL import ImageGrab

    with _lock:
        try:
            return ImageGrab.grab(bbox=found[number - 1].box, all_screens=True)
        except OSError as exc:
            log.warning("Снимок экрана не сделан: %s", exc)
            raise ToolError("Не удалось снять экран: компьютер заблокирован, экран выключен или Windows не дала "
                            "доступ. Защищённые окна (DRM, ввод пароля) на снимке бывают чёрными.") from exc


def grab_box(box: tuple[int, int, int, int]) -> "Image.Image":
    """Пиксели прямоугольника общего рабочего стола (окно, часть экрана) — для Computer Use (core/computer.py)."""
    from PIL import ImageGrab

    with _lock:
        try:
            return ImageGrab.grab(bbox=box, all_screens=True)
        except OSError as exc:
            log.warning("Снимок области не сделан: %s", exc)
            raise ToolError("Не удалось снять экран: компьютер заблокирован или Windows не дала доступ.") from exc


def capture(number: int) -> bytes:
    """JPEG одного монитора — для показа на телефоне (в Gemini не уходит)."""
    image = grab(number)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


def png(number: int) -> bytes:
    """PNG одного монитора — для анализа (без потерь: дальше его готовит vision/images.py)."""
    image = grab(number)
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=1)
    return out.getvalue()
