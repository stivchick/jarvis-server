"""Windows UI Automation (comtypes): элементы окна в сжатом виде и действия над ними.

Всё выполняется в одном своём потоке с COM (MTA и DPI per-monitor): объекты UIA живут только в нём и отпускаются до
CoUninitialize. Правил доступа здесь нет — их проверяет core/computer.py. Значения полей пароля не читаются никогда."""

import logging
import os
import queue
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

from assistant.errors import ToolError

log = logging.getLogger(__name__)

CALL_TIMEOUT = 12      # одна операция; зависшая программа не держит ответ
MAX_SCAN = 4000        # элементов просматривается за один снимок
VALUE_CHARS = 120
TEXT_CHARS = 2500      # текст страницы или документа для чтения

# Типы элементов UIA -> короткая роль для модели. Остальные (Pane, Group, Custom) идут, только если у них есть действие.
ROLES = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50006: "image",
         50007: "listitem", 50008: "list", 50009: "menu", 50010: "menubar", 50011: "menuitem", 50013: "radio",
         50014: "scrollbar", 50015: "slider", 50016: "spinner", 50018: "tab", 50019: "tabitem", 50020: "text",
         50021: "toolbar", 50023: "tree", 50024: "treeitem", 50025: "custom", 50026: "group", 50028: "grid",
         50029: "dataitem", 50030: "document", 50031: "splitbutton", 50032: "window", 50033: "pane",
         50034: "header", 50035: "headeritem", 50036: "table", 50037: "titlebar"}
INTERACTIVE = {"button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radio", "slider",
               "spinner", "tabitem", "treeitem", "splitbutton", "dataitem", "headeritem"}
READABLE = {"text", "document", "header"}
SKIP = {"scrollbar", "titlebar", "toolbar", "menubar", "window"}

# Идентификаторы свойств и шаблонов UIA (UIAutomationClient.h)
P_RUNTIME, P_RECT, P_PID, P_TYPE, P_NAME, P_FOCUS, P_FOCUSABLE, P_ENABLED = (30000, 30001, 30002, 30003, 30005,
                                                                           30008, 30009, 30010)
P_AUTOMATION_ID, P_PASSWORD, P_OFFSCREEN = 30011, 30019, 30022
P_HAS_INVOKE, P_HAS_EXPAND, P_HAS_SCROLL, P_HAS_SCROLL_ITEM, P_HAS_SELECT, P_HAS_TOGGLE, P_HAS_VALUE = (
    30031, 30028, 30034, 30035, 30036, 30041, 30043)
P_VALUE, P_READONLY, P_EXPANDED, P_SELECTED, P_TOGGLED = 30045, 30046, 30070, 30079, 30086
P_VSCROLL = 30055  # ScrollVerticalScrollPercent
PAT_INVOKE, PAT_VALUE, PAT_SCROLL, PAT_EXPAND, PAT_SELECT, PAT_TOGGLE, PAT_SCROLL_ITEM, PAT_LEGACY = (
    10000, 10002, 10004, 10005, 10010, 10015, 10017, 10018)
SCOPE_DESCENDANTS = 4
PER_MONITOR_AWARE = -4

CACHED = (P_RUNTIME, P_TYPE, P_NAME, P_FOCUS, P_ENABLED, P_PASSWORD, P_AUTOMATION_ID, P_HAS_INVOKE, P_HAS_EXPAND,
          P_HAS_SCROLL, P_HAS_SELECT, P_HAS_TOGGLE, P_HAS_VALUE, P_VALUE, P_READONLY, P_EXPANDED, P_SELECTED,
          P_TOGGLED, P_RECT)


