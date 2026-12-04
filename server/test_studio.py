"""JARVIS Research & Studio: настоящие файлы (DOCX, PPTX, XLSX, PDF, CSV, MD), карточки, версии, экспорт, открытие,
исследование задачей (поиск, чтение, заметки, отчёт, уведомление), отмена. Данные синтетические; Gemini, поиск и
страницы подменены — квоту, сеть и настоящие папки тест не трогает. Запуск: python test_studio.py"""

import atexit
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

# Не в TEMP: он внутри AppData, а AppData для изменений закрыта.
HOME = Path(tempfile.mkdtemp(dir=Path.home(), prefix="jarvis-studio-test-")).resolve()
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
ALLOWED = HOME / "allowed"
ALLOWED.mkdir()
(HOME / "config.json").write_text(json.dumps({"folders": [str(ALLOWED)], "apps": {
    "блокнот": {"command": "notepad.exe", "process": "notepad.exe"}}}), encoding="utf-8")
os.environ.update(GEMINI_API_KEY="fake", TUNNEL="0", API_ACCESS_KEY="k" * 32, SEMANTIC_MODEL="off",
                  ASSISTANT_DESKTOP="off", ASSISTANT_CONFIG=str(HOME / "config.json"),
                  ASSISTANT_DB=str(HOME / "data.db"), ASSISTANT_PERMISSIONS=str(HOME / "permissions.json"))

from docx import Document
from fastapi.testclient import TestClient
from google.genai import types
from openpyxl import load_workbook
from pptx import Presentation
from pypdf import PdfReader

import main
from assistant.core import research as research_mode
from assistant.errors import ToolError
from assistant.studio.spec import normalize

KEY = {"X-API-Key": "k" * 32}
S = main.container
STUDIO, TASKS, CHATS = S.studio, S.tasks, S.chats
FOLDER = ALLOWED / "Jarvis Studio"


def reply(*calls, text=None):
    parts = [types.Part(function_call=types.FunctionCall(name=name, args=args)) for name, args in calls]
    if text is not None:
        parts.append(types.Part(text=text))
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model",
                                                                                         parts=parts))])


class Model:
    def __init__(self, *replies):
        self.replies, self.calls, self.requests = list(replies), [], []

    async def __call__(self, **kwargs):
        config = kwargs["config"]
        self.calls.append([d.name for tool in config.tools or () for d in tool.function_declarations or ()])
        self.requests.append(str(kwargs.get("contents")))
        return self.replies.pop(0) if self.replies else reply(text="Готово.")


DECK = {"format": "pptx", "title": "Солнечная система", "subtitle": "Обзор для урока", "style": "jarvis", "slides": [
    {"layout": "section", "title": "Планеты"},
    {"title": "Внутренние планеты", "bullets": ["Меркурий", "Венера", "Земля", "Марс"], "notes": "Рассказать о них."},
    {"layout": "two_column", "title": "Сравнение", "left": {"title": "Земная группа", "bullets": ["твёрдые"]},
     "right": {"title": "Газовые гиганты", "bullets": ["большие", "много спутников"]}},
    {"title": "Факты", "items": [{"title": "8", "text": "планет"}, {"title": "1", "text": "звезда"},
                                 {"title": "4,6", "text": "млрд лет"}]},
    {"title": "История", "events": [{"date": "1610", "title": "Галилей"}, {"date": "1781", "title": "Уран"},
                                    {"date": "1846", "title": "Нептун"}]},
    {"title": "Радиусы", "table": {"columns": ["Планета", "Радиус, км"],
                                    "rows": [["Меркурий", "2440"], ["Земля", "6371"], ["Юпитер", "69911"]]}},
    {"title": "Радиус, км", "chart": {"type": "column", "categories": ["Меркурий", "Земля", "Юпитер"],
                                      "series": [{"name": "Радиус", "values": [2440, 6371, 69911]}],
                                      "y_title": "км"}},
    {"title": "Как образовалась", "diagram": {"kind": "flow", "items": [{"title": "Облако"}, {"title": "Диск"},
                                                                        {"title": "Планеты"}]}},
    {"layout": "quote", "quote": "Земля — колыбель человечества.", "author": "К. Циолковский"},
    {"layout": "summary", "title": "Итоги", "bullets": ["8 планет", "Юпитер крупнее всех"]},
    {"layout": "closing", "title": "Спасибо!"}]}
