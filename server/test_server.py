"""Проверка контракта с подменой Gemini. Запуск: python test_server.py"""

import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

os.environ.update(GEMINI_API_KEY="fake", API_ACCESS_KEY="secret", HISTORY_MAX_MESSAGES="4",
                  MAX_AUDIO_MB="2", TUNNEL="0",  # не зависеть от настоящего .env
                  ASSISTANT_PERMISSIONS=os.path.join(tempfile.mkdtemp(), "permissions.json"),
                  ASSISTANT_DESKTOP="off", ASSISTANT_CONFIG="no-config.json",
                  ASSISTANT_DB=os.path.join(tempfile.mkdtemp(), "data.db"))

import httpx2
from fastapi.testclient import TestClient
from google.genai import errors, types

import main
from assistant.services import power

# Окна пользователя тесты не видят и не трогают: активация (tools/activation.py) работает с пустым рабочим столом.
from assistant.tools import activation as _activation, apps as _apps, win32 as _win32
_win32.app_windows = lambda: []
_win32.bring_to_front = lambda handle: False
_activation.WAIT_SECONDS = 0.0
_apps.BROWSER_SETTLE = 0.0


chats = main.container.chats

def reply(text):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part(text=text)]))])


async def fake_gemini(**kwargs):
    """С JSON-схемой — расшифровка голоса, без неё — ответ ассистента."""
    schema = kwargs["config"].response_schema
    return reply('{"transcript":"привет"}' if schema else "здравствуйте")

KEY = {"X-API-Key": "secret"}


