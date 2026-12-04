"""Проверка Research & Studio с НАСТОЯЩИМ Gemini. Тратит квоту (около 25–45 запросов): запускать только сознательно.

    .venv\\Scripts\\python smoke_studio.py --yes

Ключ Gemini берётся из .env обычным способом и нигде не печатается. Всё остальное подменено: временные база, права и
папка (файлы создаются в ней и удаляются в конце). Поиск, страницы и научные базы отвечают выдуманными данными —
сеть, кроме Gemini, не трогается; на ПК ничего не открывается. В конце — таблица: что ждали и что вышло."""

import atexit
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

if "--yes" not in sys.argv:
    sys.exit("Тратит квоту Gemini. Запуск: python smoke_studio.py --yes [--only 1,4,5]")
ONLY = set(sys.argv[sys.argv.index("--only") + 1].split(",")) if "--only" in sys.argv else {"1", "2", "3", "4", "5"}
sys.stdout.reconfigure(encoding="utf-8")

# Не в TEMP: он внутри AppData, а AppData для изменений закрыта.
TMP = Path(tempfile.mkdtemp(dir=Path.home(), prefix="jarvis-smoke-studio-")).resolve()
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
(TMP / "allowed").mkdir()
(TMP / "config.json").write_text(json.dumps({"folders": [str(TMP / "allowed")], "apps": {}}), encoding="utf-8")
os.environ.update(TUNNEL="0", API_ACCESS_KEY="s" * 32, SEMANTIC_MODEL="off", HISTORY_SUMMARY="0",
                  ASSISTANT_DESKTOP="off", ASSISTANT_CONFIG=str(TMP / "config.json"), ASSISTANT_DB=str(TMP / "data.db"),
                  ASSISTANT_PERMISSIONS=str(TMP / "permissions.json"))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from assistant.core import research as research_mode  # noqa: E402

KEY = {"X-API-Key": "s" * 32}
S = main.container
PAGES = {
    "https://example.org/sleep-review": ("Обзор: сон и память", "Обзор 40 исследований: после ночного сна участники "
                                         "вспоминали на 20–40% больше заученного, чем после дня бодрствования. "
                                         "Особенно важен медленный сон для закрепления фактов."),
    "https://example.org/students": ("Недосып у студентов", "Опрос 2 000 студентов: те, кто спал меньше 6 часов, "
                                     "в среднем получали оценки на 0,3 балла ниже. Связь не доказывает причину."),
    "https://example.org/blog": ("Блог о продуктивности", "Автор считает, что сон по 4 часа не вредит — без данных."),
}


def search(query, news=False, period=""):
    return [{"title": title, "url": url, "text": text[:120]} for url, (title, text) in PAGES.items()]


def read_page(url):
    title, text = PAGES.get(url.split("?")[0], ("Страница", ""))
    return {"title": title, "text": text * 3}


def scholar(query):
    return [{"title": "Sleep and memory consolidation", "url": "https://doi.org/10.0000/synthetic", "doi":
             "10.0000/synthetic", "author": "Synthetic A.", "date": "2021", "kind": "scholarly",
             "abstract": "Synthetic abstract: sleep supports memory consolidation in adults (meta-analysis)."}]


calls = {"n": 0}


def wait(client, task_id, statuses, timeout=420):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}", headers=KEY).json()
        if task["status"] in statuses:
            return task
        time.sleep(2)
    return client.get(f"/api/tasks/{task_id}", headers=KEY).json()


