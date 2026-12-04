"""Низкоуровневые вызовы Windows: окна и клавиатура. Правил и проверок доступа здесь нет."""

import ctypes
import os
import threading
import time
from pathlib import Path

from assistant.errors import ToolError

SHOW = {"minimize": 6, "maximize": 3, "restore": 9}
WM_CLOSE = 0x0010
VK_ALT = 0x12
KEYEVENTF_KEYUP = 0x2
KEYEVENTF_UNICODE = 0x4
KEY_CODES = {
    "ctrl": 0x11, "shift": 0x10, "alt": VK_ALT, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "f5": 0x74, "f11": 0x7A,
    # Computer Use и ручное управление с телефона (core/computer.py): какие из них можно — решают их списки.
    **{f"f{n}": 0x6F + n for n in range(1, 13)}, "win": 0x5B, "apps": 0x5D, "insert": 0x2D, "=": 0xBB, "-": 0xBD,
}
# Мультимедийные клавиши: Windows передаёт их текущему источнику звука (плееру, вкладке браузера).
MEDIA_KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2, "mute": 0xAD, "volume_down": 0xAE,
              "volume_up": 0xAF}
EXTENDED_KEYS = {"delete", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "insert", "win", "apps"}


def _user32():
    if os.name != "nt":
        raise ToolError("Эта функция работает только в Windows.")
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
    return user32


# ---------- Проводник ----------

REVEAL_SECONDS = 10


def reveal(path: str) -> None:
    """Открывает папку и выделяет в ней файл. Через оболочку: ни программы, ни командной строки тут нет."""
    if os.name != "nt":
        raise ToolError("Эта функция работает только в Windows.")
    result: list[int] = []
    worker = threading.Thread(target=lambda: result.append(_select(path)), name="reveal", daemon=True)
    worker.start()
    worker.join(REVEAL_SECONDS)  # Проводник может зависнуть
    if not result or result[0] < 0:
        raise ToolError("Проводник не смог показать этот файл.")


def _select(path: str) -> int:
    shell, ole = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
    shell.SHParseDisplayName.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                         ctypes.c_ulong, ctypes.c_void_p]
    shell.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_ulong]
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree.restype = None
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    if (code := ole.CoInitializeEx(None, 0x2)) < 0:  # поток свой и новый
        return code
    item = ctypes.c_void_p()
    try:
        code = shell.SHParseDisplayName(path, None, ctypes.byref(item), 0, None)
        return code if code < 0 else shell.SHOpenFolderAndSelectItems(item, 0, None, 0)
    finally:
        ole.CoTaskMemFree(item)
        ole.CoUninitialize()


# ---------- окна ----------

def windows() -> list[tuple[int, str]]:
    """Видимые окна: (handle, заголовок)."""
    user32 = _user32()
    from ctypes import wintypes

    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    result: list[tuple[int, str]] = []

    def visit(handle, _):
        title = ctypes.create_unicode_buffer(256)
        if user32.IsWindowVisible(handle) and user32.GetWindowTextW(handle, title, 256):
            result.append((handle, title.value))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return result


def app_windows() -> list[tuple[int, str, int, bool]]:
    """Окна приложений, как на панели задач: (handle, заголовок, pid, свёрнуто), сверху вниз по порядку окон.
    Без невидимых, принадлежащих другому окну, служебных (WS_EX_TOOLWINDOW) и скрытых DWM (выгруженные UWP)."""
    user32 = _user32()
    from ctypes import wintypes

    user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    dwm = ctypes.WinDLL("dwmapi")
    dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    result: list[tuple[int, str, int, bool]] = []

    def visit(handle, _):
        title = ctypes.create_unicode_buffer(256)
        if not user32.IsWindowVisible(handle) or user32.GetWindow(handle, 4):  # GW_OWNER
            return True
        if user32.GetWindowLongW(handle, -20) & 0x80:  # GWL_EXSTYLE, WS_EX_TOOLWINDOW
            return True
        cloaked = wintypes.DWORD()
        if dwm.DwmGetWindowAttribute(handle, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
            return True
        if user32.GetWindowTextW(handle, title, 256):
            result.append((handle, title.value, pid_of(handle), bool(user32.IsIconic(handle))))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return result


def foreground() -> int:
    return _user32().GetForegroundWindow() or 0


def bring_to_front(handle: int) -> bool:
    """Восстановить свёрнутое и сделать окно активным. True — Windows действительно сделала его активным.
    Без «поверх всех окон» и без изменения настроек системы: только штатные вызовы и одно нажатие Alt."""
    user32 = _user32()
    from ctypes import wintypes

    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, SHOW["restore"])
    elif not user32.IsWindowVisible(handle):
        user32.ShowWindow(handle, 5)  # SW_SHOW
    for _ in range(2):  # вторая попытка — если первую Windows отклонила
        # Короткое нажатие Alt снимает запрет Windows на смену активного окна из фона.
        user32.keybd_event(VK_ALT, 0, 0, 0)
        user32.keybd_event(VK_ALT, 0, KEYEVENTF_KEYUP, 0)
        user32.SetForegroundWindow(handle)
        user32.BringWindowToTop(handle)
        time.sleep(0.25)
        if foreground() == handle:
            return True
    return False


