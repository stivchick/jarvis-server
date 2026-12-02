"""Сложные задачи и их события. Переходы состояний проверяются здесь, в одной транзакции с записью: два устройства
или повторный запрос не могут перевести задачу дважды."""

import json
import time
import uuid
from typing import Any

from assistant.storage.chats import AUTO_CHAT
from assistant.storage.db import Database

QUEUED, PLANNING, RUNNING = "queued", "planning", "running"
WAITING_CONFIRMATION, WAITING_INPUT = "waiting_confirmation", "waiting_input"
PAUSED, INTERRUPTED = "paused", "interrupted"
COMPLETED, PARTIAL, FAILED, CANCELLED = "completed", "partial", "failed", "cancelled"

FINISHED = frozenset({COMPLETED, PARTIAL, FAILED, CANCELLED})
ACTIVE = frozenset({PLANNING, RUNNING})  # сейчас выполняется исполнителем
# Куда можно перейти. Из завершённых — никуда: такая задача сама не оживает.
TRANSITIONS: dict[str, frozenset[str]] = {
    QUEUED: frozenset({PLANNING, RUNNING, PAUSED, CANCELLED}),
    PLANNING: frozenset({RUNNING, WAITING_INPUT, PAUSED, INTERRUPTED, COMPLETED, PARTIAL, FAILED, CANCELLED}),
    # В очередь — следующим отрезком, когда кнопки этого отрезка решили, пока он ещё шёл.
    RUNNING: frozenset({QUEUED, WAITING_CONFIRMATION, WAITING_INPUT, PAUSED, INTERRUPTED, COMPLETED, PARTIAL, FAILED,
                        CANCELLED}),
    # Прервана — когда итог действия по кнопке неизвестен (таймаут или перезапуск посреди него).
    WAITING_CONFIRMATION: frozenset({QUEUED, PAUSED, INTERRUPTED, CANCELLED}),
    WAITING_INPUT: frozenset({QUEUED, CANCELLED}),
    PAUSED: frozenset({QUEUED, CANCELLED}),
    INTERRUPTED: frozenset({QUEUED, CANCELLED}),
    **{status: frozenset() for status in FINISHED},
}

MAX_OPEN = 3              # незавершённых задач на все чаты; в одном чате — одна
MAX_FINISHED = 30         # завершённых хранится; старше — удаляются вместе с событиями
MAX_EVENTS = 200          # событий одной задачи; первые (создание, план) не удаляются
KEEP_FIRST_EVENTS = 5
MAX_EVENT_CHARS = 500


class TaskError(Exception):
    """Отказ, понятный пользователю."""


class TaskStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, chat_id: str, request: str, state: dict[str, Any], status: str,
               events: list[tuple[str, str]], task_id: str = "") -> dict[str, Any]:
        """Только в существующий чат, без другой незавершённой задачи в нём и не сверх MAX_OPEN. Задачи автоматизаций
        (служебные чаты) в MAX_OPEN пользователя не считаются: их число ограничивает Proactive. task_id — заданный
        заранее (id запуска автоматизации): повтор после сбоя не создаст второй задачи."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                raise TaskError("Чат не найден.")
            busy = db.execute(f"SELECT state FROM tasks WHERE chat_id = ? AND status NOT IN ({_marks(FINISHED)})",
                              (chat_id, *FINISHED)).fetchone()
            if busy:
                title = json.loads(busy["state"]).get("title", "")
                raise TaskError(f"В этом чате уже есть незавершённая задача «{title}». Сначала остановите её или "
                                "дождитесь итога.")
            count = db.execute(f"SELECT COUNT(*) FROM tasks WHERE status NOT IN ({_marks(FINISHED)}) AND chat_id NOT "
                               "LIKE ?", (*FINISHED, AUTO_CHAT + "%")).fetchone()[0]
            if count >= MAX_OPEN and not chat_id.startswith(AUTO_CHAT):
                raise TaskError(f"Незавершённых задач уже {count}: остановите одну из них.")
            if task_id and db.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone():
                raise TaskError("Такая задача уже создана.")
            origin = db.execute("SELECT COALESCE(MAX(id), 0) FROM messages WHERE chat_id = ?", (chat_id,)).fetchone()[0]
            task_id, now = task_id or uuid.uuid4().hex[:12], time.time()
            db.execute("INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (task_id, chat_id, status, now, now, origin, request, json.dumps(state, ensure_ascii=False)))
            self._events(db, task_id, events, now)
            self._prune(db)
        task = self.get(task_id)
        assert task is not None
        return task

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task(row) if row else None

    def update(self, task_id: str, state: dict[str, Any] | None = None, to: str = "",
               expect: frozenset[str] | set[str] | None = None,
               events: list[tuple[str, str]] = ()) -> dict[str, Any] | None:
        """Сохраняет состояние и, если задан to, переходит в него. None — задачи нет (удалена с чатом) или переход
        недопустим: из текущего состояния (и не из expect) так нельзя. Тогда не записывается ничего."""
        now = time.time()
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            status = row["status"]
            if expect is not None and status not in expect:
                return None
            if to and to != status and to not in TRANSITIONS[status]:
                return None
            if status in FINISHED:
                return None  # итог не переписывается
            db.execute("UPDATE tasks SET status = ?, updated = ?, state = COALESCE(?, state) WHERE id = ?",
                       (to or status, now, json.dumps(state, ensure_ascii=False) if state is not None else None,
                        task_id))
            self._events(db, task_id, events, now)
            if to in FINISHED:
                self._prune(db)
            row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _task(row)

    def events(self, task_id: str, after: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT id, at, kind, text FROM task_events WHERE task_id = ? AND id > ? ORDER BY id "
                              "LIMIT ?", (task_id, int(after), int(limit))).fetchall()
        return [dict(row) for row in rows]

    def tasks(self, chat_id: str = "", limit: int = 20) -> list[dict[str, Any]]:
        """Новые первыми."""
        with self._db.connect() as db:
            if chat_id:
                rows = db.execute("SELECT * FROM tasks WHERE chat_id = ? ORDER BY created DESC LIMIT ?",
                                  (chat_id, limit)).fetchall()
            else:
                rows = db.execute("SELECT * FROM tasks ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
        return [_task(row) for row in rows]

    def with_status(self, statuses: frozenset[str] | set[str]) -> list[dict[str, Any]]:
        """Старые первыми: очередь исполнителя."""
        with self._db.connect() as db:
            rows = db.execute(f"SELECT * FROM tasks WHERE status IN ({_marks(statuses)}) ORDER BY updated",
                              tuple(statuses)).fetchall()
        return [_task(row) for row in rows]

    def open_in(self, chat_id: str) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute(f"SELECT * FROM tasks WHERE chat_id = ? AND status NOT IN ({_marks(FINISHED)})",
                             (chat_id, *FINISHED)).fetchone()
        return _task(row) if row else None

    def cleanup(self) -> None:
        """При запуске: задачи и события удалённых чатов."""
        with self._db.connect() as db:
            db.execute("DELETE FROM tasks WHERE chat_id NOT IN (SELECT id FROM chats)")
            db.execute("DELETE FROM task_events WHERE task_id NOT IN (SELECT id FROM tasks)")

    @staticmethod
    def _events(db, task_id: str, events, now: float) -> None:
        for kind, text in events:
            db.execute("INSERT INTO task_events (task_id, at, kind, text) VALUES (?, ?, ?, ?)",
                       (task_id, now, kind, " ".join(str(text).split())[:MAX_EVENT_CHARS]))
        if events:
            ids = [row[0] for row in db.execute("SELECT id FROM task_events WHERE task_id = ? ORDER BY id",
                                                (task_id,))]
            extra = len(ids) - MAX_EVENTS
            if extra > 0:  # самые первые (создание и план) остаются, уходят ранние из середины
                db.executemany("DELETE FROM task_events WHERE id = ?",
                               [(number,) for number in ids[KEEP_FIRST_EVENTS:KEEP_FIRST_EVENTS + extra]])

    @staticmethod
    def _prune(db) -> None:
        old = db.execute(f"SELECT id FROM tasks WHERE status IN ({_marks(FINISHED)}) ORDER BY updated DESC "
                         "LIMIT -1 OFFSET ?", (*FINISHED, MAX_FINISHED)).fetchall()
        for row in old:
            db.execute("DELETE FROM task_events WHERE task_id = ?", (row["id"],))
            db.execute("DELETE FROM tasks WHERE id = ?", (row["id"],))


def _marks(values) -> str:
    return ", ".join("?" * len(values))


def _task(row) -> dict[str, Any]:
    return {"id": row["id"], "chat_id": row["chat_id"], "status": row["status"], "created": row["created"],
            "updated": row["updated"], "origin": row["origin"], "request": row["request"],
            "state": json.loads(row["state"])}
