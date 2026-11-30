"""Подключение к SQLite и схема. Соединение на каждую операцию: вызовы идут из разных потоков."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, created REAL)",
    "CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, "
    "due REAL, notified INTEGER DEFAULT 0, done INTEGER DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, title TEXT, updated REAL, trust TEXT)",
    "CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT, "
    "role TEXT, text TEXT, extra TEXT)",
)


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        with self.connect() as db:
            for statement in SCHEMA:
                db.execute(statement)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Транзакция: commit при успехе, rollback при ошибке, соединение закрывается всегда."""
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()
