"""Проверка сложных задач с НАСТОЯЩИМ Gemini. Тратит квоту (около 30–50 запросов): запускать только сознательно.

    .venv\\Scripts\\python smoke_tasks.py

Ключ Gemini берётся из .env обычным способом и нигде не печатается. Всё остальное подменено: временная база, свои
права, никаких папок и программ пользователя. Инструменты поиска, страниц, файлов и отправки отвечают выдуманными
данными, сеть кроме Gemini не трогается, на ПК ничего не запускается. В конце — таблица: что ждали и что вышло."""

import json
import os
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

TMP = Path(tempfile.mkdtemp()).resolve()
(TMP / "config.json").write_text(json.dumps({"folders": [], "apps": {}}), encoding="utf-8")
os.environ.update(TUNNEL="0", API_ACCESS_KEY="s" * 32, SEMANTIC_MODEL="off", HISTORY_SUMMARY="0",
                  ASSISTANT_DESKTOP="off", ASSISTANT_CONFIG=str(TMP / "config.json"), ASSISTANT_DB=str(TMP / "data.db"),
                  ASSISTANT_PERMISSIONS=str(TMP / "permissions.json"))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

KEY = {"X-API-Key": "s" * 32}
S = main.container
REPORT = "C:/Отчёты/продажи-март.txt"
PRICES = {"альфа": "Ноутбук Альфа 14 — 54 990 ₽", "бета": "Ноутбук Бета 15 — 61 500 ₽"}


def search(query, news=False, period=""):
    found = [{"title": text, "url": f"https://example.com/{name}", "snippet": text}
             for name, text in PRICES.items() if name in query.lower()]
    return found or [{"title": "Продажи в марте выросли на 7%", "url": "https://example.com/sales", "snippet": "7%"}]


SYNTHETIC = {
    "web_search": search,
    "read_page": lambda url: {"title": "Синтетическая страница", "text": "Продажи в марте выросли на 7%."},
    "find_files": lambda query: [REPORT] if "отчёт" in query.lower() or "отчет" in query.lower() else [],
    "send_file": lambda path: {"id": "smoke", "name": Path(path).name, "size": 10},
}
calls = {"n": 0}


def wait(client, task_id, statuses, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}", headers=KEY).json()
        if task["status"] in statuses:
            return task
        time.sleep(1)
    return client.get(f"/api/tasks/{task_id}", headers=KEY).json()