DOC = {"format": "docx", "template": "essay", "title": "Реферат о сне", "author": "Студент", "toc": True,
       "title_page": True, "blocks": [
           {"type": "heading", "text": "Введение"}, {"type": "paragraph", "text": "Сон важен для **памяти** [1]."},
           {"type": "bullets", "items": ["фаза быстрого сна", "фаза медленного сна"]},
           {"type": "table", "columns": ["Возраст", "Часов"], "rows": [["18–25", "7–9"], ["65+", "7–8"]],
            "caption": "Рекомендации"},
           {"type": "chart", "chart": {"type": "bar", "categories": ["A", "B"],
                                       "series": [{"name": "Часы", "values": [7, 8]}]}, "caption": "Сон"},
           {"type": "heading", "text": "Заключение"}, {"type": "paragraph", "text": "Высыпайтесь."}],
       "references": [{"title": "Sleep and memory", "url": "https://example.org/sleep", "date": "2020"}]}
SHEET = {"format": "xlsx", "title": "Бюджет", "sheets": [{"name": "Месяц", "columns": [
    {"title": "Статья"}, {"title": "План", "type": "money"}, {"title": "Факт", "type": "money"},
    {"title": "Разница", "type": "money", "formula": "=C{row}-B{row}"}, {"title": "Доля", "type": "percent"}],
    "rows": [["Еда", "20000", "21500", "", "0.4"], ["Транспорт", "5000", "4200", "", "0.1"]],
    "totals": {"columns": ["План", "Факт", "Разница"]}, "conditional": [{"column": "Разница", "rule": "negative_red"}],
    "chart": {"type": "column", "categories_column": "Статья", "value_columns": ["План", "Факт"]}}]}


def clean():
    for item in ALLOWED.iterdir():
        shutil.rmtree(item) if item.is_dir() else item.unlink()


class BuildTests(unittest.TestCase):
    """Файлы собираются из структуры и открываются своими библиотеками."""

    def setUp(self):
        clean()
        S.permissions.update({"files": True, "apps": True, "browser": True})

    def test_presentation(self):
        result = STUDIO.create_tool(**DECK)
        path = Path(STUDIO.store.get(result["material"])["path"])
        self.assertEqual(path.parent, FOLDER)
        deck = Presentation(str(path))
        self.assertEqual(len(deck.slides), 12)  # титульный + 11
        self.assertAlmostEqual(deck.slide_width / deck.slide_height, 16 / 9, places=3)
        self.assertIn("Рассказать", deck.slides[2].notes_slide.notes_text_frame.text)
        self.assertTrue(any(shape.has_chart for slide in deck.slides for shape in slide.shapes))
        self.assertEqual(result["checked"], "файл открывается, структура проверена", result.get("notes"))
        self.assertNotIn(str(HOME), json.dumps(result, ensure_ascii=False))  # пути наружу нет

    def test_document_with_title_page_table_and_references(self):
        result = STUDIO.create_tool(**DOC)
        doc = Document(STUDIO.store.get(result["material"])["path"])
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("Реферат о сне", text)
        self.assertIn("Sleep and memory", text)
        self.assertEqual(len(doc.tables), 1)
        self.assertEqual(doc.tables[0].cell(1, 0).text, "18–25")
        self.assertEqual(len(doc.inline_shapes), 1)  # график — картинкой
        self.assertEqual(doc.sections[0].page_width.mm.__round__(), 210)  # A4

    def test_spreadsheet_formulas_not_claimed_verified(self):
        result = STUDIO.create_tool(**SHEET)
        self.assertIn("пересчитает", result["formulas"])
        book = load_workbook(STUDIO.store.get(result["material"])["path"])
        sheet = book["Месяц"]
        cells = [c.value for row in sheet.iter_rows() for c in row]
        self.assertIn("=C3-B3", cells)
        self.assertTrue(any(isinstance(v, str) and v.startswith("=SUM(") for v in cells))
        self.assertTrue(sheet.freeze_panes)
        self.assertEqual(len(sheet._charts), 1)

    def test_pdf_cyrillic_multipage(self):
        blocks = [{"type": "paragraph", "text": f"Абзац номер {n}. " + "Съешь же ещё этих мягких булок. " * 12}
                  for n in range(40)]
        result = STUDIO.create_tool(format="pdf", title="Длинный отчёт", blocks=blocks)
        reader = PdfReader(STUDIO.store.get(result["material"])["path"])
        self.assertGreater(len(reader.pages), 2)
        self.assertIn("булок", reader.pages[1].extract_text())

    def test_csv_and_markdown(self):
        csv = STUDIO.create_tool(format="csv", title="Список", sheets=[{"columns": ["Имя", "Сумма"],
                                                                         "rows": [["=1+2", "-x"]]}])
        data = Path(STUDIO.store.get(csv["material"])["path"]).read_text(encoding="utf-8-sig")
        self.assertIn("'=1+2", data)  # формула из данных не исполнится в Excel
        self.assertIn("'-x", data)
        md = STUDIO.create_tool(format="md", title="Заметка", blocks=[{"type": "paragraph", "text": "Текст"}])
        self.assertTrue(Path(STUDIO.store.get(md["material"])["path"]).read_text(encoding="utf-8")
                        .startswith("# Заметка"))

    def test_refusals(self):
        with self.assertRaises(ToolError):  # внешние вызовы в формулах запрещены
            normalize({"format": "xlsx", "title": "x", "sheets": [{"columns": ["a"], "rows": [
                ['=WEBSERVICE("http://x")']]}]})
        with self.assertRaises(ToolError):  # график без чисел не рисуется
            STUDIO.create_tool(format="docx", title="x", blocks=[{"type": "chart", "chart": {
                "categories": ["a"], "series": [{"name": "s", "values": []}]}}])

    def test_no_overwrite_versions_and_export(self):
        first = STUDIO.create_tool(**DOC)
        second = STUDIO.create_tool(**DOC)  # то же название — новое имя
        p1, p2 = (Path(STUDIO.store.get(r["material"])["path"]) for r in (first, second))
        self.assertNotEqual(p1, p2)
        before = p1.read_bytes()
        updated = STUDIO.update_tool(first["material"], note="другое заключение",
                                     **{**DOC, "title": "Реферат о сне"})
        self.assertEqual(updated["version"], 2)
        self.assertEqual(p1.read_bytes(), before)  # прежняя версия цела
        self.assertIn("(v2)", Path(STUDIO.store.get(first["material"])["path"]).name)
        self.assertEqual(len(STUDIO.store.versions(first["material"])), 2)
        again = STUDIO.create_tool(**DOC, material=first["material"], note="через create_material")
        self.assertEqual((again["material"], again["version"]), (first["material"], 3))  # правка, не новый материал
        pdf = STUDIO.export(first["material"], "pdf")
        self.assertEqual(pdf["format"], "pdf")
        deck = STUDIO.export(first["material"], "pptx")
        self.assertGreaterEqual(len(Presentation(STUDIO.store.get(deck["material"])["path"]).slides), 3)

    def test_edit_user_docx_as_copy(self):
        source = ALLOWED / "Договор.docx"
        doc = Document()
        doc.add_paragraph("Срок: 10 дней.")
        doc.save(source)
        before = source.read_bytes()
        result = STUDIO.edit_docx("Договор.docx", [{"find": "10 дней", "replace": "14 дней"}])
        self.assertEqual(result["replaced"], 1)
        self.assertEqual(source.read_bytes(), before)
        copy = Document(STUDIO.store.get(result["material"])["path"])
        self.assertIn("14 дней", copy.paragraphs[0].text)


