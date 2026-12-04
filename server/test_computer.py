"""JARVIS Control: Computer Use (UI Automation, мышь, координаты, проверка результата, кнопки, стоп и перехват),
управление ПК с телефона (кадры, ручной ввод), сценарии из действий в окнах.

Gemini подменён (ответы задаёт тест), UI Automation и мышь в основных тестах поддельные: настоящие окна, мышь и
клавиатура не трогаются. LiveUia — настоящий UI Automation на своём тестовом окне WinForms (без мыши и клавиатуры).
LiveInput — настоящие мышь и клавиатура в этом окне, только при JARVIS_LIVE_INPUT=1 (двигает курсор пользователя).
Запуск: python test_computer.py"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

TMP = Path(tempfile.mkdtemp()).resolve()
ALLOWED = TMP / "allowed"
ALLOWED.mkdir()
APPS = {"блокнот": {"command": "notepad.exe", "process": "notepad.exe", "allow_input": True},
        "telegram": {"command": "C:/x/Telegram.exe", "process": "Telegram.exe", "allow_input": True},
        "калькулятор": {"command": "calc.exe", "process": "CalculatorApp.exe"}}
(TMP / "config.json").write_text(json.dumps({"folders": [str(ALLOWED)], "apps": APPS}), encoding="utf-8")
os.environ.update(GEMINI_API_KEY="fake", TUNNEL="0", API_ACCESS_KEY="k" * 32, SEMANTIC_MODEL="off",
                  ASSISTANT_DESKTOP="off", ASSISTANT_CONFIG=str(TMP / "config.json"), ASSISTANT_DB=str(TMP / "data.db"),
                  ASSISTANT_PERMISSIONS=str(TMP / "permissions.json"), ASSISTANT_MCP_CONFIG=str(TMP / "mcp.json"))

from fastapi.testclient import TestClient  # noqa: E402
from google.genai import types  # noqa: E402

import main  # noqa: E402
from assistant.api import control as control_api  # noqa: E402
from assistant.core import computer as cu, proactive as proactive_module  # noqa: E402
from assistant.core.computer import ComputerUse, critical_name  # noqa: E402
from assistant.core.policy import Policy, Trust  # noqa: E402
from assistant.core.command import Command  # noqa: E402
from assistant.core.tasks import COMPUTER_LIMITS, _key, _Run, budget_max  # noqa: E402
from assistant.core.tool import current_chat  # noqa: E402
from assistant.errors import ToolError  # noqa: E402
from assistant.services import pointer  # noqa: E402
from assistant.services.screen import Monitor  # noqa: E402
from assistant.services.uia import Element, Snapshot, UiaWorker  # noqa: E402
from assistant.storage.permissions import TITLES  # noqa: E402
from assistant.tools import win32  # noqa: E402

proactive_module.Proactive._run = lambda self: asyncio.sleep(10 ** 6)

KEY = {"X-API-Key": "k" * 32}
S = main.container
HWND = 111


def call(name, /, **args):
    return (name, args)


def reply(*calls, text=None):
    parts = [types.Part(function_call=types.FunctionCall(name=name, args=args)) for name, args in calls]
    if text is not None:
        parts.append(types.Part(text=text))
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=parts))])


class Model:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    async def __call__(self, **kwargs):
        self.calls.append(list(kwargs["contents"]))
        return self.replies.pop(0) if self.replies else reply(text="Готово.")


def results(contents) -> list[dict]:
    return [p.function_response.response for c in contents for p in c.parts or () if p.function_response]


class FakeUia:
    """UI Automation без окон: элементы задаёт тест, действия записываются."""

    def __init__(self):
        self.calls, self.value, self.number = [], "", 0
        self.elements = [Element(1, "button", "Дисплей", (10, 10, 110, 40), ("invoke",)),
                         Element(2, "edit", "Поиск", (10, 50, 300, 70), ("value",)),
                         Element(3, "button", "Удалить всё", (10, 80, 110, 100), ("invoke",)),
                         Element(4, "edit", "Пароль", (10, 110, 300, 130), ("value",), password=True),
                         Element(5, "list", "Список", (10, 140, 300, 300), ("scroll",)),
                         Element(6, "checkbox", "Тёмная тема", (10, 310, 200, 330), ("toggle",), ("off",))]

    def snapshot(self, hwnd, read=False):
        self.number += 1
        return Snapshot(self.number, hwnd, list(self.elements), text="страница" if read else "")

    def act(self, n, element, action, text=""):
        self.calls.append((action, element.name, text))
        if action == "locate":
            return {"done": True, "rect": element.rect}
        if action == "set_value":
            self.value = text
            return {"done": True, "state": {"value": text}}
        if action == "toggle":
            return {"done": True, "state": {"toggle": 1}}
        if action == "scroll":
            return {"done": True, "state": {"scroll": 40.0}}
        return {"done": True, "state": {}}

    def focused(self):
        return {"role": "edit", "name": "Поиск", "value": self.value, "password": False}

    def at_point(self, x, y):
        return {"role": "button", "name": "Дисплей", "pid": 1}

    def stop(self):
        pass


class Base(unittest.TestCase):
    """Окно разрешённой программы 111 (Блокнот) — активно; мышь и клавиатура записываются, а не нажимаются."""

    process = ("notepad", "app")

    def setUp(self):
        S.permissions.update({name: False for name in TITLES})
        S.permissions.update({"apps": True, "browser": True, "computer": True, "screen": True,
                              "remote_control": True, "vision": True})
        S.permissions.set_autonomy("personal") if hasattr(S.permissions, "set_autonomy") else None
        S.agent.pending.clear()
        c = S.computer
        c.halted = c.manual = False
        c.snapshot, c.recording = None, None
        c.status.update(task="", goal="", actions=0, updated=0.0)
        c._fails.clear()
        c._shots.clear()
        c.log.clear()
        self.uia = FakeUia()
        c.uia = self.uia
        self.input: list = []
        pictures = iter(range(10 ** 6))
        patches = [
            patch.object(c, "kind", side_effect=lambda hwnd: self.process),
            patch.object(c, "resolve", return_value=HWND),
            patch.object(c, "activate"), patch.object(c, "ensure_front"),
            patch.object(c, "windows", return_value=[]),
            patch.object(c, "observe", side_effect=lambda hwnd: {"front": HWND,
                                                               "picture": bytes([next(pictures) * 60 % 250]) * 10}),
            patch.object(win32, "foreground", return_value=HWND),
            patch.object(win32, "app_windows", return_value=[(HWND, "Окно", 1, False)]),
            patch.object(win32, "tap", side_effect=lambda combo: self.input.append(("key", combo))),
            patch.object(win32, "send_char", side_effect=lambda ch: self.input.append(("char", ch))),
            patch.object(pointer, "click", side_effect=lambda *a, **k: self.input.append(("click", a, k))),
            patch.object(pointer, "scroll", side_effect=lambda *a, **k: self.input.append(("scroll", a, k))),
            patch.object(pointer, "move", side_effect=lambda *a: self.input.append(("move", a))),
            patch.object(pointer, "window_at", return_value=HWND),
            patch.object(cu, "SETTLE", 0),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.client = TestClient(main.app)
        self.local = TestClient(main.app, base_url="http://localhost:8000", client=("127.0.0.1", 50000))
        self.chat = "chat-" + self.id().rsplit(".", 1)[-1][-30:] + str(time.monotonic_ns())[-6:]

    def ask(self, text, *replies):
        model = Model(*replies)
        with patch.object(S.gemini.client.aio.models, "generate_content", new=model):
            answer = self.client.post("/api/chat", headers=KEY, json={"message": text, "session_id": self.chat})
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json(), model


# ---------------------------------------------------------------- координаты

class CoordinateTests(unittest.TestCase):
    def test_fractions_to_physical_pixels_on_any_monitor(self):
        self.assertEqual(pointer.to_screen(0, 0, 1920, 1080, 500, 500), (960, 540))
        self.assertEqual(pointer.to_screen(0, 0, 3840, 2160, 500, 500), (1920, 1080))  # 4K, масштаб 150–200 %
        self.assertEqual(pointer.to_screen(-2560, -200, 2560, 1440, 0, 0), (-2560, -200))  # монитор слева и выше
        self.assertEqual(pointer.to_screen(-2560, -200, 2560, 1440, 1000, 1000), (-1, 1239))  # не выходит за край
        self.assertEqual(pointer.to_screen(1920, 0, 1280, 1024, 250, 750), (2240, 768))  # второй монитор справа
        for bad in ((-1, 5), (5, 1001)):
            with self.assertRaises(ToolError):
                pointer.to_screen(0, 0, 100, 100, *bad)

    def test_frame_point_refused_when_window_moved_or_picture_changed(self):
        same = Image.new("RGB", (200, 100), (40, 40, 40))
        shown = {"picture": same}
        computer = ComputerUse(S.pc.catalog, S.permissions, FakeUia(), grab=lambda box: shown["picture"].resize(
            (max(1, box[2] - box[0]), max(1, box[3] - box[1]))))
        rect = pointer.Box(-1000, 0, -600, 200)
        with patch.object(pointer, "window_rect", return_value=rect), \
                patch.object(pointer, "window_at", return_value=HWND):
            frame = computer.add_frame(HWND, rect, same)
            x, y, _ = computer.point(frame.id, 500, 500)
            self.assertEqual((x, y), (-800, 100))  # окно на мониторе слева: отрицательные координаты
            shown["picture"] = Image.new("RGB", (200, 100), (250, 250, 250))
            with self.assertRaisesRegex(ToolError, "изменился"):
                computer.point(frame.id, 500, 500)
        with patch.object(pointer, "window_rect", return_value=pointer.Box(-990, 0, -590, 200)):
            with self.assertRaisesRegex(ToolError, "сдвинулось"):
                computer.point(frame.id, 500, 500)
        with patch.object(pointer, "window_rect", return_value=rect), \
                patch.object(pointer, "window_at", return_value=999):
            shown["picture"] = same
            with self.assertRaisesRegex(ToolError, "закрывает"):
                computer.point(frame.id, 500, 500)

    def test_critical_names(self):
        for name in ("Удалить всё", "Отправить", "Купить сейчас", "Оплатить", "Скачать PDF", "Delete", "Send",
                     "Place order", "Подтвердить", "Выйти из аккаунта"):
            self.assertTrue(critical_name(name), name)
        for name in ("Дисплей", "Поиск", "Настройки", "Формат", "Назад", "Тёмная тема", "Сохранить в избранное"):
            self.assertFalse(critical_name(name), name)


# ---------------------------------------------------------------- действия и кнопки

class ActionTests(Base):
    def test_ordinary_click_without_button_and_verified(self):
        answer, model = self.ask("Открой настройки и нажми Дисплей",
                                 reply(call("computer_state", find="дисплей")),
                                 reply(call("computer_click", element=1, target="кнопка Дисплей")),
                                 reply(text="Открыл раздел «Дисплей»."))
        self.assertFalse(answer.get("confirm"), answer)
        self.assertIn(("invoke", "Дисплей", ""), self.uia.calls)  # UI Automation, а не координаты
        done = results(model.calls[-1])[-1]["result"]
        self.assertTrue(done["sent"])
        self.assertIn("интерфейс изменился", done["verified"])
        state = results(model.calls[1])[0]["result"]
        self.assertIn("1 button «Дисплей» [invoke]", state["elements"])
        self.assertIn("поле пароля", " ".join(state["elements"]))
        self.assertNotIn("secret", json.dumps(state, ensure_ascii=False))

    def test_no_extra_buttons_for_scroll_keys_toggle(self):
        answer, _ = self.ask("Прокрути список вниз, включи тёмную тему и перейди в конец",
                             reply(call("computer_state")),
                             reply(call("computer_scroll", direction="down", element=5),
                                   call("computer_click", element=6, action="toggle"),
                                   call("computer_key", keys=["ctrl+end"])),
                             reply(text="Готово."))
        self.assertFalse(answer.get("confirm"), answer)
        self.assertIn(("scroll", "Список", "down"), self.uia.calls)
        self.assertIn(("key", "ctrl+end"), self.input)

    def test_critical_element_needs_button(self):
        answer, _ = self.ask("Нажми удалить всё", reply(call("computer_state")),
                             reply(call("computer_click", element=3)), reply(text="Жду подтверждения."))
        self.assertEqual(len(answer["confirm"]), 1)
        self.assertNotIn(("invoke", "Удалить всё", ""), self.uia.calls)

    def test_typing_user_words_without_button_other_text_with_button(self):
        answer, _ = self.ask("Найди в поиске котики", reply(call("computer_state")),
                             reply(call("computer_type", element=2, text="котики")), reply(text="Ввёл."))
        self.assertFalse(answer.get("confirm"), answer)
        self.assertEqual(self.uia.value, "котики")
        answer, _ = self.ask("Заполни это поле моими данными", reply(call("computer_state")),
                             reply(call("computer_type", element=2, text="Иван Петров, +7 900 000-00-00")),
                             reply(text="Жду."))
        self.assertEqual(len(answer["confirm"]), 1)  # текст придумала модель (или взят из памяти) — кнопкой

    def test_cyrillic_multiline_typed_by_characters_into_checked_window(self):
        self.uia.elements[1] = Element(2, "edit", "Поиск", (10, 50, 300, 70), ())  # без ValuePattern: клавиатурой
        self.uia.focused = lambda: {"role": "edit", "name": "Поиск", "value": "", "password": False}
        answer, _ = self.ask("Напиши в поле: Привет\nмир", reply(call("computer_state")),
                             reply(call("computer_type", element=2, text="Привет\nмир")), reply(text="Ввёл."))
        self.assertFalse(answer.get("confirm"), answer)
        typed = "".join(item[1] for item in self.input if item[0] == "char")
        self.assertEqual(typed, "Приветмир")
        self.assertIn(("key", "shift+enter"), self.input)  # перевод строки не отправляет сообщение
        self.assertIn(("key", "ctrl+a"), self.input)        # поле заменяется, а не дописывается

    def test_password_field_refused(self):
        answer, model = self.ask("Введи в поле пароль qwerty", reply(call("computer_state")),
                                 reply(call("computer_type", element=4, text="qwerty")), reply(text="Нельзя."))
        error = results(model.calls[-1])[-1]
        self.assertIn("пароль", error.get("error", ""))
        self.assertNotIn(("set_value", "Пароль", "qwerty"), self.uia.calls)

    def test_enter_sends_only_by_button_in_messenger(self):
        self.process = ("telegram", "app")
        answer, _ = self.ask("Найди чат мама и напиши привет", reply(call("computer_state")),
                             reply(call("computer_type", element=2, text="привет", enter=True)), reply(text="Жду."))
        self.assertEqual(len(answer["confirm"]), 1)
        self.process = ("chrome", "browser")
        answer, _ = self.ask("Найди на сайте расписание", reply(call("computer_state")),
                             reply(call("computer_type", element=2, text="расписание", enter=True)),
                             reply(text="Ищу."))
        self.assertFalse(answer.get("confirm"), answer)
        self.assertIn(("key", "enter"), self.input)

    def test_coordinates_from_checked_frame(self):
        picture = Image.new("RGB", (400, 200), (10, 10, 10))
        with patch.object(pointer, "window_rect", return_value=pointer.Box(0, 0, 800, 400)), \
                patch.object(pointer, "virtual_screen", return_value=pointer.Box(-1920, 0, 1920, 1080)), \
                patch.object(S.computer, "_grab", lambda box: picture.resize((box[2] - box[0], box[3] - box[1]))):
            answer, model = self.ask("Найди на экране красную кнопку и нажми",
                                     reply(call("computer_look")),
                                     reply(call("computer_click", frame="f1", x=250, y=500, target="красная кнопка")),
                                     reply(text="Нажал."))
        self.assertFalse(answer.get("confirm"), answer)
        frame = results(model.calls[1])[0]["result"]["frame"]
        self.assertTrue(frame.startswith("f"))
        clicks = [item for item in self.input if item[0] == "click"]
        self.assertEqual(clicks[0][1][:2], (200, 200))

    def test_stop_halts_and_new_request_resumes(self):
        S.computer.status.update(updated=time.time(), actions=1)
        model = Model()
        with patch.object(S.gemini.client.aio.models, "generate_content", new=model):
            stopped = self.client.post("/api/chat", headers=KEY, json={"message": "Стоп!", "session_id": self.chat})
        self.assertIn("Остановился", stopped.json()["reply_text"])
        self.assertEqual(model.calls, [])  # без Gemini
        self.assertTrue(S.computer.halted)
        current_chat.set(self.chat)
        with self.assertRaisesRegex(ToolError, "остановил"):
            S.computer.gate()
        answer, _ = self.ask("Нажми Дисплей", reply(call("computer_state")), reply(call("computer_click", element=1)),
                             reply(text="Нажал."))
        self.assertFalse(S.computer.halted)
        self.assertIn(("invoke", "Дисплей", ""), self.uia.calls)

    def test_takeover_blocks_agent(self):
        self.local.post("/api/control/takeover", headers=KEY)
        answer, model = self.ask("Нажми Дисплей", reply(call("computer_state")),
                                 reply(call("computer_click", element=1)), reply(text="Не вышло."))
        self.assertIn("сам", results(model.calls[-1])[-1].get("error", ""))
        self.assertNotIn(("invoke", "Дисплей", ""), self.uia.calls)
        self.local.post("/api/control/release", headers=KEY)
        self.assertFalse(S.computer.manual)

    def test_permission_off_and_automation_refused(self):
        S.permissions.update({"computer": False})
        answer, model = self.ask("Нажми Дисплей", reply(call("computer_state")), reply(text="Выключено."))
        self.assertIn("выключено", results(model.calls[-1])[-1].get("error", ""))
        S.permissions.update({"computer": True})
        token = current_chat.set("auto-123")
        try:
            with self.assertRaises(ToolError):
                S.computer.gate()
        finally:
            current_chat.reset(token)

    def test_retry_limit(self):
        current_chat.set(self.chat)
        key = S.computer.started("computer_click", {"element": 9}, "notepad", self.chat)
        for _ in range(cu.MAX_RETRIES):
            S.computer.finished(key, False, "не вышло")
        with self.assertRaisesRegex(ToolError, "другой способ"):
            S.computer.started("computer_click", {"element": 9}, "notepad", self.chat)


class PolicyTests(unittest.TestCase):
    def test_everyday_after_foreign_text_needs_users_verb(self):
        tool = S.agent.tools["computer_click"]
        trust = Trust(tainted=True)
        self.assertEqual(Policy.reason(tool, {"element": 1}, trust, Command("нажми кнопку дисплей")), "")
        self.assertEqual(Policy.reason(tool, {"element": 1}, trust, Command("что там написано?")),
                         "not_ordered_after_foreign_text")
        self.assertEqual(Policy.reason(tool, {"element": 1}, trust, Command("нажми"), "cautious"), "cautious")

    def test_tasks_allow_repeated_clicks_and_bigger_budget(self):
        task = {"id": "t1", "chat_id": "c", "state": S.tasks._state("Задача", "цель")}
        run = _Run(S.tasks, task, Trust())
        click, note = S.agent.tools["computer_click"], S.agent.tools["add_note"]
        run.state["done"] = [_key(click, {"element": 1}), _key(note, {"text": "x"})]
        self.assertFalse(run.guard(click, {"element": 1}))
        with self.assertRaises(ToolError):
            run.guard(note, {"text": "x"})
        self.assertLess(budget_max(run.state, "tools"), COMPUTER_LIMITS["tools"])
        run.state["computer"] = True
        self.assertEqual(budget_max(run.state, "tools"), COMPUTER_LIMITS["tools"])

    def test_live_has_computer_tools_without_screenshots(self):
        from assistant.core.live import LIVE_TOOLS

        self.assertIn("computer_click", LIVE_TOOLS)
        self.assertIn("computer_control", LIVE_TOOLS)
        self.assertNotIn("computer_look", LIVE_TOOLS)

    def test_scenario_steps_semantic_only(self):
        tools = S.computer.scenarios
        self.assertEqual(tools.check_step({"tool": "computer_do", "app": "notepad", "name": "Файл"})["action"],
                         "click")
        for bad in ({"tool": "computer_do", "app": "notepad", "name": "x", "action": "format_disk"},
                    {"tool": "computer_do", "app": "notepad", "name": "", "action": "click"},
                    {"tool": "computer_do", "app": "notepad", "name": "x", "x": 10}):
            with self.assertRaises(ToolError):
                tools.check_step(bad)


# ---------------------------------------------------------------- телефон

class RemoteTests(Base):
    monitors = [Monitor(0, 0, 1920, 1080, True), Monitor(-1280, -200, 0, 824, False)]

    def setUp(self):
        super().setUp()
        picture = Image.new("RGB", (1920, 1080), (20, 30, 40))
        for item in (patch.object(control_api.screen, "monitors", return_value=self.monitors),
                     patch.object(control_api.screen, "grab", return_value=picture),
                     patch.object(pointer, "cursor", return_value=(100, 100)),
                     patch.object(pointer, "drag", side_effect=lambda *a: self.input.append(("drag", a)))):
            item.start()
            self.addCleanup(item.stop)

    def test_frames_on_request_with_etag(self):
        first = self.client.get("/api/control/frame?monitor=1&width=640", headers=KEY)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["content-type"], "image/jpeg")
        self.assertEqual(first.headers["x-monitor-width"], "1920")
        again = self.client.get("/api/control/frame?monitor=1&width=640",
                                headers={**KEY, "If-None-Match": first.headers["etag"]})
        self.assertEqual(again.status_code, 304)
        S.permissions.update({"screen": False})
        self.assertEqual(self.client.get("/api/control/frame", headers=KEY).status_code, 400)

    def test_manual_input_only_in_takeover_and_on_right_monitor(self):
        event = {"monitor": 2, "action": "click", "x": 0.5, "y": 0.5}
        self.assertEqual(self.client.post("/api/control/input", headers=KEY, json=event).status_code, 409)
        self.client.post("/api/control/takeover", headers=KEY)
        self.assertEqual(self.client.post("/api/control/input", headers=KEY, json=event).status_code, 200)
        self.assertEqual(self.input[-1][1][:2], (-640, 312))  # середина левого монитора, выше основного
        self.client.post("/api/control/input", headers=KEY, json={"action": "text", "text": "Привет"})
        self.assertEqual("".join(item[1] for item in self.input if item[0] == "char"), "Привет")
        self.client.post("/api/control/input", headers=KEY, json={"action": "key", "keys": "alt+tab"})
        self.assertIn(("key", "alt+tab"), self.input)
        bad = self.client.post("/api/control/input", headers=KEY, json={"action": "key", "keys": "ctrl+alt+delete"})
        self.assertEqual(bad.status_code, 400)
        S.permissions.update({"remote_control": False})
        self.assertEqual(self.client.post("/api/control/input", headers=KEY, json=event).status_code, 400)
        self.client.post("/api/control/release", headers=KEY)

    def test_remote_permissions_enabled_only_on_pc(self):
        S.permissions.update({"remote_control": False, "computer": False})
        self.assertEqual(self.client.put("/api/permissions", headers=KEY,
                                         json={"remote_control": True}).status_code, 400)
        self.assertEqual(self.local.put("/api/permissions", headers=KEY,
                                        json={"remote_control": True, "computer": True}).status_code, 200)

    def test_state_for_clients(self):
        state = self.client.get("/api/state", headers=KEY).json()
        self.assertIn("computer", state)
        self.assertIn("computer", state["permission_titles"])
        self.assertIn("remote_control", state["permission_titles"])
        view = self.client.get("/api/control", headers=KEY).json()
        self.assertEqual(len(view["monitors"]), 2)
        self.assertFalse(view["manual"])


# ---------------------------------------------------------------- настоящий UI Automation (своё окно)

FORM = r"""
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object System.Windows.Forms.Form
$f.Text = "Jarvis UIA test"; $f.Width = 420; $f.Height = 320; $f.StartPosition = "Manual"; $f.Left = 200; $f.Top = 200
$b = New-Object System.Windows.Forms.Button; $b.Text = "Применить"; $b.Top = 10; $b.Left = 10; $b.Width = 120
$l = New-Object System.Windows.Forms.Label; $l.Text = "ждёт"; $l.Top = 15; $l.Left = 150
$t = New-Object System.Windows.Forms.TextBox; $t.Top = 50; $t.Left = 10; $t.Width = 300; $t.AccessibleName = "Поиск"
$p = New-Object System.Windows.Forms.TextBox; $p.Top = 80; $p.Left = 10; $p.UseSystemPasswordChar = $true
$p.AccessibleName = "Пароль"; $p.Text = "secret-value"
$c = New-Object System.Windows.Forms.CheckBox; $c.Text = "Тёмная тема"; $c.Top = 110; $c.Left = 10; $c.Width = 200
$lb = New-Object System.Windows.Forms.ListBox; $lb.Top = 140; $lb.Left = 10; $lb.Height = 90; $lb.Width = 200
$lb.AccessibleName = "Список"; 1..40 | ForEach-Object { [void]$lb.Items.Add("Пункт $_") }
$b.Add_Click({ $l.Text = "нажато" })
$f.Controls.AddRange(@($b, $l, $t, $p, $c, $lb))
$f.Add_Shown({ [Console]::Out.WriteLine($f.Handle.ToInt64()); [Console]::Out.Flush() })
$timer = New-Object System.Windows.Forms.Timer; $timer.Interval = 60000; $timer.Add_Tick({ $f.Close() }); $timer.Start()
[void]$f.ShowDialog()
"""


class FormWindow(unittest.TestCase):
    """Своё тестовое окно WinForms в отдельном процессе (UI Automation в своём же процессе может зависнуть)."""

    @classmethod
    def setUpClass(cls):
        script = TMP / "form.ps1"
        script.write_text(FORM, encoding="utf-8-sig")  # PowerShell 5.1 читает UTF-8 только с BOM
        cls.window = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                                      stdout=subprocess.PIPE, text=True)
        cls.hwnd = int(cls.window.stdout.readline().strip())
        time.sleep(0.5)
        cls.uia = UiaWorker()

    @classmethod
    def tearDownClass(cls):
        cls.uia.stop()
        cls.window.kill()

    def find(self, name, read=False):
        snap = self.uia.snapshot(self.hwnd, read)
        return snap, next(e for e in snap.elements if e.name == name)


@unittest.skipUnless(os.name == "nt", "UI Automation — только Windows")
class LiveUia(FormWindow):
    """Настоящий UI Automation. Мышь и клавиатура не используются."""

    def test_find_invoke_value_toggle_scroll_and_verify(self):
        snap, button = self.find("Применить")
        self.assertEqual(button.role, "button")
        self.assertIn("invoke", button.actions)
        self.assertFalse(any(e.name in ("Свернуть", "Закрыть") for e in snap.elements))  # кнопки заголовка скрыты
        self.assertTrue(self.uia.act(button.n, button, "invoke")["done"])
        time.sleep(0.3)
        snap, _ = self.find("Применить", read=True)
        self.assertIn("нажато", snap.text)  # результат проверен по самому окну
        _, field = self.find("Поиск")
        state = self.uia.act(field.n, field, "set_value", "Привет, мир — ёжик")["state"]
        self.assertEqual(state["value"], "Привет, мир — ёжик")
        _, box = self.find("Тёмная тема")
        self.assertEqual(self.uia.act(box.n, box, "toggle")["state"]["toggle"], 1)
        _, listing = self.find("Список")
        before = self.uia.act(listing.n, listing, "scroll", "down")["state"]["scroll"]
        after = self.uia.act(listing.n, listing, "scroll", "down")["state"]["scroll"]
        self.assertGreater(after, before)

    def test_password_never_read(self):
        snap, secret = self.find("Пароль")
        self.assertTrue(secret.password)
        self.assertEqual(secret.value, "")
        self.assertNotIn("secret-value", repr(snap))
        with self.assertRaises(ToolError):
            self.uia.act(secret.n, secret, "set_value", "x")

    def test_changed_interface_detected(self):
        _, button = self.find("Применить")
        self.uia.snapshot(self.hwnd)  # новый снимок — старые объекты отпущены
        stale = Element(button.n, "button", "Другая кнопка", button.rect, button.actions)
        with self.assertRaises(ToolError):
            self.uia.act(button.n, stale, "invoke")


@unittest.skipUnless(os.name == "nt" and os.environ.get("JARVIS_LIVE_INPUT") == "1",
                     "настоящие мышь и клавиатура: JARVIS_LIVE_INPUT=1")
class LiveInput(FormWindow):
    """Двигает настоящий курсор и печатает в своём тестовом окне (только по явному JARVIS_LIVE_INPUT=1)."""

    def test_mouse_click_keyboard_cyrillic_wheel(self):
        from assistant.tools import activation

        self.assertTrue(activation.show((self.hwnd, "", win32.pid_of(self.hwnd), False)).ok)
        _, button = self.find("Применить")
        x, y = button.center
        pointer.click(x, y)  # move() сверяет курсор с целью до нажатия (DPI, несколько мониторов)
        time.sleep(0.3)
        snap, _ = self.find("Применить", read=True)
        self.assertIn("нажато", snap.text)
        _, field = self.find("Поиск")
        self.uia.act(field.n, field, "set_value", "")
        pointer.click(*field.center)
        for char in "Ёлка 2026":
            self.assertEqual(win32.foreground(), self.hwnd)
            win32.send_char(char)
        time.sleep(0.2)
        self.assertEqual(self.find("Поиск")[1].value, "Ёлка 2026")
        _, listing = self.find("Список")
        before = self.uia.act(listing.n, listing, "locate")
        pointer.scroll(*listing.center, 3)
        time.sleep(0.2)
        self.assertGreater(self.uia.act(listing.n, listing, "scroll", "up")["state"]["scroll"], -1)
        self.assertTrue(before["done"])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    unittest.main()
