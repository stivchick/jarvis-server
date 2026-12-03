"""Окна и ввод с клавиатуры в разрешённые программы."""

import threading
import time

from assistant.config import AppSpec
from assistant.errors import ToolError
from assistant.storage.permissions import Permissions
from assistant.tools import activation, win32
from assistant.tools.apps import AppCatalog
from assistant.tools.guard import program_name

# Только эти сочетания. Нет клавиши Win, Alt+Tab, Alt+F4, Ctrl+Esc, Ctrl+O и вставки чужого буфера.
ALLOWED_KEYS = (
    "enter", "shift+enter", "ctrl+enter", "tab", "shift+tab", "ctrl+tab", "esc", "space", "backspace",
    "delete", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "f5", "ctrl+a",
    "ctrl+c", "ctrl+x", "ctrl+z", "ctrl+f", "ctrl+k", "ctrl+l", "ctrl+t", "ctrl+w", "alt+left", "alt+right",
)
# Браузер: штатные сочетания клавиш, только после проверки, что активно именно окно браузера.
BROWSER_KEYS = {"new_tab": "ctrl+t", "next_tab": "ctrl+tab", "previous_tab": "ctrl+shift+tab", "close_tab": "ctrl+w",
                "back": "alt+left", "forward": "alt+right", "reload": "f5", "fullscreen": "f11",
                "video_fullscreen": "f", "video_play_pause": "k", "focus": ""}
APP_ACTIONS = ("focus", "minimize", "maximize", "restore", "close")
MEDIA_ACTIONS = ("play_pause", "next", "previous", "stop")
MAX_TYPED_CHARS = 2000
MAX_KEYS = 10


def _is_active(app: AppSpec) -> bool:
    return win32.foreground_process() in [p.lower() for p in app.processes]


class WindowTools:
    def __init__(self, catalog: AppCatalog, permissions: Permissions) -> None:
        self._catalog = catalog
        self._permissions = permissions

    def _visible(self) -> list[tuple[int, str]]:
        """Окна, с которыми можно работать: без разрешения «Браузер» окна браузеров скрыты."""
        windows = win32.windows()
        if self._permissions.allowed("browser"):
            return windows
        hidden = self._catalog.browser_processes()
        return [(h, t) for h, t in windows if program_name(win32.process_of(h)) not in hidden]

    def list_windows(self) -> list[str]:
        return [title for _, title in self._visible()][:40]

    def focus_app(self, name: str) -> str:
        """Активировать уже открытое окно программы (свёрнутое — восстановить). Не запускает: для ввода с клавиатуры."""
        app = self._catalog.get(name)
        if _is_active(app):  # лишнее нажатие Alt открыло бы меню программы
            return f"Активно окно: {name}"
        found = activation.windows_of(activation.processes_of(app.processes, app.command, app.args))
        if not found:
            raise ToolError("Окно программы не найдено. Возможно, она не запущена или свёрнута в трей.")
        if not activation.show(found[0]).ok or not _is_active(app):
            raise ToolError("Windows не дала вывести окно на передний план.")
        return f"Активно окно: {name}"

    def _app_window(self, name: str) -> tuple[activation.Window, str]:
        """Окно программы по названию, «current» — активное, «previous» — бывшее активным до него."""
        if name == "previous":
            window = activation.previous_window()
            if window is None:
                raise ToolError("Предыдущего окна нет.")
            return window, activation.Names()(window[2]).removesuffix(".exe") or "окно"
        if name == "current":
            handle = win32.foreground()
            if not handle:
                raise ToolError("Активного окна нет.")
            return (handle, "", win32.pid_of(handle), False), win32.process_of(handle).removesuffix(".exe") or "окно"
        app = self._catalog.get(name)
        found = activation.windows_of(activation.processes_of(app.processes, app.command, app.args))
        if not found:
            raise ToolError(f"Окно программы {name} не найдено: она не открыта или свёрнута в трей.")
        return found[0], name

    def is_allowed_window(self, name: str) -> bool:
        """Окно разрешённой программы (для «закрой текущее окно»: чужое закрывается только кнопкой)."""
        if name not in ("current", "previous"):
            return self._catalog.lookup(name) is not None
        try:
            window, _ = self._app_window(name)
        except ToolError:
            return False
        return self._catalog.owns_process(activation.Names()(window[2]))

    def app_window(self, name: str, action: str) -> str:
        """Окно программы: переключиться, свернуть, развернуть, восстановить, закрыть (как крестиком: программа сама
        спросит о несохранённом). Заголовок окна в ответ не попадает — это чужой текст."""
        if action not in APP_ACTIONS:
            raise ToolError("Действия: " + ", ".join(APP_ACTIONS))
        window, label = self._app_window(name)
        if action == "focus":
            if not activation.show(window).ok:
                raise ToolError(f"Windows не дала вывести {label} на передний план.")
            return f"{label}: окно на переднем плане."
        if action == "close":
            win32.close(window[0])
            return f"{label}: окну отправлена команда закрытия (несохранённое программа спросит сама)."
        win32.show(window[0], action)
        if action in ("maximize", "restore"):
            activation.show(window)
        return f"{label}: {dict(minimize='свёрнуто', maximize='развёрнуто', restore='восстановлено')[action]}."

    def browser_control(self, action: str, tab: int = 0) -> str:
        """Вкладки и страница браузера сочетаниями клавиш — только когда активно окно браузера."""
        if action not in BROWSER_KEYS and action != "tab":
            raise ToolError("Действия: " + ", ".join([*BROWSER_KEYS, "tab"]))
        processes = {name + ".exe" for name in self._catalog.browser_processes()}
        found = activation.windows_of(processes)
        if not found:
            raise ToolError("Браузер не открыт.")
        if not activation.show(found[0]).ok or win32.foreground_process() not in processes:
            raise ToolError("Windows не дала активировать браузер, клавиши не нажаты.")
        if action == "focus":
            return "Браузер на переднем плане."
        if action == "tab":
            if not 1 <= int(tab) <= 9:
                raise ToolError("Номер вкладки — от 1 до 9 (9 — последняя).")
            win32.tap(f"ctrl+{int(tab)}")
            return f"Открыта вкладка {int(tab)}."
        win32.tap(BROWSER_KEYS[action])
        return f"Браузер: {action} — выполнено."

    def media_control(self, action: str, target: str = "system") -> str:
        """Воспроизведение. system — мультимедийные клавиши Windows (их получает текущий источник звука); browser —
        видео YouTube в активной вкладке браузера (клавиша k), не трогая другие плееры."""
        if action not in MEDIA_ACTIONS:
            raise ToolError("Действия: " + ", ".join(MEDIA_ACTIONS))
        if target == "browser":
            if action != "play_pause":
                raise ToolError("В браузере — только пауза и продолжение; для остального target=system.")
            self.browser_control("video_play_pause")
            return "Видео в браузере: нажата пауза/продолжение (проверить, играет ли видео, нельзя)."
        win32.media_key(action)
        return f"Мультимедиа: {action} — команда отправлена текущему плееру."

    def _match(self, title: str, exact: bool = False) -> tuple[int, str]:
        wanted = title.strip().lower()
        matches = [(h, t) for h, t in self._visible()
                   if wanted and (t.lower() == title.lower() if exact else wanted in t.lower())]
        if len(matches) != 1:
            raise ToolError(f"Нужно ровно одно окно, найдено: {[t for _, t in matches][:10]}")
        return matches[0]

    def resolve(self, title: str) -> str:
        """Полный заголовок единственного подходящего окна."""
        return self._match(title)[1]

    def belongs_to_allowed(self, title: str) -> bool:
        """Окно разрешённой программы: закрыть его — обычное действие, как close_app."""
        try:
            handle, _ = self._match(title)
        except ToolError:
            return False  # отказ с чужими заголовками прозвучит при уточнении, уже с отметкой о чужом тексте
        return self._catalog.owns_process(win32.process_of(handle))

    def window_action(self, title: str, action: str, exact: bool = False) -> str:
        handle, full_title = self._match(title, exact)
        if action in win32.SHOW:
            win32.show(handle, action)
        elif action == "focus":
            win32.activate(handle)
        elif action == "close":
            win32.close(handle)
        else:
            raise ToolError("Неизвестное действие с окном.")
        return f"{action}: {full_title}"


