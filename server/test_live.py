"""JARVIS Live: билеты и WebSocket, поток звука, прерывание, история, инструменты через Policy, лимиты, учёт.

Gemini Live подменён (FakeLive: сообщения задаёт тест, отправленное записывается). База, права и config.json —
временные. Ни сети, ни квоты, ни микрофона. Запуск: python test_live.py"""

import asyncio
import json
import os
import tempfile
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

TMP = Path(tempfile.mkdtemp()).resolve()
(TMP / "config.json").write_text(json.dumps({"folders": [], "apps": {}}), encoding="utf-8")
os.environ.update(GEMINI_API_KEY="fake", TUNNEL="0", API_ACCESS_KEY="k" * 32, SEMANTIC_MODEL="off",
                  LIVE_ENABLED="1", GEMINI_LIVE_MODEL="fake-live", LIVE_IDLE_TIMEOUT_SECONDS="600",
                  ASSISTANT_DESKTOP="off", ASSISTANT_CONFIG=str(TMP / "config.json"), ASSISTANT_DB=str(TMP / "data.db"),
                  ASSISTANT_PERMISSIONS=str(TMP / "permissions.json"), ASSISTANT_MCP_CONFIG=str(TMP / "mcp.json"))

from fastapi.testclient import TestClient  # noqa: E402
from google.genai import types  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

import main  # noqa: E402
from assistant.core import live as live_module, proactive as proactive_module  # noqa: E402
from assistant.core.live import LiveManager  # noqa: E402
from assistant.storage.permissions import TITLES  # noqa: E402
from assistant.core.agent import readable  # noqa: E402
from assistant.tools import search as search_module  # noqa: E402
from unittest.mock import Mock, patch  # noqa: E402

proactive_module.Proactive._run = lambda self: asyncio.sleep(10 ** 6)
KEY = {"X-API-Key": "k" * 32}
S = main.container
LIVE: LiveManager = S.live


class FakeLink:
    def __init__(self, loop):
        self.loop = loop
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.audio, self.frames, self.history, self.responses, self.turns = [], [], [], [], []

    def push(self, message):  # из потока теста
        self.loop.call_soon_threadsafe(self.inbox.put_nowait, message)

    async def send_audio(self, pcm):
        self.audio.append(pcm)

    async def send_frame(self, data, mime):
        self.frames.append(mime)

    async def send_history(self, turns):
        self.history.append(turns)

    async def send_tool_responses(self, responses):
        self.responses.append(responses)

    async def send_turn(self, turns):
        self.turns.append(turns)

    async def receive(self):
        while True:
            message = await self.inbox.get()
            if message is None:
                return
            yield message


class FakeLive:
    def __init__(self):
        self.links: list[FakeLink] = []
        self.configs = []

    @asynccontextmanager
    async def connect(self, model, config):
        self.configs.append((model, config))
        link = FakeLink(asyncio.get_running_loop())
        self.links.append(link)
        yield link


def server(**content) -> types.LiveServerMessage:
    return types.LiveServerMessage(server_content=types.LiveServerContent(**content))


def said(text):
    return server(input_transcription=types.Transcription(text=text))


def spoken(text):
    return server(output_transcription=types.Transcription(text=text))


def audio(data=b"\x01\x00" * 100):
    return server(model_turn=types.Content(role="model", parts=[types.Part(inline_data=types.Blob(
        data=data, mime_type="audio/pcm;rate=24000"))]))


def tool_call(name, **args):
    return types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[types.FunctionCall(
        id="c1", name=name, args=args)]))


class Base(unittest.TestCase):
    def setUp(self):
        S.permissions.update({name: False for name in TITLES})
        S.permissions.update({"live_audio": True})
        S.agent.pending.clear()
        with LIVE._db.connect() as db:
            db.execute("DELETE FROM live_usage")
            db.execute("DELETE FROM live_settings")
        self.fake = FakeLive()
        LIVE._transport = self.fake
        self.client = TestClient(main.app)
        self.chat = "live-" + str(time.monotonic_ns())

    def ticket(self):
        answer = self.client.post("/api/live/ticket", headers=KEY)
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()["ticket"]

    def until(self, ws, kind, **match):
        for _ in range(50):
            event = ws.receive()
            if "text" in event and event["text"]:
                data = json.loads(event["text"])
                if data.get("type") == kind and all(data.get(k) == v for k, v in match.items()):
                    return data
        self.fail(f"нет события {kind}")

    def open(self):
        ws = self.client.websocket_connect(f"/api/live/ws?ticket={self.ticket()}")
        socket = ws.__enter__()
        self.addCleanup(lambda: ws.__exit__(None, None, None))
        socket.send_json({"type": "start", "chat_id": self.chat})
        self.until(socket, "state", state="listening")
        return socket, self.fake.links[-1]