@dataclass
class Element:
    """Элемент снимка: всё, что нужно, чтобы показать его модели и потом проверить, что это он же."""

    n: int
    role: str
    name: str
    rect: tuple[int, int, int, int]          # left, top, right, bottom — физические пиксели рабочего стола
    actions: tuple[str, ...] = ()
    state: tuple[str, ...] = ()
    value: str = ""
    password: bool = False
    runtime: tuple[int, ...] = ()
    document: bool = False                    # внутри документа (страница браузера)

    @property
    def center(self) -> tuple[int, int]:
        return (self.rect[0] + self.rect[2]) // 2, (self.rect[1] + self.rect[3]) // 2

    def line(self) -> str:
        """Одна строка для модели: «12 button «Дисплей» [invoke] (focused)». Имя — чужой текст, обрезано."""
        text = f"{self.n} {self.role}"
        if self.name:
            text += f" «{self.name[:80]}»"
        if self.password:
            text += " (поле пароля: заполняет пользователь)"
        elif self.value:
            text += f" = «{self.value[:VALUE_CHARS]}»"
        if self.actions:
            text += f" [{','.join(self.actions)}]"
        if self.state:
            text += f" ({','.join(self.state)})"
        return text


@dataclass
class Snapshot:
    id: int
    hwnd: int
    elements: list[Element] = field(default_factory=list)
    text: str = ""
    url: str = ""
    focused: Element | None = None
    taken: float = field(default_factory=time.monotonic)


def _words(text: str) -> list[str]:
    return [w for w in "".join(c.lower() if c.isalnum() else " " for c in text.replace("ё", "е")).split() if w]


def _matches(query: str, name: str) -> int:
    """Сколько слов запроса (по началу, 4 буквы) есть в имени."""
    found = _words(name)
    return sum(any(f.startswith(q[:4]) or q.startswith(f[:4]) for f in found if len(f) > 1) for q in _words(query))