def main_check() -> None:
    real = S.gemini.client.aio.models.generate_content

    async def counted(**kwargs):
        calls["n"] += 1
        return await real(**kwargs)

    rows = []
    tools = {name: replace(S.agent.tools[name], function=fn) for name, fn in SYNTHETIC.items() if name in S.agent.tools}
    with patch.dict(S.agent.tools, tools), patch.object(S.gemini.client.aio.models, "generate_content", new=counted), \
            TestClient(main.app) as client:
        S.permissions.update({"files": True, "browser": True, "apps": False, "power": False})

        def say(text, chat):
            before = calls["n"]
            answer = client.post("/api/chat", headers=KEY, json={"message": text, "session_id": chat}).json()
            return answer, calls["n"] - before

        def row(name, expected, got, ok):
            rows.append((name, expected, got, "OK" if ok else "ПРОВЕРИТЬ"))

        answer, used = say("Привет! Как дела?", "s1")
        row("1. обычный вопрос", "без задачи, 1 запрос", f"task={answer.get('task_id')}, запросов {used}",
            not answer.get("task_id") and used == 1)

        answer, used = say("Который час?", "s2")
        row("2. простая команда", "без задачи, get_time", f"task={answer.get('task_id')}, запросов {used}",
            not answer.get("task_id"))

        answer, _ = say("Найди цены ноутбуков Альфа и Бета, сравни их и скажи, какой дешевле и на сколько.", "s3")
        task = wait(client, answer.get("task_id", ""), {"completed", "partial", "failed"}) if answer.get("task_id") \
            else {"status": "без задачи", "result": answer["reply_text"]}
        right = "6510" in task.get("result", "").replace(" ", "").replace("\u00a0", "")
        row("3. сложная информационная", "верный итог (Альфа дешевле на 6510): задачей или сразу",
            f"{task['status']}: {task.get('result', '')[:120]}", right and task["status"] in ("completed", "без задачи"))

        answer, _ = say("Задача: найди у меня в папках презентацию по закупкам; если её нет — найди данные о продажах "
                        "в интернете и подведи итог.", "s4")
        task = wait(client, answer.get("task_id", ""), {"completed", "partial", "failed", "waiting_input",
                                                        "waiting_confirmation"})
        for _ in range(3):  # после чтения папок запрос наружу со словами не из просьбы — по кнопке: разрешаем
            if task.get("status") != "waiting_confirmation" or not task.get("confirm"):
                break
            client.post("/api/confirm", headers=KEY, json={"id": task["confirm"][0]["id"], "approve": True})
            task = wait(client, task["id"], {"completed", "partial", "failed", "waiting_input", "waiting_confirmation"})
        row("4. перепланирование", "plan_version > 1 или другой путь, итог есть",
            f"{task.get('status')}, план v{task.get('plan_version')}", task.get("status") in ("completed", "partial"))

        answer, _ = say("Задача: подбери подарок моему другу и объясни выбор.", "s5")
        task = wait(client, answer.get("task_id", ""), {"waiting_input", "completed", "partial", "failed"})
        asked = task.get("status") == "waiting_input"
        if asked:
            client.post(f"/api/tasks/{task['id']}/input", headers=KEY,
                        json={"text": "Ему 30 лет, любит книги и походы, бюджет 5000 ₽.", "question": task["question_id"]})
            task = wait(client, task["id"], {"completed", "partial", "failed", "waiting_confirmation"})
            for _ in range(3):  # поиск после чтения памяти со словами не из просьбы — по кнопке: разрешаем
                if task.get("status") != "waiting_confirmation" or not task.get("confirm"):
                    break
                client.post("/api/confirm", headers=KEY, json={"id": task["confirm"][0]["id"], "approve": True})
                task = wait(client, task["id"], {"completed", "partial", "failed", "waiting_confirmation"})
        row("5. вопрос пользователю", "waiting_input, после ответа — итог", f"спросила={asked}, {task.get('status')}",
            asked and task.get("status") in ("completed", "partial"))

        answer, _ = say("Задача: найди у меня отчёт о продажах за март и пришли его мне файлом.", "s6")
        task = wait(client, answer.get("task_id", ""), {"waiting_confirmation", "completed", "partial", "failed"})
        buttoned = task.get("status") == "waiting_confirmation" and task.get("confirm")
        if buttoned:
            client.post("/api/confirm", headers=KEY, json={"id": task["confirm"][0]["id"], "approve": True})
            task = wait(client, task["id"], {"completed", "partial", "failed"})
        row("6. кнопка и продолжение", "waiting_confirmation → после «Разрешить» completed",
            f"кнопка={bool(buttoned)}, {task.get('status')}", bool(buttoned) and task.get("status") == "completed")

        answer, _ = say("Задача: сравни цены ноутбуков Альфа и Бета и составь таблицу.", "s7")
        task_id = answer.get("task_id", "")
        if task_id:
            client.post(f"/api/tasks/{task_id}/cancel", headers=KEY)
        task = wait(client, task_id, {"cancelled"}, timeout=60) if task_id else {"status": "без задачи"}
        row("7. отмена", "cancelled, без новых действий", task.get("status"), task.get("status") == "cancelled")

    width = max(len(r[0]) for r in rows)
    for name, expected, got, mark in rows:
        print(f"{name:<{width}}  [{mark}]  ждали: {expected}; вышло: {got}")
    print(f"Всего запросов к Gemini: {calls['n']}")


if __name__ == "__main__":
    main_check()