class ApiTests(unittest.TestCase):
    def setUp(self):
        clean()
        S.permissions.update({"files": True, "apps": True, "browser": True})
        self.client = TestClient(main.app)

    def test_chat_make_presentation_and_send(self):
        model = Model(reply(("create_material", {**DECK, "send": True})), reply(text="Готово, отправил."))
        with patch.object(S.gemini.client.aio.models, "generate_content", new=model):
            answer = self.client.post("/api/chat", headers=KEY, json={
                "message": "Сделай презентацию о солнечной системе и отправь мне", "session_id": "st"}).json()
        self.assertNotIn("confirm", answer)  # обычное создание по просьбе — без кнопки
        card = answer["studio"][0]
        self.assertEqual((card["format"], card["count"]), ("pptx", 12))
        self.assertNotIn("path", card)
        self.assertEqual(answer["files"][0]["name"], card["name"])  # «Скачать» на телефон
        history = self.client.get("/api/state", headers=KEY, params={"chat": "st"}).json()
        self.assertEqual(history["messages"][-1]["studio"][0]["id"], card["id"])
        data = self.client.get(f"/api/files/{answer['files'][0]['id']}", headers=KEY).content
        self.assertEqual(data[:2], b"PK")

    def test_list_view_link_export_hide(self):
        made = STUDIO.create_tool(**DOC)["material"]
        listed = self.client.get("/api/studio", headers=KEY).json()
        self.assertEqual(listed["materials"][0]["id"], made)
        self.assertEqual(listed["folder"], "Jarvis Studio")
        view = self.client.get(f"/api/studio/{made}", headers=KEY).json()
        self.assertEqual(view["versions"][0]["version"], 1)
        link = self.client.post(f"/api/studio/{made}/link", headers=KEY).json()
        self.assertEqual(self.client.get(f"/api/files/{link['id']}", headers=KEY).content[:2], b"PK")
        exported = self.client.post(f"/api/studio/{made}/export", headers=KEY, json={"format": "pdf"}).json()
        self.assertEqual(exported["material"]["format"], "pdf")
        self.assertEqual(self.client.get(f"/api/studio/{made}/preview", headers=KEY).status_code, 400)
        self.assertEqual(self.client.delete(f"/api/studio/{made}", headers=KEY).status_code, 200)
        self.assertNotIn(made, [m["id"] for m in self.client.get("/api/studio", headers=KEY).json()["materials"]])
        self.assertTrue(Path(STUDIO.store.get(made)["path"]).exists())  # убран из списка, файл цел
        templates = self.client.get("/api/studio/templates", headers=KEY).json()
        self.assertEqual(len(templates["styles"]), 6)

    def test_open_only_on_this_pc(self):
        made = STUDIO.create_tool(**DOC)["material"]
        remote = TestClient(main.app, base_url="http://192.168.1.5:8000", client=("192.168.1.5", 5000))
        self.assertEqual(remote.post(f"/api/studio/{made}/open", headers=KEY).status_code, 400)
        local = TestClient(main.app, base_url="http://localhost:8000", client=("127.0.0.1", 5000))
        with patch("os.startfile", create=True) as start:
            self.assertEqual(local.post(f"/api/studio/{made}/open", headers=KEY).status_code, 200)
        start.assert_called_once()

    def test_settings_style_used(self):
        self.client.put("/api/studio/settings", headers=KEY, json={"style": "academic"})
        made = STUDIO.create_tool(format="pptx", title="Без стиля", slides=[{"title": "Один", "bullets": ["a"]}])
        self.assertEqual(STUDIO.store.get(made["material"])["spec"]["style"], "academic")
        self.client.put("/api/studio/settings", headers=KEY, json={"style": ""})
        remote = TestClient(main.app, base_url="http://192.168.1.5:8000", client=("192.168.1.5", 5000))
        self.assertEqual(remote.put("/api/studio/settings", headers=KEY, json={"folder": "C:/"}).status_code, 400)