class UiaWorker:
    """Поток UIA. Объекты элементов последнего снимка хранятся здесь же (только в этом потоке)."""

    def __init__(self) -> None:
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._ua: Any = None
        self._live: dict[int, Any] = {}   # n -> объект элемента последнего снимка
        self._snapshot_id = 0
        self._broken = False

    # ---------- поток ----------

    def call(self, function: Callable[..., Any], *args: Any, timeout: float = CALL_TIMEOUT) -> Any:
        if os.name != "nt":
            raise ToolError("UI Automation работает только в Windows.")
        if self._broken:
            raise ToolError("UI Automation недоступен в этой Windows: подробности в журнале.")
        with self._start_lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="uia", daemon=True)
                self._thread.start()
        future: Future = Future()
        self._jobs.put((function, args, future))
        try:
            return future.result(timeout)
        except TimeoutError as exc:
            raise ToolError("Программа не ответила UI Automation вовремя (возможно, зависла).") from exc

    def stop(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._jobs.put(None)
            self._thread.join(3)

    def _loop(self) -> None:
        import ctypes

        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            owned = True
        except OSError:  # поток уже инициализирован самим импортом comtypes (STA): работаем в нём, не закрываем
            owned = False
        try:
            user32 = ctypes.WinDLL("user32")
            user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            user32.SetThreadDpiAwarenessContext(PER_MONITOR_AWARE)  # координаты — в настоящих пикселях
            module = comtypes.client.GetModule("UIAutomationCore.dll")
            self._ua = comtypes.client.CreateObject(module.CUIAutomation, interface=module.IUIAutomation)
            self._module = module
            try:
                second = self._ua.QueryInterface(module.IUIAutomation2)
                second.ConnectionTimeout, second.TransactionTimeout = 2000, 4000
                second = None
            except Exception:  # Windows 7: нет IUIAutomation2 — остаются системные сроки
                pass
            while True:
                job = self._jobs.get()
                if job is None:
                    break
                function, args, future = job
                if future.set_running_or_notify_cancel():
                    try:
                        future.set_result(function(*args))
                    except BaseException as exc:  # noqa: BLE001 — ошибка уходит вызвавшему
                        future.set_exception(exc)
        except Exception:
            log.exception("UI Automation не запущен")
            self._broken = True
            while True:  # ждущие не должны висеть до таймаута
                try:
                    job = self._jobs.get_nowait()
                except queue.Empty:
                    break
                if job is not None:
                    job[2].set_exception(ToolError("UI Automation недоступен в этой Windows."))
        finally:
            self._live.clear()   # объекты COM — до CoUninitialize
            self._ua = None
            if owned:
                comtypes.CoUninitialize()

    # ---------- в потоке UIA ----------

    def _cache(self) -> Any:
        request = self._ua.CreateCacheRequest()
        for prop in CACHED:
            request.AddProperty(prop)
        return request

    def _element(self, raw: Any, n: int, document_rect: tuple | None) -> Element | None:
        role = ROLES.get(raw.GetCachedPropertyValue(P_TYPE), "")
        name = " ".join(str(raw.GetCachedPropertyValue(P_NAME) or "").split())
        rect = raw.CachedBoundingRectangle
        box = (rect.left, rect.top, rect.right, rect.bottom)
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            return None
        has = {key: bool(raw.GetCachedPropertyValue(prop)) for key, prop in (
            ("invoke", P_HAS_INVOKE), ("expand", P_HAS_EXPAND), ("scroll", P_HAS_SCROLL), ("select", P_HAS_SELECT),
            ("toggle", P_HAS_TOGGLE), ("value", P_HAS_VALUE))}
        actions = tuple(k for k, v in has.items() if v)
        if not role or role in SKIP or (role in ("pane", "group", "custom", "image") and not actions):
            if not (role in READABLE and name):
                return None
        password = bool(raw.GetCachedPropertyValue(P_PASSWORD))
        state = []
        if not raw.GetCachedPropertyValue(P_ENABLED):
            state.append("disabled")
        if raw.GetCachedPropertyValue(P_FOCUS):
            state.append("focused")
        if has["toggle"]:
            state.append({0: "off", 1: "on", 2: "mixed"}.get(raw.GetCachedPropertyValue(P_TOGGLED), "off"))
        if has["expand"]:
            state.append({0: "collapsed", 1: "expanded", 2: "expanded", 3: "leaf"}.get(
                raw.GetCachedPropertyValue(P_EXPANDED), ""))
        if has["select"] and raw.GetCachedPropertyValue(P_SELECTED):
            state.append("selected")
        value = ""
        if has["value"] and not password:
            value = " ".join(str(raw.GetCachedPropertyValue(P_VALUE) or "").split())[:VALUE_CHARS]
        if has["value"] and raw.GetCachedPropertyValue(P_READONLY):
            actions = tuple(a for a in actions if a != "value")
        runtime = tuple(raw.GetCachedPropertyValue(P_RUNTIME) or ())
        inside = bool(document_rect) and document_rect[0] <= box[0] and document_rect[1] <= box[1] \
            and box[2] <= document_rect[2] and box[3] <= document_rect[3]
        return Element(n, role, name, box, actions, tuple(s for s in state if s), value, password, runtime, inside)

    def _snapshot(self, hwnd: int, read: bool) -> Snapshot:
        self._live.clear()
        self._snapshot_id += 1
        snap = Snapshot(self._snapshot_id, hwnd)
        root = self._ua.ElementFromHandle(hwnd)
        condition = self._ua.CreateAndCondition(self._ua.ControlViewCondition,
                                                self._ua.CreatePropertyCondition(P_OFFSCREEN, False))
        found = root.FindAllBuildCache(SCOPE_DESCENDANTS, condition, self._cache())
        total = min(found.Length if found else 0, MAX_SCAN)
        document = None
        raws = [found.GetElement(i) for i in range(total)]
        for raw in raws:  # первый документ — страница браузера (или документ программы)
            if raw.GetCachedPropertyValue(P_TYPE) == 50030:
                rect = raw.CachedBoundingRectangle
                document = (rect.left, rect.top, rect.right, rect.bottom)
                if raw.GetCachedPropertyValue(P_HAS_VALUE):
                    value = str(raw.GetCachedPropertyValue(P_VALUE) or "")
                    if value.startswith(("http://", "https://")):
                        snap.url = value[:300]
                break
        # Кнопки заголовка окна и полос прокрутки — не то, что ищет пользователь: окном управляет app_window.
        hidden = [self._caption(hwnd)]
        for raw in raws:
            if raw.GetCachedPropertyValue(P_TYPE) in (50037, 50014):
                rect = raw.CachedBoundingRectangle
                hidden.append((rect.left, rect.top, rect.right, rect.bottom))
        texts: list[str] = []
        size = 0
        for raw in raws:
            element = self._element(raw, len(snap.elements) + 1, document)
            if element is None:
                continue
            box = element.rect
            if any(h[0] <= box[0] and h[1] <= box[1] and box[2] <= h[2] and box[3] <= h[3] for h in hidden):
                continue
            if element.role in READABLE and not element.actions:
                if read and element.name and size < TEXT_CHARS:
                    texts.append(element.name)
                    size += len(element.name) + 1
                if element.role != "header":
                    continue
            if not snap.url and element.role == "edit" and element.value.startswith(("http", "www.")) \
                    and not element.document:
                snap.url = element.value[:300]  # адресная строка браузера
            snap.elements.append(element)
            self._live[element.n] = raw
            if "focused" in element.state:
                snap.focused = element
        snap.text = "\n".join(texts)[:TEXT_CHARS]
        return snap

    @staticmethod
    def _caption(hwnd: int) -> tuple[int, int, int, int]:
        """Заголовок обычного окна (выше клиентской области): Свернуть, Развернуть, Закрыть, системное меню."""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        origin, rect = wintypes.POINT(0, 0), wintypes.RECT()
        if not user32.ClientToScreen(hwnd, ctypes.byref(origin)) or not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return (0, 0, 0, 0)
        return (rect.left - 50, rect.top - 50, rect.right + 50, origin.y)

    def snapshot(self, hwnd: int, read: bool = False) -> Snapshot:
        return self.call(self._snapshot, hwnd, read)

    def _alive(self, n: int, expect: Element) -> Any:
        raw = self._live.get(n)
        if raw is None:
            raise ToolError("Номер элемента устарел: возьми computer_state заново.")
        try:
            name = " ".join(str(raw.CurrentName or "").split())
            offscreen = raw.CurrentIsOffscreen
            enabled = raw.CurrentIsEnabled
        except Exception as exc:  # COMError: элемента больше нет
            raise ToolError("Элемент исчез: интерфейс изменился. Возьми computer_state заново.") from exc
        if name != expect.name:
            raise ToolError("На месте элемента теперь другой: интерфейс изменился. Возьми computer_state заново.")
        if offscreen:
            raise ToolError("Элемент сейчас не виден (за пределами окна): прокрути к нему или возьми состояние.")
        if not enabled:
            raise ToolError("Элемент недоступен (серый): сначала выполни то, что его включает.")
        return raw

    def _pattern(self, raw: Any, pattern: int, interface: str) -> Any:
        try:
            found = raw.GetCurrentPattern(pattern)
        except Exception:
            return None
        if not found:
            return None
        return found.QueryInterface(getattr(self._module, interface))

    def _act(self, n: int, expect: Element, action: str, text: str) -> dict[str, Any]:
        """Действие шаблоном UIA. Возвращает {"done": True, "state": …} или {"done": False} — тогда нужен клик."""
        raw = self._alive(n, expect)
        done = False
        if action == "locate":  # где элемент сейчас (для клика мышью по нынешнему месту, а не по старому)
            rect = raw.CurrentBoundingRectangle
            return {"done": True, "rect": (rect.left, rect.top, rect.right, rect.bottom)}
        if action in ("invoke", "click"):
            for pattern, interface, method in ((PAT_INVOKE, "IUIAutomationInvokePattern", "Invoke"),
                                               (PAT_TOGGLE, "IUIAutomationTogglePattern", "Toggle"),
                                               (PAT_SELECT, "IUIAutomationSelectionItemPattern", "Select"),
                                               (PAT_EXPAND, "IUIAutomationExpandCollapsePattern", "Expand"),
                                               (PAT_LEGACY, "IUIAutomationLegacyIAccessiblePattern",
                                                "DoDefaultAction")):
                found = self._pattern(raw, pattern, interface)
                if found is not None:
                    try:
                        getattr(found, method)()
                        done = True
                        break
                    except Exception:
                        continue
        elif action in ("toggle", "expand", "collapse", "select"):
            pattern, interface, method = {
                "toggle": (PAT_TOGGLE, "IUIAutomationTogglePattern", "Toggle"),
                "expand": (PAT_EXPAND, "IUIAutomationExpandCollapsePattern", "Expand"),
                "collapse": (PAT_EXPAND, "IUIAutomationExpandCollapsePattern", "Collapse"),
                "select": (PAT_SELECT, "IUIAutomationSelectionItemPattern", "Select")}[action]
            found = self._pattern(raw, pattern, interface)
            if found is None:
                raise ToolError(f"Этот элемент не поддерживает {action}: попробуй click.")
            getattr(found, method)()
            done = True
        elif action == "focus":
            raw.SetFocus()
            done = True
        elif action == "scroll_into_view":
            found = self._pattern(raw, PAT_SCROLL_ITEM, "IUIAutomationScrollItemPattern")
            if found is not None:
                found.ScrollIntoView()
                done = True
        elif action == "set_value":
            if expect.password:
                raise ToolError("Это поле пароля: его заполняет сам пользователь.")
            found = self._pattern(raw, PAT_VALUE, "IUIAutomationValuePattern")
            if found is not None and not found.CurrentIsReadOnly:
                found.SetValue(text)
                done = True
        elif action == "scroll":
            found = self._pattern(raw, PAT_SCROLL, "IUIAutomationScrollPattern")
            if found is not None:
                amounts = {"down": (2, 4), "up": (2, 1), "right": (4, 2), "left": (1, 2)}  # ScrollAmount
                horizontal, vertical = amounts[text]
                try:
                    found.Scroll(horizontal, vertical)
                    done = True
                except Exception:
                    done = False
        return {"done": done, **self._state_of(raw, expect.password)}

    def act(self, n: int, expect: Element, action: str, text: str = "") -> dict[str, Any]:
        return self.call(self._act, n, expect, action, text)

    @staticmethod
    def _state_of(raw: Any, password: bool) -> dict[str, Any]:
        """Наблюдаемое состояние элемента после действия (для проверки). Пароль не читается."""
        state: dict[str, Any] = {}
        for key, prop, has in (("toggle", P_TOGGLED, P_HAS_TOGGLE), ("expanded", P_EXPANDED, P_HAS_EXPAND),
                               ("selected", P_SELECTED, P_HAS_SELECT), ("focused", P_FOCUS, 0),
                               ("scroll", P_VSCROLL, P_HAS_SCROLL)):
            try:  # только то, что элемент поддерживает: иначе UIA отдаёт значения по умолчанию
                if not has or raw.GetCurrentPropertyValue(has):
                    state[key] = raw.GetCurrentPropertyValue(prop)
            except Exception:
                pass
        if not password:
            try:
                if not raw.GetCurrentPropertyValue(P_HAS_VALUE):
                    raise LookupError
                value = raw.GetCurrentPropertyValue(P_VALUE)
                if isinstance(value, str):
                    state["value"] = " ".join(value.split())[:500]
            except Exception:
                pass
        return {"state": state}

    def _point(self, x: int, y: int) -> dict[str, Any]:
        """Что под точкой экрана: роль, имя, пароль ли. Для проверки координатных действий."""
        from ctypes import wintypes

        raw = self._ua.ElementFromPoint(wintypes.POINT(x, y))
        if not raw:
            return {}
        try:
            return {"role": ROLES.get(raw.CurrentControlType, "other"),
                    "name": " ".join(str(raw.CurrentName or "").split())[:120],
                    "password": bool(raw.CurrentIsPassword), "pid": int(raw.CurrentProcessId)}
        except Exception:
            return {}

    def at_point(self, x: int, y: int) -> dict[str, Any]:
        return self.call(self._point, x, y)

    def _focused(self) -> dict[str, Any]:
        raw = self._ua.GetFocusedElement()
        if not raw:
            return {}
        try:
            info = {"role": ROLES.get(raw.CurrentControlType, "other"),
                    "name": " ".join(str(raw.CurrentName or "").split())[:120],
                    "password": bool(raw.CurrentIsPassword), "pid": int(raw.CurrentProcessId)}
        except Exception:
            return {}
        if not info["password"]:
            info.update(self._state_of(raw, False)["state"])
        return info

    def focused(self) -> dict[str, Any]:
        return self.call(self._focused)
