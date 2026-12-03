"""Окна программ: найти, восстановить, вывести на передний план и проверить итог (Window Activation Manager).

Используется везде, где пользователь должен увидеть программу: open_app, focus_app, открытие страниц и результатов
поиска, управление браузером. Всё по запросу: без постоянного слежения за окнами и без «поверх всех окон»."""

import logging
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from assistant.config import BROWSER_PROFILE_DIR
from assistant.tools import win32

log = logging.getLogger(__name__)

WAIT_SECONDS = 15.0   # долгий запуск (Steam, Word) — дольше не ждём: сообщаем как есть (шаг сценария — 20 с)
POLL_SECONDS = 0.3
UWP_HOST = "applicationframehost.exe"  # окна «Калькулятора», «Параметров» и других UWP принадлежат ему
OWN_TITLE = "J.a.r.v.i.s"             # окно самого Джарвиса никогда не считается окном программы пользователя

Window = tuple[int, str, int, bool]   # handle, заголовок, pid, свёрнуто


@dataclass(frozen=True)
class Shown:
    """Что получилось на самом деле. state: activated — окно активно; not_activated — окно есть, но Windows не
    дала его активировать; no_window — окна нет (ещё запускается, свёрнуто в трей или работает без окна)."""

    state: str
    title: str = ""

    @property
    def ok(self) -> bool:
        return self.state == "activated"


class Names:
    """Имя процесса по pid: один раз за проход (psutil не бесплатен)."""

    def __init__(self) -> None:
        self._cache: dict[int, str] = {}

    def __call__(self, pid: int) -> str:
        if pid not in self._cache:
            import psutil

            try:
                process = psutil.Process(pid)
                name = process.name().lower()
                if name == "msedge.exe" and _own_profile(process):
                    name = ""  # Edge с профилем Джарвиса — его окно, а не браузер пользователя
            except (psutil.Error, ValueError):
                name = ""
            self._cache[pid] = name
        return self._cache[pid]


def _own_profile(process) -> bool:
    import psutil

    try:
        return any(str(BROWSER_PROFILE_DIR).lower() in part.lower() for part in process.cmdline())
    except psutil.Error:
        return False


def processes_of(processes: Iterable[str], command: str = "", args: Iterable[str] = ()) -> set[str]:
    """Имена процессов программы: из config.json, а если их нет — запускаемый .exe и .exe из аргументов (лаунчер
    Discord: Update.exe --processStart Discord.exe)."""
    names = {p.lower() for p in processes if p}
    if not names:
        for part in (command, *args):
            exe = os.path.basename(os.path.expandvars(str(part)).replace("\\", "/")).lower()
            if exe.endswith(".exe"):
                names.add(exe)
    return names


def windows_of(processes: set[str], names: Names | None = None) -> list[Window]:
    """Окна этих процессов, сверху вниз: первое — то, с которым пользователь работал последним."""
    names = names or Names()
    return [w for w in win32.app_windows() if not w[1].startswith(OWN_TITLE) and names(w[2]) in processes]


def snapshot() -> set[int]:
    return {w[0] for w in win32.app_windows()}


def show(window: Window) -> Shown:
    """Восстановить свёрнутое и активировать. Итог проверяется, а не предполагается."""
    if win32.bring_to_front(window[0]):
        return Shown("activated", window[1])
    log.info("Windows не дала активировать окно процесса %s", window[2])
    return Shown("not_activated", window[1])


def wait_for(processes: set[str], before: set[int], seconds: float | None = None,
             stop: Callable[[], bool] = lambda: False) -> Window | None:
    """Ждать окно программы после запуска: её процесса или новое окно UWP. Не дольше seconds, без повторных запусков.
    Уже бывшие окна тоже подходят: одноэкземплярные программы (Telegram, Discord) показывают прежнее окно."""
    deadline = time.monotonic() + (WAIT_SECONDS if seconds is None else seconds)
    while time.monotonic() < deadline and not stop():
        names = Names()
        found = windows_of(processes, names)
        if found:
            fresh = [w for w in found if w[0] not in before]
            return (fresh or found)[0]
        uwp = [w for w in win32.app_windows() if w[0] not in before and names(w[2]) == UWP_HOST]
        if uwp:
            return uwp[0]
        time.sleep(POLL_SECONDS)
    return None


def previous_window() -> Window | None:
    """Окно, бывшее активным до текущего: следующее по порядку окон, другой программы и не окно Джарвиса."""
    names = Names()
    current = win32.foreground()
    windows = [w for w in win32.app_windows() if not w[1].startswith(OWN_TITLE) and names(w[2])]
    own = names(win32.pid_of(current)) if current else ""
    # Активно окно Джарвиса (просьба набрана в нём): «текущая» программа — та, что под ним, нужна следующая.
    skip = 1 if not own else 0
    for window in windows:
        if window[0] != current and not window[3] and names(window[2]) != own:
            if skip:
                skip, own = 0, names(window[2])
                continue
            return window
    return None
