"""Устойчивый журнал уведомлений: переживает перезапуск, общий для ПК и телефона. Дубликаты отсекает ключ (key):
одно и то же событие записывается один раз, сколько бы раз его ни заметили. Клиенты забирают новое по курсору (id)."""

import time
from typing import Any

from assistant.storage.db import Database

MAX_KEEP = 500
KEEP_DAYS = 30
TITLE_CHARS, TEXT_CHARS = 120, 1500
CATEGORIES = {"result": "Результаты", "change": "Изменения", "confirm": "Нужно подтверждение",
              "input": "Нужен ответ", "error": "Ошибки", "missed": "Пропуски", "suggestion": "Предложения"}


def _line(text: str, limit: int) -> str:
    text = "".join(c if c.isprintable() or c == "\n" else " " for c in str(text or ""))
    return text.strip()[:limit]


class Notifications:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, key: str, category: str, title: str, text: str = "", level: str = "info", automation: str = "",
            run: str = "", task: str = "", chat: str = "", action: str = "", private: bool = True) -> int | None:
        """Номер новой записи или None — такое уже было (тот же key). private — в тексте могут быть чужие или личные
        сведения: на заблокированном экране телефона и в системных уведомлениях показывается нейтральный вид."""
        now = time.time()
        with self._db.connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO notifications (key, category, at, title, text, level, automation_id, run_id, "
                "task_id, chat_id, action, read, private) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (key[:200], category, now, _line(title, TITLE_CHARS), _line(text, TEXT_CHARS), level, automation, run,
                 task, chat, action, int(private)))
            if not cursor.rowcount:
                return None
            db.execute("DELETE FROM notifications WHERE at < ?", (now - KEEP_DAYS * 86400,))
            db.execute("DELETE FROM notifications WHERE id NOT IN (SELECT id FROM notifications ORDER BY id DESC "
                       "LIMIT ?)", (MAX_KEEP,))
            return cursor.lastrowid

    def seen(self, key: str) -> bool:
        with self._db.connect() as db:
            return db.execute("SELECT 1 FROM notifications WHERE key = ?", (key,)).fetchone() is not None

    def page(self, after: int = 0, before: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        """after — новые после курсора, по возрастанию (догнать пропущенное); before — старые, по убыванию (листать)."""
        limit = max(1, min(int(limit), 100))
        with self._db.connect() as db:
            if before > 0:
                rows = db.execute("SELECT * FROM notifications WHERE id < ? ORDER BY id DESC LIMIT ?",
                                  (int(before), limit)).fetchall()
            elif after > 0:
                rows = db.execute("SELECT * FROM notifications WHERE id > ? ORDER BY id LIMIT ?",
                                  (int(after), limit)).fetchall()
            else:
                rows = db.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [_item(row) for row in rows]

    def get(self, number: int) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM notifications WHERE id = ?", (int(number),)).fetchone()
        return _item(row) if row else None

    def counts(self) -> tuple[int, int]:
        """(непрочитанных, номер последнего)."""
        with self._db.connect() as db:
            row = db.execute("SELECT COUNT(*) FILTER (WHERE read = 0), COALESCE(MAX(id), 0) FROM notifications"
                             ).fetchone()
        return int(row[0]), int(row[1])

    def read(self, number: int) -> bool:
        """False — такой записи нет. Прочитанная повторно — не ошибка (второе устройство)."""
        with self._db.connect() as db:
            db.execute("UPDATE notifications SET read = 1 WHERE id = ?", (int(number),))
            return db.execute("SELECT 1 FROM notifications WHERE id = ?", (int(number),)).fetchone() is not None

    def read_all(self, upto: int = 0) -> int:
        """upto — до какого номера включительно (то, что клиент уже показал); 0 — все."""
        with self._db.connect() as db:
            if upto > 0:
                return db.execute("UPDATE notifications SET read = 1 WHERE read = 0 AND id <= ?", (int(upto),)).rowcount
            return db.execute("UPDATE notifications SET read = 1 WHERE read = 0").rowcount

    def close_action(self, number: int) -> None:
        """Предложение принято или отклонено: второй раз его не принять."""
        with self._db.connect() as db:
            db.execute("UPDATE notifications SET action = '', read = 1 WHERE id = ?", (int(number),))


def _item(row) -> dict[str, Any]:
    return {"id": row["id"], "category": row["category"], "category_title": CATEGORIES.get(row["category"], ""),
            "at": row["at"], "title": row["title"], "text": row["text"], "level": row["level"],
            "automation_id": row["automation_id"], "run_id": row["run_id"], "task_id": row["task_id"],
            "chat_id": row["chat_id"], "action": row["action"], "read": bool(row["read"]),
            "private": bool(row["private"])}
