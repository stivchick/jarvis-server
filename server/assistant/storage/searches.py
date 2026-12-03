"""Последние результаты поиска каждого чата (Search Results Context): «открой второе» выбирается по сохранённому
списку, а не повторным поиском и не угадыванием модели. Списки разных чатов не смешиваются."""

import json
import time
import uuid
from typing import Any

from assistant.storage.db import Database

KEEP_PER_CHAT = 10
KEEP_SECONDS = 7 * 24 * 3600


class SearchStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, chat: str, kind: str, query: str, source: str, items: list[dict[str, Any]], shown: int) -> str:
        search_id = uuid.uuid4().hex[:8]
        now = time.time()
        with self._db.connect() as db:
            db.execute("INSERT INTO search_results (id, chat, kind, query, source, items, shown, created) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (search_id, chat, kind, query, source, json.dumps(items, ensure_ascii=False), shown, now))
            db.execute("DELETE FROM search_results WHERE created < ? OR (chat = ? AND id NOT IN (SELECT id FROM "
                       "search_results WHERE chat = ? ORDER BY created DESC LIMIT ?))",
                       (now - KEEP_SECONDS, chat, chat, KEEP_PER_CHAT))
        return search_id

    def recent(self, chat: str, limit: int = KEEP_PER_CHAT) -> list[dict[str, Any]]:
        """Новые первыми."""
        with self._db.connect() as db:
            rows = db.execute("SELECT id, kind, query, source, items, shown, created FROM search_results "
                              "WHERE chat = ? ORDER BY created DESC LIMIT ?", (chat, limit)).fetchall()
        return [{"id": r[0], "kind": r[1], "query": r[2], "source": r[3], "items": json.loads(r[4]),
                 "shown": r[5], "created": r[6]} for r in rows]

    def get(self, chat: str, search_id: str) -> dict[str, Any] | None:
        return next((s for s in self.recent(chat) if s["id"] == search_id), None)

    def set_shown(self, search_id: str, shown: int) -> None:
        with self._db.connect() as db:
            db.execute("UPDATE search_results SET shown = ? WHERE id = ?", (shown, search_id))

    def delete_chat(self, chat: str) -> None:
        with self._db.connect() as db:
            db.execute("DELETE FROM search_results WHERE chat = ?", (chat,))
