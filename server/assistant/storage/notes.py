"""Заметки и напоминания. Публичные методы NoteStore и ReminderStore — инструменты модели."""

import time
from datetime import datetime
from typing import Any

from assistant.errors import ToolError
from assistant.storage.db import Database


def _when(stamp: float) -> str:
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")


def _text(text: str) -> str:
    text = str(text).strip()
    if not text or len(text) > 4000:
        raise ToolError("Текст должен быть от 1 до 4000 символов.")
    return text


class NoteStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add_note(self, text: str) -> str:
        with self._db.connect() as db:
            note_id = db.execute("INSERT INTO notes (text, created) VALUES (?, ?)",
                                 (_text(text), time.time())).lastrowid
        return f"Заметка №{note_id} сохранена."

    def find_notes(self, query: str = "") -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM notes ORDER BY id DESC").fetchall()
        words = query.casefold().split()  # SQLite не умеет сравнивать кириллицу без учёта регистра
        found = [r for r in rows if all(w in r["text"].casefold() for w in words)]
        return [{"id": r["id"], "text": r["text"], "created": _when(r["created"])} for r in found[:30]]

    def delete_note(self, note_id: int) -> str:
        with self._db.connect() as db:
            count = db.execute("DELETE FROM notes WHERE id = ?", (int(note_id),)).rowcount
        if not count:
            raise ToolError("Заметки с таким номером нет.")
        return f"Заметка №{int(note_id)} удалена."


class ReminderStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add_reminder(self, text: str, when: str = "", in_minutes: float | None = None) -> str:
        if (in_minutes is None) == (not when):
            raise ToolError("Укажите что-то одно: when или in_minutes.")
        try:
            if in_minutes is not None:
                due = time.time() + float(in_minutes) * 60
            else:  # время без часового пояса считается местным временем компьютера
                due = datetime.fromisoformat(when).astimezone().timestamp()
            shown = _when(due)
        except (ValueError, OverflowError, OSError) as exc:
            raise ToolError("Не понял время. Формат: 2026-12-31T18:30.") from exc
        if due < time.time() - 60:
            raise ToolError("Это время уже прошло.")
        with self._db.connect() as db:
            reminder_id = db.execute("INSERT INTO reminders (text, due) VALUES (?, ?)",
                                     (_text(text), due)).lastrowid
        return f"Напоминание №{reminder_id} поставлено на {shown}."

    def _select(self, condition: str = "", args: tuple = ()) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute(f"SELECT * FROM reminders WHERE done = 0 {condition} ORDER BY due", args).fetchall()
        return [{"id": r["id"], "text": r["text"], "due": _when(r["due"]), "at": int(r["due"])} for r in rows]

    def list_reminders(self) -> list[dict[str, Any]]:
        return self._select()

    def due_reminders(self) -> list[dict[str, Any]]:
        return self._select("AND due <= ?", (time.time(),))

    def take_new_due(self) -> list[dict[str, Any]]:
        """Для фонового планировщика: наступившие, о которых ещё не сигналили."""
        new = self._select("AND notified = 0 AND due <= ?", (time.time(),))
        if new:
            with self._db.connect() as db:
                db.executemany("UPDATE reminders SET notified = 1 WHERE id = ?", [(r["id"],) for r in new])
        return new

    def cancel_reminder(self, reminder_id: int) -> str:
        with self._db.connect() as db:
            count = db.execute("UPDATE reminders SET done = 1 WHERE id = ? AND done = 0",
                               (int(reminder_id),)).rowcount
        if not count:
            raise ToolError("Активного напоминания с таким номером нет.")
        return f"Напоминание №{int(reminder_id)} снято."
