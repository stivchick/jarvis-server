"""Последние диалоги: общие для телефона и ПК, переживают перезапуск. Чат появляется вместе с первым сообщением."""

import json
import threading
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from assistant.storage.db import Database

MAX_CHATS = 10
MAX_MESSAGES = 200
MAX_FOUND = 60   # как MAX_FOUND_URLS в Trust.dump
FOREIGN = "foreign"  # пометка в extra и роль в history(): результат по присланному чужому тексту
# Служебный чат автоматизации (auto-<id>): ход и итоги её запусков. Не занимает места пользовательских чатов, не
# вытесняет их и не показывается в их списке; открывается по id из карточки автоматизации.
AUTO_CHAT = "auto-"


class ChatStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        # Чаты, которых ещё нет: сообщения для них (о загрузке) ждут первого ответа. Пишут из разных потоков.
        self._held: dict[str, list[tuple[str, str, dict[str, Any] | None]]] = {}
        self._lock = threading.RLock()

    def exists(self, chat_id: str) -> bool:
        with self._db.connect() as db:
            return db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone() is not None

    @contextmanager
    def pending(self, chat_id: str) -> Iterator[None]:
        """Пока идёт первый ответ в ещё не созданном чате, адресованные ему сообщения не теряются."""
        with self._lock:
            self._held[chat_id] = []
        try:
            yield
        finally:
            with self._lock:
                self._held.pop(chat_id, None)

    def release(self, chat_id: str) -> None:
        """Дописывает дождавшееся в уже созданный чат."""
        with self._lock:
            for role, text, extra in self._held.pop(chat_id, []):
                self.add(chat_id, role, text, extra)

    def blank(self, busy: Iterable[str] = ()) -> str:
        """Уже существующий нетронутый чат (его мог завести прежний клиент) или пустая строка.

        busy — чаты, в которых сейчас идёт ответ. Найденный становится самым свежим."""
        taken = set(busy)
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id FROM chats WHERE trust = '{}' AND id NOT LIKE ? AND NOT EXISTS "
                              "(SELECT 1 FROM messages WHERE chat_id = chats.id) ORDER BY updated DESC",
                              (AUTO_CHAT + "%",)).fetchall()
            found = next((row["id"] for row in rows if row["id"] not in taken), "")
            if found:
                db.execute("UPDATE chats SET updated = ? WHERE id = ?", (time.time(), found))
        return found

    def ensure(self, chat_id: str = "") -> str:
        """Возвращает id чата, при необходимости создаёт. Сверх MAX_CHATS удаляется самый давний."""
        chat_id = chat_id or uuid.uuid4().hex
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                db.execute("INSERT INTO chats VALUES (?, 'Новый чат', ?, '{}')", (chat_id, time.time()))
                if chat_id.startswith(AUTO_CHAT):
                    return chat_id  # служебный: пользовательские чаты не вытесняет
                old = db.execute("SELECT id FROM chats WHERE id != ? AND id NOT LIKE ? ORDER BY updated DESC "
                                 "LIMIT -1 OFFSET ?", (chat_id, AUTO_CHAT + "%", MAX_CHATS - 1)).fetchall()
                for row in old:
                    self._delete(db, row["id"])
        return chat_id

    def all_chats(self) -> list[dict[str, Any]]:
        """В постоянном порядке не по активности, чтобы кнопки не прыгали на экране."""
        with self._db.connect() as db:
            rows = db.execute("SELECT id, title, updated FROM chats WHERE id NOT LIKE ? ORDER BY rowid",
                              (AUTO_CHAT + "%",)).fetchall()
        return [dict(r) for r in rows]

    def latest(self) -> str:
        chats = self.all_chats()
        return max(chats, key=lambda c: c["updated"])["id"] if chats else ""

    def delete(self, chat_id: str) -> None:
        with self._db.connect() as db:
            self._delete(db, chat_id)

    @staticmethod
    def _delete(db, chat_id: str) -> None:
        """Вместе с чатом — его сохранённые результаты инструментов, сводка и задачи (исполнитель, заметив это,
        останавливает задачу)."""
        db.execute("DELETE FROM task_events WHERE task_id IN (SELECT id FROM tasks WHERE chat_id = ?)", (chat_id,))
        # Строки визуальных вложений тоже: их файлы без строки удалит VisionStore.sweep (и при запуске).
        for table, column in (("messages", "chat_id"), ("tool_results", "chat_id"), ("chat_summaries", "chat_id"),
                              ("tasks", "chat_id"), ("vision_attachments", "chat_id"), ("chats", "id")):
            db.execute(f"DELETE FROM {table} WHERE {column} = ?", (chat_id,))

    def add(self, chat_id: str, role: str, text: str, extra: dict[str, Any] | None = None) -> int:
        """role: user, assistant или note (служебное: его текст в контекст модели не идёт, только actions;
        исключение — note с пометкой FOREIGN). Возвращает номер сообщения (0 — не записано)."""
        with self._lock, self._db.connect() as db:
            if not db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                if chat_id in self._held:
                    self._held[chat_id].append((role, text, extra))
                return 0  # иначе чат успели удалить
            cursor = db.execute("INSERT INTO messages (chat_id, role, text, extra) VALUES (?, ?, ?, ?)",
                                (chat_id, role, text, json.dumps(extra or {}, ensure_ascii=False)))
            number = int(cursor.lastrowid or 0)
            db.execute("UPDATE chats SET updated = ? WHERE id = ?", (time.time(), chat_id))
            if role == "user":
                db.execute("UPDATE chats SET title = ? WHERE id = ? AND title = 'Новый чат'",
                           (" ".join(text.split())[:30], chat_id))
            db.execute("DELETE FROM messages WHERE chat_id = ? AND id NOT IN (SELECT id FROM messages "
                       "WHERE chat_id = ? ORDER BY id DESC LIMIT ?)", (chat_id, chat_id, MAX_MESSAGES))
        return number

    def messages(self, chat_id: str, limit: int = 60) -> list[dict[str, Any]]:
        """Для клиентов: журнал действий (actions) им не отдаётся."""
        return [{k: v for k, v in m.items() if k != "actions"} for m in self._rows(chat_id, limit)]

    def _rows(self, chat_id: str, limit: int) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
                              (chat_id, limit)).fetchall()
        return [{"id": r["id"], "role": r["role"], "text": r["text"], **json.loads(r["extra"])}
                for r in reversed(rows)]

    def history(self, chat_id: str, limit: int) -> list[tuple[str, str, list[dict[str, Any]]]]:
        """Последние реплики для модели с записями о действиях; начинаются с пользователя или с присланного.

        Действия из note (итог кнопки) относятся к предыдущей реплике и в limit не считаются. Результат по
        присланному идёт с ролью FOREIGN, а не user и не assistant."""
        items = [(role, text, actions) for _, role, text, actions in self.entries(chat_id)]
        items = items[-limit:] if limit > 0 else []
        while items and items[0][0] not in ("user", FOREIGN):
            items.pop(0)
        return items

    def entries(self, chat_id: str) -> list[tuple[int, str, str, list[dict[str, Any]]]]:
        """Вся сохранённая беседа для модели по тем же правилам, что history(), с номерами сообщений: по ним сводка
        отмечает, докуда она дошла."""
        items: list[tuple[int, str, str, list[dict[str, Any]]]] = []
        for message in self._rows(chat_id, MAX_MESSAGES):
            actions = message.get("actions", [])
            if message.get(FOREIGN):
                items.append((message["id"], FOREIGN, message["text"], list(actions)))
            elif message["role"] != "note":
                items.append((message["id"], message["role"], message["text"], list(actions)))
            elif items:
                items[-1][3].extend(actions)
        return items

    def get_trust(self, chat_id: str) -> dict[str, Any]:
        with self._db.connect() as db:
            row = db.execute("SELECT trust FROM chats WHERE id = ?", (chat_id,)).fetchone()
        return json.loads(row["trust"]) if row else {}

    def set_trust(self, chat_id: str, trust: dict[str, Any]) -> None:
        """Добавляет отметки к сохранённым, а не заменяет их: ответ в чате и задача того же чата пишут отметки
        независимо, и ни один не должен стереть отметки другого. Снять отметку нельзя."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT trust FROM chats WHERE id = ?", (chat_id,)).fetchone()
            if row is None:
                return
            db.execute("UPDATE chats SET trust = ? WHERE id = ?",
                       (json.dumps(merge_trust(json.loads(row["trust"] or "{}"), trust)), chat_id))


def merge_trust(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Объединение отметок Trust (формат Trust.dump): флаги — «или», наборы — объединение."""
    return {"tainted": bool(old.get("tainted") or new.get("tainted")),
            "private": bool(old.get("private") or new.get("private")),
            "found": sorted(set(old.get("found", [])) | set(new.get("found", [])))[-MAX_FOUND:],
            "personal": sorted(set(old.get("personal", [])) | set(new.get("personal", [])))}
