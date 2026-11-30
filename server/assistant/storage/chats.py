"""Три последних диалога: общие для телефона и ПК, переживают перезапуск."""

import json
import time
import uuid
from typing import Any

from assistant.storage.db import Database

MAX_CHATS = 3
MAX_MESSAGES = 200
FOREIGN = "foreign"  # пометка в extra и роль в history(): результат по присланному чужому тексту


class ChatStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def ensure(self, chat_id: str = "") -> str:
        """Возвращает id чата, при необходимости создаёт. Сверх трёх удаляется самый давний."""
        chat_id = chat_id or uuid.uuid4().hex
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                db.execute("INSERT INTO chats VALUES (?, 'Новый чат', ?, '{}')", (chat_id, time.time()))
                old = db.execute("SELECT id FROM chats WHERE id != ? ORDER BY updated DESC LIMIT -1 OFFSET ?",
                                 (chat_id, MAX_CHATS - 1)).fetchall()
                for row in old:
                    self._delete(db, row["id"])
        return chat_id

    def all_chats(self) -> list[dict[str, Any]]:
        """В постоянном порядке не по активности, чтобы кнопки не прыгали на экране."""
        with self._db.connect() as db:
            rows = db.execute("SELECT id, title, updated FROM chats ORDER BY rowid").fetchall()
        return [dict(r) for r in rows]

    def latest(self) -> str:
        chats = self.all_chats()
        return max(chats, key=lambda c: c["updated"])["id"] if chats else ""

    def delete(self, chat_id: str) -> None:
        with self._db.connect() as db:
            self._delete(db, chat_id)

    @staticmethod
    def _delete(db, chat_id: str) -> None:
        db.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
        db.execute("DELETE FROM chats WHERE id = ?", (chat_id,))

    def add(self, chat_id: str, role: str, text: str, extra: dict[str, Any] | None = None) -> None:
        """role: user, assistant или note (служебное: его текст в контекст модели не идёт, только actions;
        исключение — note с пометкой FOREIGN)."""
        with self._db.connect() as db:
            if not db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                return  # чат успели удалить
            db.execute("INSERT INTO messages (chat_id, role, text, extra) VALUES (?, ?, ?, ?)",
                       (chat_id, role, text, json.dumps(extra or {}, ensure_ascii=False)))
            db.execute("UPDATE chats SET updated = ? WHERE id = ?", (time.time(), chat_id))
            if role == "user":
                db.execute("UPDATE chats SET title = ? WHERE id = ? AND title = 'Новый чат'",
                           (" ".join(text.split())[:30], chat_id))
            db.execute("DELETE FROM messages WHERE chat_id = ? AND id NOT IN (SELECT id FROM messages "
                       "WHERE chat_id = ? ORDER BY id DESC LIMIT ?)", (chat_id, chat_id, MAX_MESSAGES))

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
        items: list[tuple[str, str, list[dict[str, Any]]]] = []
        for message in self._rows(chat_id, MAX_MESSAGES):
            actions = message.get("actions", [])
            if message.get(FOREIGN):
                items.append((FOREIGN, message["text"], list(actions)))
            elif message["role"] != "note":
                items.append((message["role"], message["text"], list(actions)))
            elif items:
                items[-1][2].extend(actions)
        items = items[-limit:] if limit > 0 else []
        while items and items[0][0] not in ("user", FOREIGN):
            items.pop(0)
        return items

    def get_trust(self, chat_id: str) -> dict[str, Any]:
        with self._db.connect() as db:
            row = db.execute("SELECT trust FROM chats WHERE id = ?", (chat_id,)).fetchone()
        return json.loads(row["trust"]) if row else {}

    def set_trust(self, chat_id: str, trust: dict[str, Any]) -> None:
        with self._db.connect() as db:
            db.execute("UPDATE chats SET trust = ? WHERE id = ?", (json.dumps(trust), chat_id))