SEARCH = [{"title": "Сон и память — обзор", "url": "https://example.org/sleep?utm_source=x", "text": "Сниппет"},
          {"title": "Сон и память — обзор", "url": "https://example.org/sleep", "text": "Дубль"},
          {"title": "Форум", "url": "https://reddit.com/r/sleep", "text": "мнение"}]


class ResearchTests(unittest.TestCase):
    def setUp(self):
        clean()
        for chat in CHATS.all_chats():
            CHATS.delete(chat["id"])
        S.permissions.update({"files": True, "apps": True, "browser": True})
        self.client = TestClient(main.app)
        self.client.__enter__()  # с исполнителем задач
        self.addCleanup(self.client.__exit__, None, None, None)

    def wait(self, task_id, *statuses):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            task = TASKS.store.get(task_id)
            if task["status"] in statuses:
                return task
            time.sleep(0.05)
        self.fail(f"статус {TASKS.store.get(task_id)['status']}")

    def test_research_to_report_and_presentation(self):
        plan = {"title": "Сон и память", "goal": "Как сон влияет на память", "criteria": ["отчёт"],
                "steps": [{"title": "Найти источники"}, {"title": "Изучить"}, {"title": "Отчёт"}]}
        report = {"title": "Сон и память", "summary": "Сон помогает памяти [1]. Выдуманный [9].",
                  "findings": ["Сон закрепляет память [1]"],
                  "sections": [{"heading": "Данные", "text": "По обзору [1]."}],
                  "limitations": ["Мало источников"]}
        model = Model(reply(("task_plan", plan)), reply(("research_search", {"query": "сон память"})),
                      reply(("research_report", report)),  # ничего не прочитано — отказ, ищи дальше
                      reply(("research_read", {"source": 1})),
                      reply(("research_note", {"source": 1, "facts": ["Сон закрепляет память"],
                                               "evidence": "moderate"})),
                      reply(("research_report", report)),
                      *[reply(("task_step", {"step": n, "status": "done", "result": "сделано"})) for n in (1, 2, 3)],
                      reply(("task_finish", {"outcome": "done", "summary": "Отчёт готов."})))
        with patch.object(S.gemini.client.aio.models, "generate_content", new=model), \
                patch("assistant.tools.web.web_search", return_value=[dict(r) for r in SEARCH]), \
                patch("assistant.tools.web.read_page", return_value={"title": "Обзор", "text": "Сон важен. " * 50}), \
                patch.dict(research_mode.DEPTHS["quick"], {"min_read": 1}):
            started = self.client.post("/api/research", headers=KEY, json={
                "topic": "Как сон влияет на память", "depth": "quick", "output": "pptx"}).json()
            task = self.wait(started["task"]["id"], "completed", "partial", "failed")
        self.assertEqual(task["status"], "completed", task["state"].get("reason"))
        research = task["state"]["research"]
        self.assertEqual(len(research["sources"]), 2)  # дубль по адресу без utm отброшен
        self.assertEqual(research["sources"][0]["read"], "full")
        self.assertEqual(research["sources"][1]["kind"], "forum")
        material = STUDIO.store.get(research["report"])
        text = Path(material["path"]).read_text(encoding="utf-8")
        self.assertIn("[1]", text)
        self.assertNotIn("[9]", text)  # ссылка на несуществующий источник убрана
        self.assertIn("example.org/sleep", text)
        self.assertNotIn("reddit", text)  # непрочитанный сниппет — не в списке литературы
        self.assertTrue(any("нужно хотя бы 1" in c for c in model.requests), "отчёт без чтения не отклонён")
        decks = [STUDIO.store.get(m)["format"] for m in research.get("materials", [])]
        self.assertIn("pptx", decks)  # презентация по итогам — без отдельного вызова модели
        view = self.client.get(f"/api/research/{task['id']}", headers=KEY).json()["research"]
        self.assertEqual((view["found"], view["read"], view["noted"]), (2, 1, 1))
        notes = S.proactive.notifications.page() if hasattr(S.proactive, "notifications") else []
        self.assertTrue(any("Исследование готово" in n["title"] for n in notes), notes)
        # Отчёт → презентация без модели; источники те же.
        deck = STUDIO.export(research["report"], "pptx")
        texts = [s.text_frame.text for slide in Presentation(STUDIO.store.get(deck["material"])["path"]).slides
                 for s in slide.shapes if s.has_text_frame]
        self.assertTrue(any("example.org/sleep" in t for t in texts))
        # Продолжение: прочитанное переходит, бюджет новый. Модель подменена до самой отмены.
        with patch.object(S.gemini.client.aio.models, "generate_content", new=Model(*[reply(text="…")] * 20)):
            more = self.client.post(f"/api/research/{task['id']}/continue", headers=KEY,
                                    json={"question": "А у подростков?"}).json()
            state = TASKS.store.get(more["task"]["id"])["state"]["research"]
            self.assertEqual((len(state["sources"]), state["searches"]), (1, 0))
            self.client.post(f"/api/tasks/{more['task']['id']}/cancel", headers=KEY)
            self.wait(more["task"]["id"], "cancelled", "partial", "failed", "completed")

    def test_research_tools_only_inside_research(self):
        model = Model(reply(text="Привет."))
        with patch.object(S.gemini.client.aio.models, "generate_content", new=model):
            self.client.post("/api/chat", headers=KEY, json={"message": "привет", "session_id": "r"})
        self.assertIn("start_research", model.calls[0])
        self.assertIn("create_material", model.calls[0])
        self.assertNotIn("research_search", model.calls[0])
        with self.assertRaises(ToolError):
            S.research.search("x")

    def test_cancel_research(self):
        async def slow(**kwargs):
            import asyncio
            await asyncio.sleep(5)
            return reply(text="поздно")

        with patch.object(S.gemini.client.aio.models, "generate_content", new=slow):
            started = self.client.post("/api/research", headers=KEY, json={"topic": "Тема"}).json()
            answer = self.client.post(f"/api/tasks/{started['task']['id']}/cancel", headers=KEY)
            self.assertEqual(answer.status_code, 200, answer.text)
            task = self.wait(started["task"]["id"], "cancelled")
        self.assertEqual(task["state"]["research"]["sources"], [])

    def test_depth_limits(self):
        self.assertEqual(research_mode.DEPTHS["quick"]["sources"], 8)
        self.assertEqual(research_mode.DEPTHS["detailed"]["sources"], 25)
        self.assertEqual(research_mode.DEPTHS["deep"]["sources"], 50)
        self.assertEqual(research_mode.depth_of("сделай глубокое исследование"), "deep")
        self.assertEqual(research_mode.normalize_url("https://Example.org/a?utm_source=x&b=1#top"),
                         "example.org/a?b=1")  # http и https, utm и якорь — один источник


if __name__ == "__main__":
    unittest.main()
