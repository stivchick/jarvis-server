"""Заметки и напоминания. Публичные методы NoteStore и ReminderStore — инструменты модели."""

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from typing import Any

from assistant.errors import ToolError
from assistant.storage.db import Database


REPEATS = {"daily": "каждый день", "weekdays": "по будням", "weekly": "раз в неделю"}
# Сколько будущих срабатываний серии заведено заранее. Каждое — отдельная строка со своим номером: телефон
# ставит будильники по номеру и только на то, что уже получил, поэтому серия звонит и с закрытым приложением.
AHEAD = 7
MAX_FIRST_REPEAT_SECONDS = 366 * 24 * 3600


def _when(stamp: float) -> str:
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")


def _text(text: str) -> str:
    text = str(text).strip()
    if not text or len(text) > 4000:
        raise ToolError("Текст должен быть от 1 до 4000 символов.")
    return text


def _on_day(day: date, clock: str) -> float:
    return datetime.combine(day, clock_time.fromisoformat(clock)).astimezone().timestamp()


def _fits(day: date, repeat: str) -> bool:
    return repeat != "weekdays" or day.weekday() < 5  # будни — понедельник–пятница, праздники не учитываются


def _following(stamp: float, repeat: str, clock: str) -> float:
    """Следующее срабатывание. Время берётся из clock, а не из прошлого срабатывания: перевод часов
    не должен сдвигать серию навсегда."""
    day = datetime.fromtimestamp(stamp).date() + timedelta(days=7 if repeat == "weekly" else 1)
    while not _fits(day, repeat):
        day += timedelta(days=1)
    return _on_day(day, clock)


def _first(due: float, repeat: str, clock: str) -> float:
    """Начало серии: выходной для «по будням» и прошедшее время переносятся на ближайший подходящий раз."""
    if not _fits(datetime.fromtimestamp(due).date(), repeat):
        due = _following(due, repeat, clock)
    while due < time.time() - 60:
        due = _following(due, repeat, clock)
    return due


def _item(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "text": row["text"], "due": _when(row["due"]), "at": int(row["due"]),
            "repeat": row["repeat"] or "", "series": row["series"] or 0}


def _insert(db: sqlite3.Connection, text: str, due: float, repeat: str = "", series: int | None = None,
            clock: str = "") -> int:
    return db.execute("INSERT INTO reminders (text, due, repeat, series, clock) VALUES (?, ?, ?, ?, ?)",
                      (text, due, repeat, series, clock)).lastrowid


def _extend(db: sqlite3.Connection, series: int, now: float) -> None:
    """Заводит срабатывания вперёд. Из пропущенных (компьютер был выключен) появляется только последнее,
    и неотмеченным из наступивших в серии остаётся одно, самое свежее."""
    last = db.execute("SELECT * FROM reminders WHERE series = ? ORDER BY due DESC LIMIT 1", (series,)).fetchone()
    ahead = db.execute("SELECT COUNT(*) FROM reminders WHERE series = ? AND done = 0 AND due > ?",
                       (series, now)).fetchone()[0]

    def add(due: float) -> None:
        _insert(db, last["text"], due, last["repeat"], series, last["clock"])

    def following(due: float) -> float:
        return _following(due, last["repeat"], last["clock"])

    due, missed = following(last["due"]), None
    while due <= now:
        missed, due = due, following(due)
    if missed is not None:
        add(missed)
    for _ in range(AHEAD - ahead):
        add(due)
        due = following(due)
    db.execute("UPDATE reminders SET done = 1 WHERE series = ? AND done = 0 AND due < "
               "(SELECT MAX(due) FROM reminders WHERE series = ? AND due <= ?)", (series, series, now))


def _roll(db: sqlite3.Connection) -> None:
    """Серия жива, пока в ней есть незакрытые строки: отмена закрывает все."""
    now = time.time()
    for row in db.execute("SELECT DISTINCT series FROM reminders WHERE done = 0 AND series IS NOT NULL").fetchall():
        _extend(db, row["series"], now)


class NoteStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add_note(self, text: str) -> str:
        return self._add(text, shared=False)

    def add_shared_note(self, text: str) -> str:
        """Из «Поделиться»: чужой текст. Не инструмент модели."""
        return self._add(text, shared=True)

    def _add(self, text: str, shared: bool) -> str:
        with self._db.connect() as db:
            note_id = db.execute("INSERT INTO notes (text, created, shared) VALUES (?, ?, ?)",
                                 (_text(text), time.time(), int(shared))).lastrowid
        return f"Заметка №{note_id} сохранена."

    def find_notes(self, query: str = "") -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM notes ORDER BY id DESC").fetchall()
        words = query.casefold().split()  # SQLite не умеет сравнивать кириллицу без учёта регистра
        found = [r for r in rows if all(w in r["text"].casefold() for w in words)]
        return [{"id": r["id"], "text": r["text"], "created": _when(r["created"]),
                 **({"shared": True} if r["shared"] else {})} for r in found[:30]]

    def delete_note(self, note_id: int) -> str:
        with self._db.connect() as db:
            count = db.execute("DELETE FROM notes WHERE id = ?", (int(note_id),)).rowcount
        if not count:
            raise ToolError("Заметки с таким номером нет.")
        return f"Заметка №{int(note_id)} удалена."


class ReminderStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    @contextmanager
    def _current(self) -> Iterator[sqlite3.Connection]:
        """Транзакция с актуальными сериями. Блокировка берётся сразу: опрос клиентов и планировщик идут из
        разных потоков и не должны завести одно срабатывание дважды."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _roll(db)
            yield db

    def add_reminder(self, text: str, when: str = "", in_minutes: float | None = None, repeat: str = "") -> str:
        if (in_minutes is None) == (not when):
            raise ToolError("Укажите что-то одно: when или in_minutes.")
        if repeat and repeat not in REPEATS:
            raise ToolError(f"Повтор бывает только такой: {', '.join(REPEATS)}.")
        try:
            if in_minutes is not None:
                due = time.time() + float(in_minutes) * 60
            else:  # время без часового пояса считается местным временем компьютера
                due = datetime.fromisoformat(when).astimezone().timestamp()
            clock = ""
            if repeat:
                if due > time.time() + MAX_FIRST_REPEAT_SECONDS:
                    raise ToolError("Повторяющееся напоминание должно начаться не позже чем через год.")
                clock = datetime.fromtimestamp(due).strftime("%H:%M:%S")
                due = _first(due, repeat, clock)
            shown = _when(due)
        except (ValueError, OverflowError, OSError) as exc:
            raise ToolError("Не понял время. Формат: 2026-12-31T18:30.") from exc
        if due < time.time() - 60:
            raise ToolError("Это время уже прошло.")
        text = _text(text)
        with self._current() as db:
            reminder_id = _insert(db, text, due, repeat, clock=clock)
            if repeat:  # номер серии — номер её первого срабатывания
                db.execute("UPDATE reminders SET series = id WHERE id = ?", (reminder_id,))
                _extend(db, reminder_id, time.time())
        again = f", повтор: {REPEATS[repeat]}" if repeat else ""
        return f"Напоминание №{reminder_id} поставлено на {shown}{again}."

    @staticmethod
    def _select(db: sqlite3.Connection, condition: str = "", args: tuple = ()) -> list[dict[str, Any]]:
        rows = db.execute(f"SELECT * FROM reminders WHERE done = 0 {condition} ORDER BY due, id", args).fetchall()
        return [_item(row) for row in rows]

    def occurrences(self) -> list[dict[str, Any]]:
        """Все незакрытые срабатывания, включая заведённые вперёд, — для клиентов."""
        with self._current() as db:
            return self._select(db)

    def list_reminders(self) -> list[dict[str, Any]]:
        """Для модели: каждая серия — одной записью, ближайшей незакрытой."""
        seen: set[int] = set()
        found = []
        for item in self.occurrences():
            if item["series"] not in seen:
                found.append(item)
            if item["series"]:
                seen.add(item["series"])
        return found

    def due_reminders(self) -> list[dict[str, Any]]:
        with self._current() as db:
            return self._select(db, "AND due <= ?", (time.time(),))

    def take_new_due(self) -> list[dict[str, Any]]:
        """Для фонового планировщика: наступившие, о которых ещё не сигналили."""
        with self._current() as db:
            new = self._select(db, "AND notified = 0 AND due <= ?", (time.time(),))
            db.executemany("UPDATE reminders SET notified = 1 WHERE id = ?", [(r["id"],) for r in new])
        return new

    def complete(self, reminder_id: int) -> None:
        """«Готово»: закрывает только это срабатывание; повторный или запоздалый вызов ничего не делает.
        Будущее срабатывание серии отмечать нечем: так прежние клиенты отменяют напоминание, и снимается
        вся серия."""
        with self._current() as db:
            row = db.execute("SELECT * FROM reminders WHERE id = ? AND done = 0", (int(reminder_id),)).fetchone()
            if row is None:
                return
            column, value = ("series", row["series"]) if row["series"] and row["due"] > time.time() \
                else ("id", row["id"])
            db.execute(f"UPDATE reminders SET done = 1 WHERE {column} = ? AND done = 0", (value,))

    def cancel_reminder(self, reminder_id: int) -> str:
        """Снимает напоминание, а повторяющееся — целиком, по номеру любого его срабатывания."""
        number = int(reminder_id)
        with self._current() as db:
            row = db.execute("SELECT series FROM reminders WHERE id = ?", (number,)).fetchone()
            series = row["series"] if row else None
            column, value = ("series", series) if series else ("id", number)
            count = db.execute(f"UPDATE reminders SET done = 1 WHERE {column} = ? AND done = 0", (value,)).rowcount
        if not count:
            raise ToolError("Активного напоминания с таким номером нет.")
        return f"Напоминание №{number} снято" + (" вместе со всеми повторами." if series else ".")
