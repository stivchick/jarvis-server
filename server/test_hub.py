"""JARVIS File Hub и Intelligence: рабочий стол, передача ПК <-> телефон, история, профиль, алиасы, проекты.
Запуск: python test_hub.py. Настоящий рабочий стол, Gemini и программы не трогаются: рабочий стол — временная папка."""

import atexit
import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

# Не в TEMP: он внутри AppData, а AppData для изменений закрыта.
HOME = Path(tempfile.mkdtemp(dir=Path.home(), prefix="jarvis-hub-test-")).resolve()
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
ALLOWED, DESK, OUTSIDE = HOME / "allowed", HOME / "desk", HOME / "outside"
for folder in (ALLOWED, DESK, OUTSIDE, DESK / "Личные документы", DESK / "Проект"):
    folder.mkdir()
(HOME / "config.json").write_text(json.dumps({
    "folders": [str(ALLOWED), str(DESK / "Проект")],
    "apps": {"блокнот": {"command": "notepad.exe", "process": "notepad.exe"},
             "edge": {"command": "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
                      "process": "msedge.exe"},
             "chrome": {"command": "C:/Program Files/Google/Chrome/Application/chrome.exe", "process": "chrome.exe"},
             "vs code": {"command": "C:/Apps/Code.exe", "process": "Code.exe"},
             "телеграм": {"command": "tg:", "process": "Telegram.exe"}}}), encoding="utf-8")
os.environ.update(GEMINI_API_KEY="fake", TUNNEL="0", API_ACCESS_KEY="k" * 32, SEMANTIC_MODEL="off",
                  ASSISTANT_DESKTOP=str(DESK), ASSISTANT_CONFIG=str(HOME / "config.json"),
                  ASSISTANT_DB=str(HOME / "data.db"), ASSISTANT_PERMISSIONS=str(HOME / "permissions.json"))

from fastapi.testclient import TestClient
from google.genai import types

import main
from assistant.core.command import Command
from assistant.core.policy import Policy, Trust
from assistant.errors import ToolError
from assistant.tools import activation as _activation, apps as _apps, win32 as _win32
from assistant.tools.hub import clean_name

_win32.app_windows = lambda: []
_win32.bring_to_front = lambda handle: False
_activation.WAIT_SECONDS = 0.0
_apps.BROWSER_SETTLE = 0.0

KEY = {"X-API-Key": "k" * 32}
S = main.container
AGENT, PC, PROFILE = S.agent, S.pc, S.profile


def reply(text=None, call=None):
    part = types.Part(function_call=types.FunctionCall(name=call[0], args=call[1])) if call else types.Part(text=text)
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))])


def local_client():
    return TestClient(main.app, base_url="http://localhost:8000", client=("127.0.0.1", 50000))


def clean():
    for folder in (ALLOWED, DESK, OUTSIDE):
        for item in folder.iterdir():
            if item.name in ("Личные документы", "Проект"):
                continue
            shutil.rmtree(item) if item.is_dir() and not item.is_junction() else (
                os.rmdir(item) if item.is_junction() else item.unlink())