def media_key(name: str) -> None:
    user32 = _user32()
    code = MEDIA_KEYS[name]
    user32.keybd_event(code, 0, 1, 0)  # KEYEVENTF_EXTENDEDKEY
    user32.keybd_event(code, 0, 1 | KEYEVENTF_KEYUP, 0)
    time.sleep(0.1)


def pid_of(handle: int | None) -> int:
    """Номер процесса окна; 0, если узнать не вышло."""
    from ctypes import wintypes

    pid = wintypes.DWORD()
    _user32().GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return pid.value


def process_of(handle: int | None) -> str:
    """Имя процесса окна в нижнем регистре; пустая строка, если узнать не вышло."""
    import psutil

    try:
        return psutil.Process(pid_of(handle)).name().lower()
    except (psutil.Error, ValueError):
        return ""


def foreground_process() -> str:
    return process_of(_user32().GetForegroundWindow())


def activate(handle: int) -> None:
    user32 = _user32()
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, SHOW["restore"])
    # Короткое нажатие Alt снимает запрет Windows на смену активного окна из фона.
    user32.keybd_event(VK_ALT, 0, 0, 0)
    user32.keybd_event(VK_ALT, 0, KEYEVENTF_KEYUP, 0)
    user32.SetForegroundWindow(handle)
    time.sleep(0.4)


def show(handle: int, action: str) -> None:
    _user32().ShowWindow(handle, SHOW[action])


def close(handle: int) -> None:
    _user32().PostMessageW(handle, WM_CLOSE, 0, 0)


# ---------- клавиатура ----------

class KeyInput(ctypes.Structure):
    _fields_ = [("vk", ctypes.c_uint16), ("scan", ctypes.c_uint16), ("flags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t)]


class MouseInput(ctypes.Structure):  # нужен только для правильного размера объединения
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32), ("data", ctypes.c_uint32),
                ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t)]


class InputUnion(ctypes.Union):
    _fields_ = [("ki", KeyInput), ("mi", MouseInput)]


class Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("u", InputUnion)]


def tap(combo: str) -> None:
    user32 = _user32()
    # Коды клавиш не зависят от раскладки (русская/английская).
    codes = [(KEY_CODES.get(p) or ord(p.upper()), 1 if p in EXTENDED_KEYS else 0) for p in combo.split("+")]
    for code, flags in codes:
        user32.keybd_event(code, 0, flags, 0)
    for code, flags in reversed(codes):
        user32.keybd_event(code, 0, flags | KEYEVENTF_KEYUP, 0)
    time.sleep(0.15)


def send_char(char: str) -> None:
    """Символ Unicode напрямую: кириллица не зависит от раскладки, буфер обмена не трогается."""
    user32 = _user32()
    raw = char.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        unit = int.from_bytes(raw[i:i + 2], "little")
        events = (Input * 2)()
        for event, flags in zip(events, (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)):
            event.type = 1
            event.u.ki = KeyInput(0, unit, flags, 0, 0)
        if user32.SendInput(2, events, ctypes.sizeof(Input)) != 2:
            raise ToolError("Windows не приняла ввод (возможно, программа запущена от администратора).")


def desktop_folder() -> Path | None:
    """Настоящий рабочий стол текущего пользователя (FOLDERID_Desktop): с перенаправлением, OneDrive, другим диском и
    кириллицей. None — не Windows или папки нет."""
    if os.name != "nt":
        return None
    from ctypes import wintypes

    class Guid(ctypes.Structure):
        _fields_ = [("data1", wintypes.DWORD), ("data2", wintypes.WORD), ("data3", wintypes.WORD),
                    ("data4", ctypes.c_ubyte * 8)]

    # {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}
    folder_id = Guid(0xB4BFCC3A, 0xDB2C, 0x424C, (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41))
    shell, ole = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
    shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(Guid), wintypes.DWORD, wintypes.HANDLE,
                                           ctypes.POINTER(ctypes.c_wchar_p)]
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    found = ctypes.c_wchar_p()
    try:
        if shell.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(found)) != 0 or not found.value:
            return None
        place = Path(found.value)
    finally:
        ole.CoTaskMemFree(found)
    try:
        place = place.resolve()
    except OSError:
        return None
    return place if place.is_dir() else None