class AuthTests(Base):
    def test_ticket_needs_key_and_permission(self):
        self.assertEqual(self.client.post("/api/live/ticket").status_code, 401)
        S.permissions.update({"live_audio": False})
        self.assertEqual(self.client.post("/api/live/ticket", headers=KEY).status_code, 400)

    def test_socket_without_or_reused_ticket_rejected(self):
        for url in ("/api/live/ws", "/api/live/ws?ticket=bad", "/api/live/ws?api_key=" + "k" * 32):
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect(url) as ws:
                    ws.receive_text()
        ticket = self.ticket()
        with self.client.websocket_connect(f"/api/live/ws?ticket={ticket}") as ws:
            ws.send_json({"type": "end"})
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(f"/api/live/ws?ticket={ticket}") as ws:
                ws.receive_text()
        self.assertEqual(len(self.fake.configs), 0)  # без start — к Gemini не подключались

    def test_foreign_origin_rejected(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(f"/api/live/ws?ticket={self.ticket()}",
                                               headers={"origin": "https://evil.example"}) as ws:
                ws.receive_text()

    def test_disabled_without_model(self):
        LIVE.update({"model": ""})
        original = LIVE.env
        LIVE.env = type("E", (), {**{k: getattr(original, k) for k in dir(original) if k.startswith("live_")},
                                  "live_model": ""})()
        try:
            status = self.client.get("/api/live/status", headers=KEY).json()
            self.assertFalse(status["available"])
            self.assertIn("модель", status["reason"])
        finally:
            LIVE.env = original


class SessionTests(Base):
    def test_audio_flows_both_ways_and_history_saved(self):
        ws, link = self.open()
        ws.send_bytes(b"\x00\x01" * 800)
        link.push(said("Который час?"))
        self.until(ws, "transcript", role="user")
        link.push(audio())
        event = ws.receive()
        while not event.get("bytes"):  # сначала приходит state speaking
            event = ws.receive()
        self.assertEqual(event["bytes"], b"\x01\x00" * 100)
        link.push(spoken("Двенадцать часов."))
        self.until(ws, "transcript", role="model")
        link.push(server(turn_complete=True))
        self.until(ws, "state", state="listening")
        ws.send_json({"type": "end"})
        self.until(ws, "closed")
        self.assertTrue(link.audio)
        messages = S.chats.messages(self.chat, 10)
        self.assertEqual([m["role"] for m in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["text"], "Который час?")
        self.assertEqual(LIVE.usage.today()["sessions"], 1)
        for _ in range(50):
            if LIVE.active is None:
                break
            time.sleep(0.02)
        self.assertIsNone(LIVE.active)

    def test_interrupted_drops_late_audio_and_marks_reply(self):
        ws, link = self.open()
        link.push(said("Расскажи"))
        link.push(spoken("Длинный ответ"))
        link.push(server(interrupted=True))
        self.until(ws, "interrupted")
        link.push(audio(b"\x02\x00" * 10))  # поздний фрагмент прерванного ответа
        link.push(server(turn_complete=True))
        self.until(ws, "state", state="listening")
        ws.send_json({"type": "end"})
        rest = []
        for _ in range(10):
            event = ws.receive()
            if event.get("bytes"):
                rest.append(event["bytes"])
            if event.get("text") and '"closed"' in event["text"]:
                break
        self.assertEqual(rest, [])
        reply = S.chats.messages(self.chat, 10)[-1]
        self.assertIn("прерван", reply["text"])

    def test_second_session_refused(self):
        ws, _ = self.open()
        with self.client.websocket_connect(f"/api/live/ws?ticket={self.ticket()}") as other:
            self.assertIn("уже идёт", other.receive_json()["message"])
        ws.send_json({"type": "end"})

    def test_mute_drops_audio(self):
        ws, link = self.open()
        ws.send_json({"type": "mute"})
        self.until(ws, "muted", muted=True)
        ws.send_bytes(b"\x00\x01" * 800)
        ws.send_json({"type": "end"})
        self.until(ws, "closed")
        self.assertEqual(link.audio, [])


class ToolTests(Base):
    def test_safe_tool_runs_and_answers_model(self):
        ws, link = self.open()
        link.push(said("Сколько времени?"))
        link.push(tool_call("get_time"))
        for _ in range(100):
            if link.responses:
                break
            time.sleep(0.02)
        self.assertEqual(link.responses[0][0].name, "get_time")
        self.assertNotIn("error", link.responses[0][0].response)
        ws.send_json({"type": "end"})

    def test_untrusted_remember_needs_button(self):
        ws, link = self.open()
        link.push(tool_call("remember", text="пароль от почты 1234", category="fact"))  # реплики пользователя нет
        event = self.until(ws, "confirm")
        self.assertTrue(event["items"])
        self.assertFalse(any("1234" in str(m) for m in S.memory.store.all()))
        ws.send_json({"type": "end"})

    def test_tool_outside_live_set_refused(self):
        ws, link = self.open()
        link.push(said("Напечатай привет"))
        link.push(tool_call("type_text", text="привет"))
        for _ in range(100):
            if link.responses:
                break
            time.sleep(0.02)
        self.assertIn("error", link.responses[0][0].response)
        ws.send_json({"type": "end"})

    def test_cancelled_call_not_executed(self):
        session = live_module.LiveSession(LIVE, None, False)
        session._cancelled.add("c1")
        session._tools.put_nowait((0, [types.FunctionCall(id="c1", name="get_time", args={})]))
        sent = []

        class Link:
            async def send_tool_responses(self, responses):
                sent.append(responses)

        session._link = Link()
        session.chat = self.chat

        async def go():
            task = asyncio.create_task(session._tool_worker())
            await asyncio.sleep(0.1)
            task.cancel()

        asyncio.run(go())
        self.assertEqual(sent, [])
        self.assertEqual(LIVE.usage.today()["tool_calls"], 0)


class ResumeTests(Base):
    def test_go_away_resumes_with_handle_once_and_old_calls_not_answered(self):
        ws, link = self.open()
        self.assertIsNone(self.fake.configs[0][1].session_resumption.handle)
        link.push(types.LiveServerMessage(session_resumption_update=types.LiveServerSessionResumptionUpdate(
            new_handle="h1", resumable=True)))
        link.push(types.LiveServerMessage(go_away=types.LiveServerGoAway(time_left="5s")))
        link.push(None)  # Gemini закрыл соединение
        self.until(ws, "state", state="reconnecting")
        self.until(ws, "state", state="listening")
        self.assertEqual(len(self.fake.links), 2)
        self.assertEqual(self.fake.configs[1][1].session_resumption.handle, "h1")
        self.assertEqual(self.fake.links[1].history, [])  # история второй раз не отправляется
        ws.send_bytes(b"\x00\x01" * 800)
        ws.send_json({"type": "end"})
        self.until(ws, "closed")
        self.assertTrue(self.fake.links[1].audio)

    def test_close_without_go_away_ends_session(self):
        ws, link = self.open()
        link.push(types.LiveServerMessage(session_resumption_update=types.LiveServerSessionResumptionUpdate(
            new_handle="h1", resumable=True)))
        link.push(None)
        self.assertIn("Gemini", self.until(ws, "closed")["reason"])
        self.assertEqual(len(self.fake.links), 1)


class LimitTests(Base):
    def test_permission_revoked_closes(self):
        ws, _ = self.open()
        S.permissions.update({"live_audio": False})
        self.assertIn("Разрешение", self.until(ws, "closed")["reason"])

    def test_session_limit_ends(self):
        LIVE.update({"max_session_minutes": 10})
        clock = [1000.0]
        LIVE.clock = lambda: clock[0]
        try:
            ws, _ = self.open()
            clock[0] += 601
            self.assertIn("истекло", self.until(ws, "closed")["reason"])
            self.assertGreaterEqual(LIVE.usage.today()["connect_seconds"], 600)
        finally:
            LIVE.clock = time.monotonic

    def test_daily_limit_survives_restart(self):
        LIVE.update({"max_daily_minutes": 30})
        LIVE.usage.add("connect_seconds", 30 * 60)
        self.assertEqual(self.client.post("/api/live/ticket", headers=KEY).status_code, 400)
        again = LiveManager(LIVE.env, S.permissions, LIVE._db, S.agent, S.chats, LIVE.context, "", (10, 1000),
                            FakeLive)
        self.assertIn("лимит", again.unavailable())

    def test_default_and_no_daily_limit(self):
        with LIVE._db.connect() as db:
            db.execute("DELETE FROM live_settings")
        cfg = LIVE.config()
        self.assertEqual((cfg["max_daily_minutes"], cfg["max_session_minutes"]), (120, 30))  # 2 часа по умолчанию
        LIVE.usage.add("connect_seconds", 10 * 3600)
        self.assertIn("лимит", LIVE.unavailable())
        LIVE.update({"max_daily_minutes": 0, "max_session_minutes": 0})
        self.assertEqual(LIVE.unavailable(), "")  # без внутреннего предела — доступен
        status = LIVE.status()
        self.assertIsNone(status["daily_left_seconds"])
        self.assertTrue(status["cost_note"])  # предупреждение о расходах
        self.assertEqual(live_module.resumes_for(0), live_module.EXTENDED_RESUMES)
        self.assertGreater(live_module.resumes_for(60), live_module.resumes_for(10))
        again = LiveManager(LIVE.env, S.permissions, LIVE._db, S.agent, S.chats, LIVE.context, "", (10, 1000),
                            FakeLive)  # после перезапуска выбор тот же
        self.assertEqual(again.config()["max_daily_minutes"], 0)

    def test_spend_cap_is_separate(self):
        LIVE.update({"max_daily_minutes": 0})
        env = LIVE.env
        try:
            LIVE.env = type("Env", (), {**{k: getattr(env, k) for k in ("live_enabled", "live_model", "live_voice",
                                                                         "live_idle_timeout_seconds")},
                                        "live_spend_cap_minutes": 45})()
            cfg = LIVE.config()
            self.assertEqual((cfg["max_daily_minutes"], cfg["effective_daily_minutes"]), (0, 45))
            LIVE.usage.add("connect_seconds", 46 * 60)
            self.assertIn("лимит", LIVE.unavailable())
        finally:
            LIVE.env = env

    def test_audio_rate_and_queue_bounded(self):
        session = live_module.LiveSession(LIVE, None, False)
        for _ in range(200):
            session._audio_in(b"\x00" * 16000)
        self.assertLessEqual(session._audio.qsize(), live_module.AUDIO_QUEUE)
        self.assertLessEqual(session._bytes_window[1], live_module.AUDIO_RATE_MAX)
        session._audio_in(b"\x00" * (live_module.AUDIO_FRAME_MAX + 2))  # слишком большой кадр
        session._audio_in(b"\x00" * 3)  # нечётная длина — не PCM16

    def test_usage_and_settings_api(self):
        self.assertEqual(self.client.patch("/api/live/settings", headers=KEY, json={"model": "bad name!"}).status_code,
                         400)
        self.assertEqual(self.client.patch("/api/live/settings", headers=KEY,
                                           json={"max_daily_minutes": 999}).status_code, 400)  # только из списка
        answer = self.client.patch("/api/live/settings", headers=KEY,
                                   json={"voice": "Kore", "max_daily_minutes": 480, "idle_timeout_seconds": 300})
        self.assertEqual(answer.json()["voice"], "Kore")
        self.assertEqual(answer.json()["max_daily_minutes"], 480)  # больше прежних 30 минут .env
        self.assertEqual(answer.json()["idle_timeout_seconds"], 300)
        usage = self.client.get("/api/live/usage", headers=KEY).json()
        self.assertIn("connect_seconds", usage["today"])

    def test_no_capture_after_close(self):
        ws, link = self.open()
        ws.send_json({"type": "end"})
        self.until(ws, "closed")
        before = len(link.audio)
        try:
            ws.send_bytes(b"\x00\x01" * 800)
        except Exception:
            pass
        time.sleep(0.1)
        self.assertEqual(len(link.audio), before)
        for _ in range(50):
            if LIVE.active is None:
                break
            time.sleep(0.02)
        self.assertIsNone(LIVE.active)


def heard(text, finished=False):
    return server(input_transcription=types.Transcription(text=text, finished=finished))


class VoiceTurnTests(Base):
    """server/AUTONOMY.md: Live — та же автономность, что в чате; реплика берётся из расшифровки, даже поздней."""

    VIDEOS = [search_module._item(f"vid{n:08d}", f"Гайд {n}", "Канал", 600) for n in range(1, 7)]

    def answers(self, link, count=1):
        for _ in range(200):
            if len(link.responses) >= count:
                return link.responses[count - 1][0].response
            time.sleep(0.02)
        self.fail("нет ответа инструменту")

    def test_call_before_transcript_in_parts_runs_without_button(self):
        S.permissions.update({"browser": True})
        opener = Mock(return_value="Страница открыта в браузере; браузер на переднем плане.")
        tools = S.agent.tools["open_result"].function.__self__
        with patch.object(search_module, "_from_page", return_value=self.VIDEOS), patch.object(tools, "opener", opener):
            ws, link = self.open()
            session = LIVE.active
            session.trust.tainted = session.trust.private = True  # кадры экрана уже были: самый строгий случай
            link.push(tool_call("youtube_search", query="гайд Линг Mobile Legends"))  # вызов раньше расшифровки
            link.push(heard("Найди гайд "))
            link.push(heard("на Линга в мобайл легендс", finished=True))
            result = self.answers(link)
            self.assertNotIn("status", result)
            self.assertEqual(result["result"]["results"][1]["title"], "Гайд 2")
            cards = self.until(ws, "search")["search"]
            self.assertEqual(len(cards["items"]), 5)
            link.push(spoken("Нашёл пять видео."))
            link.push(server(turn_complete=True))
            link.push(heard("Давай второе."))  # новая реплика: пауза в расшифровке заканчивает её
            link.push(tool_call("open_result", number=2))
            result = self.answers(link, 2)
            self.assertIn("Открыл видео №2", result["result"])
            opener.assert_called_once_with("https://www.youtube.com/watch?v=vid00000002")
            ws.send_json({"type": "end"})

    def test_old_reply_is_not_a_new_command(self):
        S.permissions.update({"apps": True})
        ws, link = self.open()
        session = LIVE.active
        session.trust.tainted = True
        link.push(heard("Найди гайд", finished=True))
        link.push(spoken("Нашёл."))
        link.push(server(turn_complete=True))
        time.sleep(0.2)
        link.push(tool_call("set_volume", level=100))  # новой реплики нет: прошлая «найди» — не согласие
        self.until(ws, "confirm")
        ws.send_json({"type": "end"})

    def test_button_result_continues_the_conversation(self):
        ws, link = self.open()
        link.push(tool_call("remember", text="кофе без сахара", category="preference"))  # реплики нет — кнопка
        item = self.until(ws, "confirm")["items"][0]
        self.assertEqual(LIVE.active.state, "waiting_confirmation")
        answer = self.client.post("/api/confirm", headers=KEY, json={"id": item["id"], "approve": True})
        self.assertEqual(answer.status_code, 200, answer.text)
        event = self.until(ws, "confirmed")
        self.assertTrue(event["approved"])
        self.assertNotIn("{", event["text"])  # итог по-человечески, не словарь
        for _ in range(100):
            if link.turns:
                break
            time.sleep(0.02)
        turns = link.turns[0]
        self.assertEqual([t.role for t in turns], ["model", "user"])
        self.assertIn("Служебное", turns[-1].parts[0].text)
        self.assertEqual(len(link.responses), 1)  # закрытый вызов повторно не отвечается
        ws.send_json({"type": "end"})

    def test_readable_results(self):
        self.assertEqual(readable({"result": "Telegram открыт."}), "Telegram открыт.")
        self.assertEqual(readable({"results": [{"n": 1, "title": "Гайд", "channel": "MLBB", "url": "https://x"}],
                                   "search_id": "ab12"}), "1. Гайд — MLBB")
        self.assertNotIn("{", readable({"status": "ок", "id": 5}))


if __name__ == "__main__":
    unittest.main()