class DesktopTests(unittest.TestCase):
    """Файлы прямо на рабочем столе доступны без folders; вложенные папки — только через folders."""

    def setUp(self):
        clean()
        self.client = TestClient(main.app)
        (DESK / "Конспект анатомия.pdf").write_bytes(b"%PDF-1.4 test" + b"0" * 100)
        (DESK / "Архив.zip").write_bytes(b"PK\x03\x04zip")
        (DESK / "Заметки.txt").write_text("заметки", encoding="utf-8")
        (DESK / "Личные документы" / "паспорт.pdf").write_bytes(b"secret")
        (DESK / "Проект" / "план.md").write_text("план", encoding="utf-8")
        (DESK / "ключ.pem").write_text("key", encoding="utf-8")
        (DESK / "запуск.bat").write_text("x", encoding="utf-8")

    def test_list_desktop_and_sections(self):
        roots = self.client.get("/api/browse", headers=KEY).json()["roots"]
        self.assertEqual(roots[0]["root"], -1)
        self.assertEqual(roots[0]["name"], "Рабочий стол")
        page = self.client.get("/api/files/desktop", headers=KEY, params={"sort": "name"}).json()
        names = {e["name"]: e for e in page["entries"]}
        self.assertEqual(set(names), {"Личные документы", "Проект", "Архив.zip", "Заметки.txt",
                                      "Конспект анатомия.pdf"})  # ключ и команда не видны
        self.assertTrue(names["Личные документы"]["locked"])  # содержимое закрыто
        self.assertEqual(names["Проект"]["root"], 1)  # разрешена в folders: внутрь — по её номеру
        self.assertEqual(names["Конспект анатомия.pdf"]["kind"], "pdf")
        self.assertTrue(names["Архив.zip"]["sendable"])
        by_size = self.client.get("/api/files/desktop", headers=KEY, params={"sort": "size"}).json()["entries"]
        self.assertEqual([e["name"] for e in by_size if not e["folder"]][0], "Конспект анатомия.pdf")

    def test_nested_folders_stay_closed(self):
        self.assertEqual(self.client.get("/api/browse", headers=KEY,
                                         params={"root": -1, "path": "Личные документы"}).status_code, 400)
        for path in (DESK / "Личные документы" / "паспорт.pdf", DESK / "ключ.pem", DESK / "запуск.bat"):
            with self.assertRaises(ToolError, msg=path):
                PC.files.send_file(str(path))
        with self.assertRaises(ToolError):
            PC.files.read_file(str(DESK / "Личные документы" / "паспорт.pdf"))
        self.assertEqual(PC.files.read_file(str(DESK / "Проект" / "план.md")), "план")  # разрешённая вложенная

    def test_send_to_phone_from_pc_explorer(self):
        sent = self.client.post("/api/shelf", headers=KEY, json={"root": -1, "path": "Конспект анатомия.pdf"})
        self.assertEqual(sent.status_code, 200, sent.text)
        names = [item["name"] for item in self.client.get("/api/state", headers=KEY).json()["shelf"]]
        self.assertIn("Конспект анатомия.pdf", names)
        for path in ("Личные документы/паспорт.pdf", "ключ.pem", "запуск.bat", "../x.pdf"):
            self.assertEqual(self.client.post("/api/shelf", headers=KEY, json={"root": -1, "path": path}).status_code,
                             400, path)

    def test_junction_on_desktop_does_not_open_outside(self):
        import _winapi
        (OUTSIDE / "чужой.txt").write_text("x", encoding="utf-8")
        _winapi.CreateJunction(str(OUTSIDE), str(DESK / "ссылка"))
        for path in (DESK / "ссылка" / "чужой.txt", DESK / "ссылка"):
            with self.assertRaises(ToolError):
                PC.files.send_file(str(path))
        entries = self.client.get("/api/files/desktop", headers=KEY).json()["entries"]
        self.assertNotIn("ссылка", [e["name"] for e in entries])

    def test_find_on_desktop_without_permission(self):
        found = PC.files.find_files("анатомия")
        self.assertEqual([f["name"] for f in found], ["Конспект анатомия.pdf"])
        self.assertTrue(found[0]["on_desktop"])
        self.assertEqual([f["name"] for f in PC.files.find_files("анотомия")], ["Конспект анатомия.pdf"])  # опечатка
        self.assertEqual([f["name"] for f in PC.files.find_files("", kind="archive")], ["Архив.zip"])
        self.assertNotIn("паспорт.pdf", [f["name"] for f in PC.files.find_files("паспорт")])
        listed = PC.files.desktop_files(kind="pdf")
        self.assertEqual([f["name"] for f in listed["files"]], ["Конспект анатомия.pdf"])
        self.assertEqual(PC.files.folders.absolute("Рабочий стол/Заметки.txt"), str(DESK / "Заметки.txt"))
        recent = self.client.get("/api/files/recent", headers=KEY, params={"days": 1}).json()["items"]
        self.assertIn(("Архив.zip", -1, "Архив.zip"), [(i["name"], i["root"], i["path"]) for i in recent])

    def test_pdf_to_phone_original_bytes_and_history(self):
        link = self.client.post("/api/browse/link", headers=KEY, json={"root": -1, "path": "Конспект анатомия.pdf"})
        card = link.json()
        self.assertEqual((card["name"], card["kind"], card["source"]), ("Конспект анатомия.pdf", "pdf", "pc"))
        history = self.client.get("/api/files/transfers", headers=KEY).json()["items"]
        self.assertEqual((history[0]["direction"], history[0]["status"]), ("to_phone", "ready"))
        body = self.client.get(f"/api/files/{card['id']}", headers=KEY)
        self.assertEqual(body.content, b"%PDF-1.4 test" + b"0" * 100)
        self.assertEqual(self.client.get("/api/files/transfers", headers=KEY).json()["items"][0]["status"],
                         "downloading")  # не «готово», пока телефон сам не сообщит
        self.client.post(f"/api/files/transfers/{card['transfer']}/status", headers=KEY, json={"status": "done"})
        self.assertEqual(self.client.get("/api/files/transfers", headers=KEY).json()["items"][0]["status"], "done")

    def test_reading_office_formats(self):
        import zipfile
        with zipfile.ZipFile(DESK / "Слайды.pptx", "w") as archive:
            archive.writestr("ppt/slides/slide1.xml", '<p:sld xmlns:p="p" xmlns:a="a"><a:t>Анатомия сердца</a:t></p:sld>')
        self.assertIn("Анатомия сердца", PC.files.read_file(str(DESK / "Слайды.pptx")))