def main_check() -> None:
    real = S.gemini.client.aio.models.generate_content

    async def counted(**kwargs):
        calls["n"] += 1
        return await real(**kwargs)

    rows = []
    fake_search = {k: scholar for k in research_mode.SEARCHERS}
    with patch.object(S.gemini.client.aio.models, "generate_content", new=counted),             patch("assistant.tools.web.web_search", side_effect=search),             patch("assistant.tools.web.read_page", side_effect=read_page),             patch.dict(research_mode.SEARCHERS, fake_search),             patch("os.startfile", create=True), TestClient(main.app) as client:
        S.permissions.update({"files": True, "browser": True, "apps": False, "power": False})

        def say(text, chat):
            before = calls["n"]
            r = client.post("/api/chat", headers=KEY, json={"message": text, "session_id": chat})
            answer = r.json() if r.status_code == 200 else {"reply_text": f"HTTP {r.status_code}: {r.text[:200]}"}
            return answer, calls["n"] - before

        def row(name, expected, got, ok):
            rows.append((name, expected, got, "OK" if ok else "ПРОВЕРИТЬ"))

        def made(answer):
            return [f"{c['format']}:{c['count_text'] or c['count']}:{'проверен' if c['checked'] else 'НЕ проверен'}"
                    for c in answer.get("studio", [])]

        def reply(answer):
            return answer.get("reply_text", "")[:150]

        if "1" in ONLY:
            answer, used = say("Сделай презентацию из 6 слайдов о солнечной системе для школьного урока, стиль "
                               "JARVIS.", "p1")
            cards = answer.get("studio", [])
            row("1. презентация", "pptx без кнопки, проверен", f"{made(answer)}, confirm="
                f"{bool(answer.get('confirm'))}, запросов {used}; ответ: {reply(answer)}",
                any(c["format"] == "pptx" and c["checked"] for c in cards) and not answer.get("confirm"))

        if "2" in ONLY:
            answer, used = say("Сделай таблицу Excel бюджета на месяц: еда 20000, транспорт 5000, жильё 30000, "
                               "развлечения 7000 — с итогом и долей каждой статьи.", "p2")
            cards = answer.get("studio", [])
            sheets = json.dumps(S.studio.store.get(cards[0]["id"])["spec"].get("sheets", []), ensure_ascii=False)                 if cards else ""
            row("2. таблица", "xlsx с формулами", f"{made(answer)}, формулы={'=' in sheets}, запросов {used}",
                any(c["format"] == "xlsx" for c in cards) and "=" in sheets)

        if ONLY & {"3", "4"}:
            answer, used = say("Оформи короткий реферат о пользе сна в Word и отправь мне.", "p3")
            row("3. Word и отправка", "docx + карточка «Скачать»", f"{made(answer)}, файлов к скачиванию "
                f"{len(answer.get('files', []))}, запросов {used}",
                any(c["format"] == "docx" for c in answer.get("studio", [])) and bool(answer.get("files")))
            if "4" in ONLY and answer.get("studio"):
                material = answer["studio"][0]["id"]
                answer, used = say("Добавь в этот реферат раздел «Советы для студентов» из трёх пунктов.", "p3")
                item = S.studio.store.get(material)
                row("4. правка", "новая версия того же материала", f"версия {item['version']}, карточек "
                    f"{made(answer)}, запросов {used}; ответ: {reply(answer)}", item["version"] >= 2)

        if "5" in ONLY:
            before = calls["n"]
            started = client.post("/api/research", headers=KEY, json={
                "topic": "Как сон влияет на память студентов", "depth": "quick", "output": "pptx"}).json()
            task = wait(client, started["task"]["id"], {"completed", "partial", "failed", "waiting_input",
                                                        "waiting_confirmation", "cancelled", "interrupted"})
            r = task.get("research", {})
            report = S.studio.store.get(r["report"]) if r.get("report") else None
            text = Path(report["path"]).read_text(encoding="utf-8") if report else ""
            decks = [m for m in r.get("materials", []) if (S.studio.store.get(m) or {}).get("format") == "pptx"]
            row("5. исследование quick → pptx", "completed, отчёт со ссылками [n], презентация",
                f"{task['status']} ({task.get('reason', '')[:100]}), найдено {r.get('found')}, изучено "
                f"{r.get('read')}, отчёт={bool(report)}, ссылки={'[' in text}, pptx={len(decks)}, запросов "
                f"{calls['n'] - before}", task["status"] in ("completed", "partial") and bool(report) and "[" in text)
            if report:
                print("---- отчёт (начало) ----\n" + text[:1800] + "\n----")

    width = max(len(r[0]) for r in rows)
    for name, expected, got, mark in rows:
        print(f"{name:<{width}}  [{mark}]  ждали: {expected}; вышло: {got}")
    print(f"Всего запросов к Gemini: {calls['n']}")


if __name__ == "__main__":
    main_check()