class KeyboardTools:
    def __init__(self, catalog: AppCatalog, windows: WindowTools) -> None:
        self._catalog = catalog
        self._windows = windows
        self._lock = threading.Lock()

    def _app(self, name: str) -> AppSpec:
        app = self._catalog.get(name)
        if not app.allow_input:
            raise ToolError("Для этой программы ввод не разрешён (allow_input в config.json).")
        return app

    def check(self, name: str, text: str | None = None, keys: list[str] | None = None) -> None:
        """Проверка до показа кнопки подтверждения."""
        self._app(name)
        if text is not None and (not text or len(text) > MAX_TYPED_CHARS
                                 or any(ord(c) < 32 and c not in "\n\t" for c in text)):
            raise ToolError("Текст пустой, длиннее 2000 символов или содержит служебные знаки.")
        if keys is not None and (not keys or len(keys) > MAX_KEYS or any(k not in ALLOWED_KEYS for k in keys)):
            raise ToolError(f"Разрешённые клавиши: {', '.join(ALLOWED_KEYS)}.")

    @staticmethod
    def _ensure_active(app: AppSpec) -> None:
        if not _is_active(app):
            raise ToolError("Активное окно сменилось, ввод остановлен.")

    def type_text(self, name: str, text: str, press_enter: bool = False) -> str:
        self.check(name, text=text)
        app = self._app(name)
        with self._lock:
            self._windows.focus_app(name)
            for char in text:
                self._ensure_active(app)
                if char == "\n":
                    win32.tap("shift+enter")  # обычный Enter отправил бы сообщение раньше времени
                elif char == "\t":
                    win32.tap("tab")
                else:
                    win32.send_char(char)
                    time.sleep(0.005)
            if press_enter:
                time.sleep(0.3)
                self._ensure_active(app)
                win32.tap("enter")
        return "Текст введён" + (" и нажат Enter." if press_enter else ".")

    def press_keys(self, name: str, keys: list[str]) -> str:
        self.check(name, keys=keys)
        app = self._app(name)
        with self._lock:
            self._windows.focus_app(name)
            for combo in keys:
                self._ensure_active(app)
                win32.tap(combo)
        return f"Нажато: {', '.join(keys)}"