class UploadTests(unittest.TestCase):
    """Телефон -> ПК: части, проверка размера и SHA-256, без замены, отмена, продолжение."""

    def setUp(self):
        clean()
        PROFILE.store.set_pref("receive_folder", "")
        self.client = TestClient(main.app)

    def send(self, name, data, parts=2, **extra):
        start = self.client.post("/api/files/upload", headers=KEY, json={"name": name, "size": len(data), **extra})
        self.assertEqual(start.status_code, 200, start.text)
        upload = start.json()["upload"]
        step = max(1, len(data) // parts + 1)
        for offset in range(0, len(data), step):
            r = self.client.put(f"/api/files/upload/{upload}", headers=KEY, params={"offset": offset},
                                content=data[offset:offset + step])
            self.assertEqual(r.status_code, 200, r.text)
        done = self.client.post(f"/api/files/upload/{upload}/finish", headers=KEY,
                                json={"sha256": hashlib.sha256(data).hexdigest()})
        self.assertEqual(done.status_code, 200, done.text)
        return done.json()

    def test_zip_and_photo_land_on_desktop_unchanged(self):
        archive, photo = os.urandom(300_000), b"\xff\xd8\xff\xe0" + os.urandom(5000)
        done = self.send("Архив.zip", archive, parts=3)
        self.assertEqual((DESK / "Архив.zip").read_bytes(), archive)
        self.assertEqual(done["message"], "Файл сохранён на рабочем столе компьютера: Архив.zip — 293 КБ")
        self.send("IMG_0001.jpg", photo)
        self.assertEqual((DESK / "IMG_0001.jpg").read_bytes(), photo)
        self.assertFalse([p for p in DESK.iterdir() if p.name.startswith(".jarvis-")])  # временных не осталось

    def test_same_name_is_not_overwritten(self):
        (DESK / "Документ.pdf").write_bytes(b"old")
        self.send("Документ.pdf", b"new1")
        self.send("Документ.pdf", b"new2")
        self.assertEqual([(DESK / n).read_bytes() for n in ("Документ.pdf", "Документ (1).pdf", "Документ (2).pdf")],
                         [b"old", b"new1", b"new2"])

    def test_cancel_and_resume(self):
        data = os.urandom(10_000)
        upload = self.client.post("/api/files/upload", headers=KEY, json={"name": "a.bin", "size": len(data)}).json()
        self.client.put(f"/api/files/upload/{upload['upload']}", headers=KEY, params={"offset": 0},
                        content=data[:4000])
        self.assertEqual(self.client.post(f"/api/files/upload/{upload['upload']}/finish", headers=KEY,
                                          json={}).status_code, 400)  # не всё получено — не сохраняется
        status = self.client.get(f"/api/files/upload/{upload['upload']}", headers=KEY).json()
        self.assertEqual(status["received"], 4000)  # после обрыва — с этого места
        self.assertEqual(self.client.put(f"/api/files/upload/{upload['upload']}", headers=KEY, params={"offset": 10},
                                         content=b"x").status_code, 400)
        self.client.delete(f"/api/files/upload/{upload['upload']}", headers=KEY)
        self.assertEqual(sorted(p.name for p in DESK.iterdir()), ["Личные документы", "Проект"])
        history = self.client.get("/api/files/transfers", headers=KEY).json()["items"]
        self.assertEqual(history[0]["status"], "cancelled")

    def test_bad_names_size_and_hash(self):
        self.assertEqual(clean_name("../../Windows/evil.txt"), "evil.txt")
        self.assertEqual(clean_name("C:\\a\\b:c?.pdf"), "b_c_.pdf")
        self.assertEqual(clean_name("con.txt"), "_con.txt")
        for name in ("run.bat", "a.ps1", "ярлык.lnk"):
            self.assertEqual(self.client.post("/api/files/upload", headers=KEY,
                                              json={"name": name, "size": 1}).status_code, 400, name)
        with patch.object(PC.files, "_max_send", 10):
            self.assertEqual(self.client.post("/api/files/upload", headers=KEY,
                                              json={"name": "big.bin", "size": 11}).status_code, 400)
        upload = self.client.post("/api/files/upload", headers=KEY, json={"name": "a.txt", "size": 3}).json()
        self.client.put(f"/api/files/upload/{upload['upload']}", headers=KEY, content=b"abc")
        bad = self.client.post(f"/api/files/upload/{upload['upload']}/finish", headers=KEY, json={"sha256": "0" * 64})
        self.assertEqual(bad.status_code, 400)
        self.assertFalse((DESK / "a.txt").exists())
        self.assertEqual(self.client.post("/api/files/upload", json={"name": "a", "size": 1}).status_code, 401)

    def test_destination_folder_and_preference(self):
        self.send("в папку.txt", b"1", root=0, path="")
        self.assertTrue((ALLOWED / "в папку.txt").exists())
        self.assertEqual(self.client.put("/api/files/settings", headers=KEY,
                                         json={"receive_folder": str(OUTSIDE)}).status_code, 400)  # вне разрешённого
        self.client.put("/api/files/settings", headers=KEY, json={"receive_folder": str(ALLOWED)})
        self.send("по умолчанию.txt", b"2")
        self.assertTrue((ALLOWED / "по умолчанию.txt").exists())
        PROFILE.store.set_pref("receive_folder", "")

    def test_open_last_received_and_tool(self):
        self.send("Фото.jpg", b"\xff\xd8photo")
        found = PC.hub.received_files()
        self.assertEqual(found["files"][0]["name"], "Фото.jpg")
        self.assertEqual(found["files"][0]["folder"], "рабочий стол")
        transfer = found["files"][0]["transfer"]
        with patch("os.startfile", create=True) as startfile:
            self.assertEqual(self.client.post(f"/api/files/transfers/{transfer}/open", headers=KEY).status_code, 400)
            r = local_client().post(f"/api/files/transfers/{transfer}/open", headers=KEY)
            self.assertEqual(r.status_code, 200, r.text)
            startfile.assert_called_once_with(str(DESK / "Фото.jpg"))
        (DESK / "Фото.jpg").unlink()
        self.assertIn("missing", PC.hub.received_files()["files"][0])  # перемещён — путь не угадывается
        recent = self.client.get("/api/files/received", headers=KEY).json()["items"]
        self.assertEqual(recent[0]["saved_name"], "Фото.jpg")


class VoiceAndCardsTests(unittest.TestCase):
    def setUp(self):
        clean()
        (DESK / "Презентация.pptx").write_bytes(b"PK pptx")
        self.client = TestClient(main.app)

    def test_voice_send_gives_card_in_history(self):
        replies = [reply('{"transcript":"скинь мне презентацию"}'),
                   reply(call=("send_file", {"path": "Рабочий стол/Презентация.pptx"})), reply("Отправил карточкой.")]
        with patch.object(S.gemini.client.aio.models, "generate_content", new=AsyncMock(side_effect=replies)):
            r = self.client.post("/api/voice", headers=KEY, data={"session_id": "voice-hub"},
                                 files={"audio": ("a.wav", b"RIFF" + b"0" * 2000, "audio/wav")})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertNotIn("confirm", data)
        self.assertEqual(data["files"][0]["name"], "Презентация.pptx")
        state = self.client.get("/api/state", headers=KEY, params={"chat": "voice-hub"}).json()
        self.assertEqual(state["messages"][-1]["files"][0]["name"], "Презентация.pptx")  # и на другом устройстве
        self.assertEqual(self.client.get(f"/api/files/{data['files'][0]['id']}", headers=KEY).content, b"PK pptx")


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        for alias in PROFILE.store.aliases():
            PROFILE.store.remove_alias(alias["alias"])
        PROFILE.store.set_pref("browser", "")

    def policy(self, tool, args, said, tainted=False):
        return Policy.reason(AGENT.tools[tool], args, Trust(tainted=tainted), Command(said))

    def test_browser_preference_and_correction(self):
        self.assertEqual(PC.catalog.lookup("браузер")[0], "edge")  # без предпочтения — первый браузер из config.json
        PROFILE.set_preference("browser", "edge")
        self.assertEqual(PC.catalog.lookup("браузер")[0], "edge")
        PROFILE.set_preference("browser", "chrome")  # исправление: новое значение заменяет прежнее
        self.assertEqual(PC.catalog.lookup("браузер")[0], "chrome")
        self.assertEqual(PC.catalog.lookup("edge")[0], "edge")  # явно названная программа важнее предпочтения
        self.assertIn("браузер", PC.catalog.titles("chrome"))
        with patch("subprocess.Popen") as popen, patch.object(PC.apps, "show_browser", return_value="ок"), \
                patch("assistant.tools.web.check_public_name"):
            PC.apps.open_url("https://example.com")
        self.assertIn("chrome.exe", popen.call_args[0][0][0])

    def test_alias_opens_allowed_app_only(self):
        PROFILE.set_alias("работа", "app", "vs code")
        self.assertEqual(PC.catalog.lookup("работа")[0], "vs code")
        self.assertIn("работа", PC.catalog.titles("vs code"))
        PROFILE.set_alias("взлом", "app", "cmd")
        self.assertIsNone(PC.catalog.lookup("взлом"))  # алиас не разрешает новых программ

    def test_saving_rules_needs_users_own_words(self):
        args = {"alias": "телега", "kind": "app", "target": "телеграм"}
        self.assertEqual(self.policy("set_alias", args, "когда я говорю телега, открывай телеграм"), "")
        self.assertEqual(self.policy("set_alias", args, "открой телеграм"), "not_ordered")
        self.assertEqual(self.policy("set_alias", {**args, "alias": "почта"}, "когда я говорю телега, открывай"),
                         "not_said")
        self.assertEqual(self.policy("set_preference", {"key": "browser", "value": "chrome"},
                                     "по умолчанию открывай сайты в chrome"), "")
        self.assertEqual(self.policy("set_preference", {"key": "browser", "value": "chrome"}, "открой chrome"),
                         "not_ordered")  # разовая поправка — не постоянное правило

    def test_project_context_and_same_note_everywhere(self):
        PROFILE.save_project("Джарвис", description="голосовой ассистент", repo="jarvis-server", stage="File Hub")
        PROFILE.set_alias("телега", "app", "телеграм")
        note, revealed = PROFILE.note("продолжим работу над джарвисом")
        self.assertIn("jarvis-server", note)
        self.assertTrue(revealed)
        self.assertNotIn("телега", note)  # не названный алиас в обычный запрос не идёт
        live, _ = PROFILE.note("")  # Live: реплики ещё нет — все алиасы, проекты только списком
        self.assertIn("«телега»", live)
        self.assertNotIn("jarvis-server", live)
        self.assertIn("Джарвис", PROFILE.get_project("джарвис")["name"])
        self.assertFalse(PROFILE.get_project("неизвестный")["found"])

    def test_profile_api_and_quick_actions(self):
        client = TestClient(main.app)
        quick = client.post("/api/profile/quick", headers=KEY,
                            json={"label": "Телеграм", "action": "app", "target": "телеграм"}).json()
        second = client.post("/api/profile/quick", headers=KEY,
                             json={"label": "На ПК", "action": "send_to_pc"}).json()
        client.put("/api/profile/quick/order", headers=KEY, json={"ids": [second["id"], quick["id"]]})
        profile = client.get("/api/profile", headers=KEY).json()
        self.assertEqual([q["label"] for q in profile["quick"]], ["На ПК", "Телеграм"])
        self.assertEqual(client.post(f"/api/profile/quick/{second['id']}/run", headers=KEY).json(),
                         {"screen": "send_to_pc"})
        with patch.object(AGENT, "execute", new=AsyncMock(return_value="Открыт")) as execute:
            client.post(f"/api/profile/quick/{quick['id']}/run", headers=KEY)
        execute.assert_awaited_once_with("open_app", {"name": "телеграм"})
        client.put(f"/api/profile/quick/{quick['id']}", headers=KEY, json={"label": "Телега"})
        client.delete(f"/api/profile/quick/{second['id']}", headers=KEY)
        self.assertEqual([q["label"] for q in client.get("/api/profile", headers=KEY).json()["quick"]], ["Телега"])
        self.assertEqual(client.put("/api/profile/prefs", headers=KEY,
                                    json={"key": "answer_style", "value": "громко"}).status_code, 400)

    def test_habits_only_suggest(self):
        PROFILE.store.forget_usage()
        for _ in range(5):
            PROFILE.counted("open_app", {"name": "Блокнот"})
        suggestions = PROFILE.suggestions()
        self.assertEqual((suggestions[0]["action"], suggestions[0]["target"]), ("app", "блокнот"))
        self.assertFalse([q for q in PROFILE.store.quick() if q["target"] == "блокнот"])  # само не добавляется


if __name__ == "__main__":
    unittest.main()
