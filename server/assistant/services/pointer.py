"""Мышь в настоящих пикселях общего рабочего стола (несколько мониторов, масштаб Windows, отрицательные координаты).

Курсор ставится SetCursorPos в потоке с DPI per-monitor (координаты не пересчитываются Windows) и проверяется
GetCursorPos; нажатия и колесо — SendInput без перемещения. Правил здесь нет: что и где можно — core/computer.py."""

import ctypes
import logging
import os
import time
from dataclasses import dataclass

from assistant.errors import ToolError
from assistant.tools import win32

log = logging.getLogger(__name__)

PER_MONITOR_AWARE = -4
LEFT_DOWN, LEFT_UP, RIGHT_DOWN, RIGHT_UP, MIDDLE_DOWN, MIDDLE_UP = 0x2, 0x4, 0x8, 0x10, 0x20, 0x40
WHEEL, HWHEEL, WHEEL_DELTA = 0x800, 0x1000, 120
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
BUTTONS = {"left": (LEFT_DOWN, LEFT_UP), "right": (RIGHT_DOWN, RIGHT_UP), "middle": (MIDDLE_DOWN, MIDDLE_UP)}
DOUBLE_GAP = 0.06
DRAG_STEPS = 12


@dataclass(frozen=True)
class Box:
    left: int
    top: int
    right: int
    bottom: int

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


class _Aware:
    """Поток на время вызова — per-monitor DPI aware: GetSystemMetrics и SetCursorPos в физических пикселях."""

    def __enter__(self):
        self.user32 = _user32()
        self.previous = self.user32.SetThreadDpiAwarenessContext(PER_MONITOR_AWARE)
        return self.user32

    def __exit__(self, *_):
        if self.previous:
            self.user32.SetThreadDpiAwarenessContext(self.previous)


def _user32():
    if os.name != "nt":
        raise ToolError("Управление мышью работает только в Windows.")
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # свой экземпляр: типы аргументов не задевают другие модули
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
    user32.GetAncestor.restype = wintypes.HWND
    user32.IsWindow.argtypes = [wintypes.HWND]
    return user32


def virtual_screen() -> Box:
    with _Aware() as user32:
        left, top = user32.GetSystemMetrics(SM_XVIRTUALSCREEN), user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        return Box(left, top, left + user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
                   top + user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))


def window_rect(hwnd: int) -> Box | None:
    """Прямоугольник окна в физических пикселях; None — окна больше нет."""
    from ctypes import wintypes

    with _Aware() as user32:
        if not user32.IsWindow(hwnd):
            return None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        return Box(rect.left, rect.top, rect.right, rect.bottom)


def window_at(x: int, y: int) -> int:
    """Окно верхнего уровня под точкой."""
    from ctypes import wintypes

    with _Aware() as user32:
        child = user32.WindowFromPoint(wintypes.POINT(x, y))
        return user32.GetAncestor(child, 2) or 0 if child else 0  # GA_ROOT


def cursor() -> tuple[int, int]:
    from ctypes import wintypes

    with _Aware() as user32:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y


def move(x: int, y: int) -> None:
    """Курсор точно в (x, y), иначе отказ: клик в другое место хуже, чем никакого."""
    if not virtual_screen().contains(x, y):
        raise ToolError("Точка вне экранов.")
    with _Aware() as user32:
        user32.SetCursorPos(int(x), int(y))
    time.sleep(0.03)
    where = cursor()
    if where != (int(x), int(y)):
        log.info("Курсор: нужно %s, получилось %s", (x, y), where)
        raise ToolError("Windows не дала поставить курсор (открыто окно администратора или экран блокировки).")


def _mouse(flags: int, data: int = 0) -> None:
    event = win32.Input()
    event.type = 0  # INPUT_MOUSE
    event.u.mi = win32.MouseInput(0, 0, ctypes.c_uint32(data & 0xFFFFFFFF).value, flags, 0, 0)
    with _Aware() as user32:
        if user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(win32.Input)) != 1:
            raise ToolError("Windows не приняла действие мыши (возможно, окно запущено от администратора).")


def click(x: int, y: int, button: str = "left", count: int = 1) -> None:
    down, up = BUTTONS[button]
    move(x, y)
    for number in range(count):
        if number:
            time.sleep(DOUBLE_GAP)
        _mouse(down)
        _mouse(up)
    time.sleep(0.05)


def scroll(x: int, y: int, clicks: int, horizontal: bool = False) -> None:
    """clicks > 0 — вниз (или вправо)."""
    move(x, y)
    for _ in range(abs(clicks)):
        delta = -WHEEL_DELTA if clicks > 0 else WHEEL_DELTA
        _mouse(HWHEEL if horizontal else WHEEL, -delta if horizontal else delta)
        time.sleep(0.03)


def drag(x1: int, y1: int, x2: int, y2: int) -> None:
    move(x1, y1)
    _mouse(LEFT_DOWN)
    try:
        for step in range(1, DRAG_STEPS + 1):
            x = x1 + (x2 - x1) * step // DRAG_STEPS
            y = y1 + (y2 - y1) * step // DRAG_STEPS
            with _Aware() as user32:
                user32.SetCursorPos(x, y)
            time.sleep(0.02)
    finally:
        _mouse(LEFT_UP)  # кнопка не остаётся зажатой, даже если что-то пошло не так


def to_screen(left: int, top: int, width: int, height: int, x: float, y: float) -> tuple[int, int]:
    """Точка снимка в долях 0–1000 (так их называет модель) -> настоящие пиксели рабочего стола. left/top — начало
    снятой области (бывает отрицательным: монитор слева или выше основного), width/height — её размер в пикселях."""
    x, y = float(x), float(y)
    if not (0 <= x <= 1000 and 0 <= y <= 1000):
        raise ToolError("Координаты снимка — доли от 0 до 1000 по ширине (x) и высоте (y).")
    return left + min(width - 1, round(x * width / 1000)), top + min(height - 1, round(y * height / 1000))
