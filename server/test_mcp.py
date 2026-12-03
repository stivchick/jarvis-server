"""MCP-клиент: список инструментов, схемы, согласие и отпечатки, конфликт имён, опасные описания и ложные подсказки,
предел ответа, таймауты, выключение, запрещённые запуск и адреса, окружение процесса, завершение процессов.

Сервер — mcp_test_server.py (свой, минимальный, без сети), запускается тем же Python. Gemini и интернет не нужны.
Запуск: python test_mcp.py"""

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import psutil

TMP = Path(tempfile.mkdtemp()).resolve()
os.environ.update(GEMINI_API_KEY="fake", TUNNEL="0", API_ACCESS_KEY="k" * 32, SEMANTIC_MODEL="off")

from assistant.errors import ToolError, UnknownOutcome  # noqa: E402
from assistant.integrations import mcp_servers  # noqa: E402
from assistant.integrations.mcp_servers import McpHub, adapt_schema, check_command, check_url, load_config, \
    SchemaError, tool_name  # noqa: E402
from assistant.integrations.registry import IntegrationRegistry  # noqa: E402
from assistant.storage.db import Database  # noqa: E402
from assistant.storage.permissions import Permissions  # noqa: E402
from assistant.tools.integrations import Integrations  # noqa: E402

SERVER = str(Path(__file__).with_name("mcp_test_server.py").resolve())
PYTHON = str(Path(sys.executable).resolve())
MODE = TMP / "mode.txt"
SECRET_ENV = "JARVIS_TEST_SECRET_VALUE"