class VoiceTests(unittest.TestCase):
    def setUp(self):
        for chat in chats.all_chats():
            chats.delete(chat["id"])
        self.client = TestClient(main.app)
        patcher = patch.object(main.container.gemini.client.aio.models, "generate_content",
                               new=AsyncMock(side_effect=fake_gemini))
        self.gemini = patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, data=b"abc", mime="audio/webm", headers=KEY, name="a.webm", **form):
        return self.client.post("/api/voice", headers=headers,
                                files={"audio": (name, data, mime)}, data=form)

    def test_success_matches_contract(self):
        r = self.post()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"transcript": "привет", "reply_text": "здравствуйте",
                                    "reply_audio_base64": None})

    def test_auth(self):
        for headers in ({}, {"X-API-Key": "wrong"}):
            r = self.post(headers={**headers, "Origin": "http://x"})
            self.assertEqual(r.status_code, 401)
            self.assertIn("detail", r.json())
            self.assertEqual(r.headers["access-control-allow-origin"], "*")
        self.gemini.assert_not_called()

    def test_preflight(self):
        r = self.client.options("/api/voice", headers={
            "Origin": "http://x", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-api-key"})
        self.assertEqual(r.status_code, 200)

    def test_formats(self):
        for mime, sent in [("audio/webm;codecs=opus", "audio/webm"), ("audio/ogg", "audio/ogg"),
                           ("audio/wav", "audio/wav"), ("audio/mp4", "audio/m4a")]:
            self.assertEqual(self.post(mime=mime).status_code, 200, mime)
            part = self.gemini.call_args_list[-2].kwargs["contents"][0].parts[0]
            self.assertEqual(part.inline_data.mime_type, sent)

    def test_bad_requests(self):
        cases = [self.post(mime="text/plain"), self.post(data=b""),
                 self.post(data=b"0" * (2 * 1024 * 1024 + 1)),
                 self.post(data=b"0" * (3 * 1024 * 1024)),
                 self.post(session_id="x" * 129),
                 self.client.post("/api/voice", headers=KEY)]
        for r in cases:
            self.assertEqual(r.status_code, 400, r.text)
            self.assertIsInstance(r.json()["detail"], str)
        self.gemini.assert_not_called()

    def test_history_is_trimmed_and_isolated(self):
        for _ in range(5):
            self.post(session_id="a")
        self.assertEqual(len(self.gemini.call_args.kwargs["contents"]), 5)  # 4 из истории + вопрос
        self.post(session_id="b")
        self.assertEqual(len(self.gemini.call_args.kwargs["contents"]), 1)
        self.post()  # без session_id ничего не сохраняется
        self.assertEqual([c["id"] for c in chats.all_chats()], ["a", "b"])

    def test_ten_chats_oldest_removed(self):
        for name in "abcdefghij":
            self.client.post("/api/chat", headers=KEY, json={"message": name, "session_id": name})
        self.client.post("/api/chat", headers=KEY, json={"message": "снова a", "session_id": "a"})
        new = self.client.post("/api/chats", headers=KEY).json()["id"]
        state = self.client.get("/api/state", headers=KEY, params={"chat": "a"}).json()
        self.assertEqual([c["id"] for c in state["chats"]], ["a", *"cdefghij", new])  # b давно молчал
        self.assertEqual(state["max_chats"], 10)
        self.assertEqual([m["text"] for m in state["messages"]], ["a", "здравствуйте", "снова a", "здравствуйте"])
        self.assertEqual(chats.messages("b"), [])
        self.client.delete("/api/chats/a", headers=KEY)
        self.assertEqual(len(chats.all_chats()), 9)

    def test_old_clients_do_not_pile_up_empty_chats(self):
        self.client.post("/api/chat", headers=KEY, json={"message": "раз", "session_id": "a"})
        first = self.client.post("/api/chats", headers=KEY).json()["id"]
        for _ in range(12):
            self.assertEqual(self.client.post("/api/chats", headers=KEY).json()["id"], first)
        self.assertEqual([c["id"] for c in chats.all_chats()], ["a", first])
        self.client.post("/api/chat", headers=KEY, json={"message": "два", "session_id": first})
        self.assertNotEqual(self.client.post("/api/chats", headers=KEY).json()["id"], first)

    def test_chat_appears_only_with_first_answer(self):
        def state(chat):
            return self.client.get("/api/state", headers=KEY, params={"chat": chat}).json()

        self.assertEqual(state("черновик")["chats"], [])
        self.gemini.side_effect = errors.APIError(429, {"error": {"code": 429, "message": "x"}})
        r = self.client.post("/api/chat", headers=KEY, json={"message": "раз", "session_id": "черновик"})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(self.post(session_id="черновик").status_code, 429)
        self.assertEqual(chats.all_chats(), [])
        self.gemini.side_effect = fake_gemini
        self.client.post("/api/chat", headers=KEY, json={"message": "раз", "session_id": "черновик"})
        self.assertEqual([(c["id"], c["title"]) for c in chats.all_chats()], [("черновик", "раз")])

    def test_failed_new_chat_does_not_push_out_old_ones(self):
        for number in range(10):
            chats.ensure(f"c{number}")
        before = chats.all_chats()
        self.gemini.side_effect = RuntimeError("сбой")
        r = self.client.post("/api/chat", headers=KEY, json={"message": "раз", "session_id": "new"})
        self.assertEqual(r.status_code, 500)
        self.assertEqual(chats.all_chats(), before)

    def test_chat_deleted_during_answer_stays_deleted(self):
        self.client.post("/api/chat", headers=KEY, json={"message": "раз", "session_id": "a"})

        async def delete_then_answer(**kwargs):
            chats.delete("a")
            return reply("поздно")

        self.gemini.side_effect = delete_then_answer
        r = self.client.post("/api/chat", headers=KEY, json={"message": "два", "session_id": "a"})
        self.assertEqual(r.json()["reply_text"], "поздно")
        self.assertEqual(chats.all_chats(), [])
        self.assertEqual(chats.messages("a"), [])

    def test_note_arriving_before_first_answer_is_kept(self):
        async def note_then_answer(**kwargs):
            chats.add("new", "note", "Скачано")  # как загрузка, закончившаяся раньше ответа
            return reply("готово")

        self.gemini.side_effect = note_then_answer
        self.client.post("/api/chat", headers=KEY, json={"message": "скачай", "session_id": "new"})
        self.assertEqual([m["text"] for m in chats.messages("new")], ["скачай", "готово", "Скачано"])
        chats.add("никогда не было", "note", "x")
        self.assertEqual(len(chats.all_chats()), 1)

    def test_gemini_errors(self):
        def api(code, message="x"):
            return errors.APIError(code, {"error": {"code": code, "message": message}})

        cases = [(api(429), 429), (api(400), 400), (api(400, "API key not valid"), 500),
                 (api(404), 500), (api(503), 500), (httpx2.ReadTimeout("t"), 500),
                 (httpx2.ConnectError("c"), 500), (RuntimeError("boom"), 500)]
        for exc, status in cases:
            self.gemini.side_effect = exc
            r = self.client.post("/api/voice", headers={**KEY, "Origin": "http://x"},
                                 files={"audio": ("a.wav", b"abc", "audio/wav")},
                                 data={"session_id": "e"})
            self.assertEqual(r.status_code, status, repr(exc))
            self.assertIn("detail", r.json())
            self.assertEqual(r.headers["access-control-allow-origin"], "*")
        self.assertEqual(chats.messages("e"), [])

    def test_network_errors_have_clear_text(self):
        for exc, word in [(httpx2.ReadTimeout("t"), "вовремя"), (httpx2.ConnectError("c"), "связаться")]:
            self.gemini.side_effect = exc
            self.assertIn(word, self.post().json()["detail"])

    def test_chat_shares_history_with_voice(self):
        self.post(session_id="same")
        r = self.client.post("/api/chat", headers=KEY, json={"message": "а теперь текстом", "session_id": "same"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["reply_text"], "здравствуйте")
        contents = self.gemini.call_args.kwargs["contents"]
        self.assertEqual([c.parts[0].text for c in contents][:3], ["привет", "здравствуйте", "а теперь текстом"])
        names = {d.name for d in self.gemini.call_args.kwargs["config"].tools[0].function_declarations}
        self.assertTrue({"get_time", "get_weather", "web_search", "add_note", "add_reminder"} <= names)
        self.assertFalse({"open_app", "type_text", "read_file"} & names)  # без config.json

    def test_chat_errors(self):
        for body in ({}, {"message": "  "}, {"message": "x" * 4001}):
            r = self.client.post("/api/chat", headers=KEY, json=body)
            self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.client.post("/api/chat", json={"message": "x"}).status_code, 401)
        for path in ("/api/reminders", "/api/state"):
            self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.put("/api/permissions", json={"mic": True}).status_code, 401)
        self.gemini.assert_not_called()

    def test_power(self):
        def send(action, headers=KEY):
            return self.client.post("/api/power", headers=headers, json={"action": action})

        # Настоящий shutdown.exe в тестах не вызывается никогда.
        with patch.object(power, "_run", return_value=0) as run:
            self.assertEqual(send("shutdown", {}).status_code, 401)
            self.assertEqual(send("format").status_code, 400)
            run.assert_not_called()
            self.assertEqual(send("shutdown").json(), {"ok": True, "delay": 30})
            self.assertEqual(run.call_args.args[:3], ("/s", "/t", "30"))
            self.assertEqual(send("cancel").json(), {"ok": True})
            self.assertEqual(run.call_args.args, ("/a",))
            run.return_value = 5
            self.assertEqual(send("shutdown").status_code, 500)
            run.reset_mock()
            self.client.put("/api/permissions", headers=KEY, json={"power": False})
            self.assertEqual(send("shutdown").status_code, 400)
            self.client.put("/api/permissions", headers=KEY, json={"power": True})
            run.assert_not_called()

    def test_state_has_wake_targets(self):
        targets = self.client.get("/api/state", headers=KEY).json()["wake"]
        for target in targets:
            self.assertRegex(target["mac"], r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")

    def test_bad_model_output(self):
        for text in ("", "not json"):
            self.gemini.side_effect = None
            self.gemini.return_value = reply(text)
            self.assertEqual(self.post().status_code, 500)


if __name__ == "__main__":
    unittest.main()
