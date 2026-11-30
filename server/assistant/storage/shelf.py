"""Список вкладки «Файлы»: пути отправленных, скачанных и добавленных пользователем файлов."""

import logging
import sqlite3
import time
from pathlib import Path

from assistant.storage.db import Database

log = logging.getLogger(__name__)

MAX_ITEMS = 50


class ShelfStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, file: Path) -> None:
        """Повторное добавление поднимает файл наверх, номер остаётся прежним. Сверх предела уходят давние."""
        with self._db.connect() as db:
            db.execute("INSERT INTO shelf (path, added) VALUES (?, ?) "
                       "ON CONFLICT(path) DO UPDATE SET added = excluded.added", (str(file), time.time()))
            db.execute("DELETE FROM shelf WHERE id NOT IN (SELECT id FROM shelf ORDER BY added DESC, id DESC "
                       "LIMIT ?)", (MAX_ITEMS,))

    def remember(self, file: Path) -> None:
        """То же после отправки и скачивания: сбой записи в список не должен отменять сделанное."""
        try:
            self.add(file)
        except sqlite3.Error as exc:
            log.warning("Файл не добавлен в список: %s", exc)

    def all(self) -> list[tuple[int, str]]:
        """Номер и путь, сначала свежие."""
        with self._db.connect() as db:
            rows = db.execute("SELECT id, path FROM shelf ORDER BY added DESC, id DESC").fetchall()
        return [(row["id"], row["path"]) for row in rows]