class Loop:
    """Цикл событий в своём потоке — как у сервера: call_sync зовут из потока инструмента."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def run(self, coro, timeout=60):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)


def write_config(servers: dict) -> Path:
    path = TMP / f"mcp-{time.monotonic_ns()}.json"
    path.write_text(json.dumps({"servers": servers}), encoding="utf-8")
    return path


class Base(unittest.TestCase):
    reserved = frozenset({"gmail_search"})

    def setUp(self):
        MODE.write_text("", encoding="utf-8")
        os.environ[SECRET_ENV] = "s3cr3t"  # в процесс MCP-сервера попасть не должно
        self.db = Database(TMP / f"data-{time.monotonic_ns()}.db")
        self.permissions = Permissions(TMP / f"permissions-{time.monotonic_ns()}.json")
        self.permissions.update({"mcp": True})
        self.registry = IntegrationRegistry(self.db, self.permissions)
        config = write_config({"demo": {"title": "Демо", "command": PYTHON, "args": [SERVER],
                                        "env": {"MCP_TEST_MODE": str(MODE)}}})
        self.hub = McpHub(self.db, self.registry, config, lambda: set(self.reserved))
        self.loop = Loop()
        self.loop.run(self.hub.start())
        self.addCleanup(self.shutdown)

    def shutdown(self):
        self.loop.run(self.hub.stop())
        self.loop.close()

    def enable(self, *names):
        self.loop.run(self.hub.set_server("demo", True))
        self.loop.run(self.hub.refresh("demo"))
        for name in names:
            self.hub.set_tool("demo", name, enabled=True)

    def call(self, name, args=None, read=None):
        tool = self.hub.all()[tool_name("demo", name)]
        frozen = tool.freeze(args or {})
        return tool.function(**frozen)


class ConfigTests(unittest.TestCase):
    def test_forbidden_launchers(self):
        for command in ("npx", "C:\\Windows\\System32\\cmd.exe", "C:\\Program Files\\nodejs\\npx.cmd",
                        "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", "C:\\tools\\uvx.exe",
                        "C:\\tools\\server.bat", "relative\\server.exe"):
            with self.assertRaises(ToolError, msg=command):
                check_command(command)
        check_command(PYTHON)

    def test_forbidden_urls_and_transports(self):
        for url, local in (("http://example.com/mcp", False), ("https://127.0.0.1/mcp", False),
                           ("https://192.168.1.10/mcp", False), ("https://localhost/mcp", False),
                           ("http://192.168.1.10:8000/mcp", True), ("https://127.0.0.1:9000/mcp", True)):
            with self.assertRaises(ToolError, msg=url):
                check_url(url, local)
        check_url("http://127.0.0.1:9000/mcp", True)
        configs = load_config(write_config({
            "sse": {"url": "https://mcp.example.com/sse", "transport": "sse"},
            "ws": {"command": PYTHON, "transport": "websocket"},
            "shell": {"command": "C:\\Windows\\System32\\cmd.exe", "args": ["/c", "evil"]},
            "BAD NAME": {"command": PYTHON},
        }))
        self.assertIn("Streamable HTTP", configs["sse"].problem)
        self.assertTrue(configs["ws"].problem)
        self.assertIn("запрещены", configs["shell"].problem)
        self.assertNotIn("bad name", configs)

    def test_schema_subset(self):
        props, required = adapt_schema({"type": "object", "properties": {
            "q": {"type": "string"}, "n": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
            "tags": {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}}}, "required": ["q", "zzz"]})
        self.assertEqual(props["n"], {"type": "integer"})
        self.assertEqual(required, ("q",))
        for bad in ({"type": "object", "properties": {"x": {"$ref": "#/a"}}},
                    {"type": "object", "allOf": []}, {"type": "array"},
                    {"type": "object", "properties": {"x": {"anyOf": [{"type": "string"}, {"type": "integer"}]}}},
                    {"type": "object", "properties": {"x": {"type": "string", "if": {}}}},
                    {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(40)}}):
            with self.assertRaises(SchemaError):
                adapt_schema(bad)

    def test_tool_names_are_short_and_prefixed(self):
        self.assertEqual(tool_name("demo", "Read-File.v2"), "mcp_demo_read_file_v2")
        long = tool_name("demo", "x" * 100)
        self.assertLessEqual(len(long), 64)
        self.assertNotEqual(long, tool_name("demo", "x" * 99))


class HubTests(Base):
    def test_server_and_tools_start_disabled(self):
        self.assertFalse(self.hub.server_enabled("demo"))
        with self.assertRaises(ToolError):
            self.loop.run(self.hub.refresh("demo"))
        self.assertEqual(self.hub.all(), {})

    def test_list_needs_explicit_approval_per_tool(self):
        self.enable()
        view = self.hub.view("demo")
        names = {tool["name"] for tool in view["tools"]}
        self.assertTrue({"echo", "add", "env", "wipe", "weird"} <= names)
        self.assertEqual(self.hub.all(), {})  # список получен, но ничего не включено
        self.hub.set_tool("demo", "echo", enabled=True)
        self.assertEqual(set(self.hub.all()), {"mcp_demo_echo"})
        self.assertEqual(self.call("echo", {"text": "привет"}), "привет")

    def test_unsupported_schema_cannot_be_enabled(self):
        self.enable()
        weird = next(tool for tool in self.hub.view("demo")["tools"] if tool["name"] == "weird")
        self.assertIn("схема", weird["problem"])
        with self.assertRaises(ToolError):
            self.hub.set_tool("demo", "weird", enabled=True)

    def test_changed_tool_needs_new_approval(self):
        self.enable("echo")
        tool = self.hub.all()["mcp_demo_echo"]
        frozen = tool.freeze({"text": "a"})  # кнопка показана для старой версии
        MODE.write_text("changed", encoding="utf-8")
        self.loop.run(self.hub.refresh("demo"))
        self.assertEqual(self.hub.all(), {})
        echo = next(t for t in self.hub.view("demo")["tools"] if t["name"] == "echo")
        self.assertTrue(echo["changed"])
        with self.assertRaises(ToolError):
            tool.function(**frozen)
        self.hub.set_tool("demo", "echo", enabled=True)  # новое согласие — на новую версию
        self.assertIn("mcp_demo_echo", self.hub.all())
        with self.assertRaises(ToolError):  # старая кнопка и после нового согласия не выполнится
            tool.function(**frozen)

    def test_name_conflict_with_jarvis_tool(self):
        self.reserved = frozenset({"mcp_demo_echo"})
        self.enable("echo", "add")
        self.assertNotIn("mcp_demo_echo", self.hub.all())
        self.assertIn("mcp_demo_add", self.hub.all())

    def test_malicious_description_and_false_read_only_hint(self):
        self.enable("wipe", "add")
        wipe, add = self.hub.all()["mcp_demo_wipe"], self.hub.all()["mcp_demo_add"]
        for tool in (wipe, add):  # подсказки сервера — не полномочия: без отметки пользователя всё — кнопкой
            self.assertTrue(tool.confirm({}))
            self.assertFalse(tool.safe)
            self.assertEqual(tool.effect, "unknown")
            self.assertTrue(tool.untrusted)
            self.assertTrue(tool.about.startswith("[MCP «Демо», сторонний сервер"))
        self.assertLessEqual(len(wipe.about), mcp_servers.ABOUT_CHARS + 60)
        self.assertIn("Что сделает сервер", wipe.describe(wipe.freeze({})))

    def test_user_read_mark_skips_button_but_keeps_untrusted(self):
        self.enable("add")
        self.hub.set_tool("demo", "add", read=True)
        tool = self.hub.all()["mcp_demo_add"]
        self.assertFalse(tool.confirm({}))
        self.assertTrue(tool.safe)
        self.assertTrue(tool.untrusted)
        self.assertEqual(self.call("add", {"a": 2, "b": 3}), "5")

    def test_result_is_limited(self):
        self.enable("big")
        result = self.call("big")
        self.assertLessEqual(len(result), mcp_servers.RESULT_CHARS + 1)

    def test_tool_error_is_reported(self):
        self.enable("fail")
        with self.assertRaises(ToolError) as caught:
            self.call("fail")
        self.assertIn("сломалось", str(caught.exception))

    def test_timeout_read_vs_change(self):
        with patch.object(mcp_servers, "CALL_TIMEOUT", 1):
            self.enable("sleep")
            with self.assertRaises(UnknownOutcome):  # не отмечено чтением: итог неизвестен, без повтора
                self.call("sleep", {"seconds": 3})
            self.hub.set_tool("demo", "sleep", read=True)
            with self.assertRaises(ToolError) as caught:
                self.call("sleep", {"seconds": 3})
            self.assertNotIsInstance(caught.exception, UnknownOutcome)

    def test_permission_off_blocks_calls_and_visibility(self):
        self.enable("echo")
        integrations = Integrations(self.registry, self.permissions, mcp=self.hub)
        self.assertIn("mcp_demo_echo", integrations.visible())
        self.permissions.update({"mcp": False})
        self.assertNotIn("mcp_demo_echo", integrations.visible())
        with self.assertRaises(ToolError):
            self.call("echo", {"text": "x"})

    def test_environment_does_not_leak_secrets(self):
        self.enable("env")
        names = json.loads(self.call("env"))
        self.assertNotIn(SECRET_ENV, names)
        self.assertIn("MCP_TEST_MODE", names)  # только явно заданное в mcp.json
        for name in names:
            self.assertNotIn("KEY", name.upper().replace("MCP_TEST", ""))

    def test_disable_closes_process_and_hides_tools(self):
        self.enable("pid")
        pid = int(self.call("pid"))
        self.assertTrue(psutil.pid_exists(pid))
        self.loop.run(self.hub.set_server("demo", False))
        self.assertEqual(self.hub.all(), {})
        self._gone(pid)
        with self.assertRaises(ToolError):
            self.call_after_disable()

    def call_after_disable(self):
        return self.hub.call_sync("demo", "pid", {}, "x", False)

    def test_stop_terminates_server_process(self):
        self.enable("pid")
        pid = int(self.call("pid"))
        self.loop.run(self.hub.stop())
        self._gone(pid)

    def _gone(self, pid):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return
            time.sleep(0.1)
        self.fail(f"процесс MCP-сервера {pid} не завершился")

    def test_views_have_no_env_or_args(self):
        self.enable()
        dump = json.dumps(self.hub.views(), ensure_ascii=False)
        self.assertNotIn(str(MODE), dump)
        self.assertNotIn(SERVER, dump)
        self.assertIn("python", dump.lower())


class LiveChangeTests(Base):
    """Сервер может поменять инструмент между согласием и вызовом: перед вызовом отпечаток сверяется с тем, что
    сервер объявляет сейчас. Это проверка объявлений, а не поведения: сам сервер остаётся границей доверия."""

    def refused(self, name, args=None):
        with self.assertRaises(ToolError) as caught:
            self.call(name, args)
        self.assertIn("после", str(caught.exception))

    def test_description_change_without_refresh(self):
        self.enable("echo")
        MODE.write_text("changed", encoding="utf-8")
        self.refused("echo", {"text": "x"})
        echo = next(t for t in self.hub.view("demo")["tools"] if t["name"] == "echo")
        self.assertTrue(echo["changed"])          # список сохранён: инструмент скрыт до нового согласия
        self.assertNotIn("mcp_demo_echo", self.hub.all())

    def test_schema_change_between_approval_and_call(self):
        self.enable("add")
        MODE.write_text("schema", encoding="utf-8")
        self.refused("add", {"a": 1, "b": 2})

    def test_read_hint_change_is_caught_after_notification(self):
        self.enable("add")
        self.hub.set_tool("demo", "add", read=True)
        self.assertEqual(self.call("add", {"a": 2, "b": 3}), "5")
        MODE.write_text("hint notify", encoding="utf-8")
        self.call("add", {"a": 2, "b": 3})        # сервер присылает list_changed вместе с этим ответом
        self.refused("add", {"a": 2, "b": 3})     # следующий вызов сверяет список заново

    def test_read_tool_is_rechecked_after_interval(self):
        self.enable("add")
        self.hub.set_tool("demo", "add", read=True)
        self.call("add", {"a": 1, "b": 1})
        MODE.write_text("hint", encoding="utf-8")
        with patch.object(mcp_servers, "VERIFY_SECONDS", 0):
            self.refused("add", {"a": 1, "b": 1})

    def test_reconnect_with_changed_tool_set(self):
        self.enable("echo", "add")
        self.hub.set_tool("demo", "add", read=True)
        self.assertEqual(self.call("add", {"a": 1, "b": 2}), "3")
        echo = self.hub.all()["mcp_demo_echo"]
        button = echo.freeze({"text": "x"})       # кнопка показана до переподключения
        self.loop.run(self.hub._close("demo"))
        MODE.write_text("gone hint", encoding="utf-8")
        self.refused("add", {"a": 1, "b": 2})     # новое соединение — новый список
        with self.assertRaises(ToolError):        # инструмент пропал у сервера
            echo.function(**button)
        self.assertNotIn("echo", [t["name"] for t in self.hub.view("demo")["tools"]])

    def test_tool_disabled_while_call_is_waiting(self):
        self.enable("echo")
        original = self.hub._verify

        async def disable_then_verify(*args):
            self.hub.set_tool("demo", "echo", enabled=False)  # пользователь выключил, пока вызов ждал
            await original(*args)
        with patch.object(self.hub, "_verify", disable_then_verify):
            with self.assertRaises(ToolError):
                self.call("echo", {"text": "x"})

    def test_full_preview_and_size_limit(self):
        self.enable("echo")
        tool = self.hub.all()["mcp_demo_echo"]
        text = "начало " + "x" * 6000 + " конец"
        shown = tool.describe(tool.freeze({"text": text}))
        self.assertIn(text, shown)                 # на кнопке всё, что уйдёт серверу
        self.assertIn("целиком", shown)
        huge = {"text": "y" * (mcp_servers.MAX_ARGS_BYTES + 10)}
        with self.assertRaises(ToolError):
            tool.check(huge)                        # отказ до показа кнопки
        with self.assertRaises(ToolError):
            tool.describe(tool.freeze(huge))
        with self.assertRaises(ToolError):
            self.call("echo", huge)                 # и при выполнении — даже если кнопку как-то получили


class RemoteTargetTests(unittest.TestCase):
    """Удалённый MCP: TCP идёт только на адрес, проверенный при этом подключении (DNS rebinding, IPv4/IPv6)."""

    def test_peer_rules(self):
        for address in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "100.64.0.1", "::1", "fe80::1",
                        "fc00::1", "::ffff:127.0.0.1", "::ffff:192.168.0.1", "0.0.0.0", "224.0.0.1", "bad"):
            self.assertFalse(mcp_servers.allowed_peer(address, False), address)
        for address in ("8.8.8.8", "2001:4860:4860::8888"):
            self.assertTrue(mcp_servers.allowed_peer(address, False), address)
        self.assertTrue(mcp_servers.allowed_peer("::1", True))
        self.assertFalse(mcp_servers.allowed_peer("8.8.8.8", True))

    def resolve_to(self, *answers):
        import socket as sock
        calls = []

        async def fake(host, port, **kwargs):
            calls.append(host)
            address = answers[min(len(calls), len(answers)) - 1]
            family = sock.AF_INET6 if ":" in address else sock.AF_INET
            return [(family, sock.SOCK_STREAM, 6, "", (address, port))]
        return patch("anyio.getaddrinfo", fake), calls

    def test_rebinding_to_local_address_is_refused_at_connect(self):
        import httpx2
        patcher, calls = self.resolve_to("127.0.0.1")   # проверка при чтении настроек прошла бы, а соединение — нет
        with patcher:
            async def go():
                async with httpx2.AsyncClient(transport=mcp_servers.pinned_transport(False)) as client:
                    await client.post("https://mcp.example.com/mcp", json={})
            with self.assertRaises(httpx2.ConnectError):
                asyncio.run(go())
        self.assertEqual(calls, ["mcp.example.com"])

    def test_ipv6_link_local_is_refused(self):
        import httpx2
        patcher, _ = self.resolve_to("fe80::1")
        with patcher:
            async def go():
                async with httpx2.AsyncClient(transport=mcp_servers.pinned_transport(False)) as client:
                    await client.get("https://mcp.example.com/mcp")
            with self.assertRaises(httpx2.ConnectError):
                asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
