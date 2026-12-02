"""Подключение к SQLite и схема. Соединение на каждую операцию: вызовы идут из разных потоков."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, created REAL, "
    "shared INTEGER DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, "
    "due REAL, notified INTEGER DEFAULT 0, done INTEGER DEFAULT 0, "
    "repeat TEXT DEFAULT '', series INTEGER, clock TEXT DEFAULT '')",
    "CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, title TEXT, updated REAL, trust TEXT)",
    "CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT, "
    "role TEXT, text TEXT, extra TEXT)",
    "CREATE TABLE IF NOT EXISTS shelf (id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE, "
    "added REAL NOT NULL)",
    # Триггеры «если… то…»: условие и текст в spec (JSON).
    "CREATE TABLE IF NOT EXISTS rules (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, spec TEXT NOT NULL, "
    "created REAL NOT NULL, fired REAL DEFAULT 0, armed INTEGER DEFAULT 1)",
    "CREATE TABLE IF NOT EXISTS scenarios (key TEXT PRIMARY KEY, name TEXT NOT NULL, steps TEXT NOT NULL, "
    "updated REAL NOT NULL)",
    # Поиск по смыслу: место отрывка в файле и его вектор (float32). Самого текста здесь нет.
    "CREATE TABLE IF NOT EXISTS file_chunks (path TEXT NOT NULL, mtime REAL NOT NULL, model TEXT NOT NULL, "
    "number INTEGER NOT NULL, start INTEGER, stop INTEGER, vector BLOB, PRIMARY KEY (path, number))",
    # Результаты инструментов чата для следующих сообщений: удаляются вместе с чатом. untrusted — в нём чужой текст.
    "CREATE TABLE IF NOT EXISTS tool_results (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, "
    "tool TEXT NOT NULL, created REAL NOT NULL, about TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL, "
    "content TEXT NOT NULL, size INTEGER NOT NULL, cut INTEGER NOT NULL, untrusted INTEGER NOT NULL, "
    "private INTEGER NOT NULL)",
    "CREATE INDEX IF NOT EXISTS tool_results_chat ON tool_results (chat_id, id)",
    # Сводка старой части чата: покрывает сообщения с номером до upto включительно.
    "CREATE TABLE IF NOT EXISTS chat_summaries (chat_id TEXT PRIMARY KEY, text TEXT NOT NULL, upto INTEGER NOT NULL, "
    "version INTEGER NOT NULL, tainted INTEGER NOT NULL, created REAL NOT NULL)",
    # Долговременная память: только то, что пользователь сам велел запомнить. norm — текст для поиска дубликатов.
    "CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, "
    "norm TEXT NOT NULL UNIQUE, category TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, "
    "source TEXT NOT NULL, chat_id TEXT NOT NULL DEFAULT '', confidence TEXT NOT NULL, "
    "status TEXT NOT NULL DEFAULT 'active', meta TEXT NOT NULL DEFAULT '{}')",
    "CREATE INDEX IF NOT EXISTS memories_category ON memories (category, updated)",
    # Вектор записи памяти; digest — от какого текста. Удаляется вместе с записью.
    "CREATE TABLE IF NOT EXISTS memory_vectors (memory_id INTEGER PRIMARY KEY, model TEXT NOT NULL, "
    "digest TEXT NOT NULL, vector BLOB NOT NULL)",
    # Сложные задачи: request — слова пользователя, origin — последнее сообщение чата до задачи, state — план, шаги,
    # бюджет, отметки Trust и прочее состояние выполнения (JSON). Удаляются вместе с чатом.
    "CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, status TEXT NOT NULL, "
    "created REAL NOT NULL, updated REAL NOT NULL, origin INTEGER NOT NULL, request TEXT NOT NULL, "
    "state TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS tasks_chat ON tasks (chat_id, created)",
    # События задачи для показа хода: только понятные описания, без аргументов, результатов и рассуждений модели.
    "CREATE TABLE IF NOT EXISTS task_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, "
    "at REAL NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS task_events_task ON task_events (task_id, id)",
)

# Колонки, появившиеся после первой версии: CREATE TABLE IF NOT EXISTS старую таблицу не меняет. Только
# добавление и только с пустым значением по умолчанию: прежние строки и прежний сервер продолжают работать.
ADDED_COLUMNS = {
    "notes": {"shared": "INTEGER DEFAULT 0"},
    "reminders": {"repeat": "TEXT DEFAULT ''", "series": "INTEGER", "clock": "TEXT DEFAULT ''"},
}


def _migrate(db: sqlite3.Connection) -> None:
    for table, columns in ADDED_COLUMNS.items():
        present = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name not in present:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")  # схема меняется целиком или не меняется вовсе
            for statement in SCHEMA:
                db.execute(statement)
            _migrate(db)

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
