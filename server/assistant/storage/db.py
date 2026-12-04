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
    # Автоматизации (server/PROACTIVE.md): request — слова пользователя, spec — что делать, trigger — когда (JSON),
    # consent — версия и способ согласия. next_at — следующий срок (Unix time); у повторяющихся считается по календарю.
    "CREATE TABLE IF NOT EXISTS automations (id TEXT PRIMARY KEY, title TEXT NOT NULL, request TEXT NOT NULL, "
    "kind TEXT NOT NULL, spec TEXT NOT NULL, trigger TEXT NOT NULL, tz TEXT NOT NULL, misfire TEXT NOT NULL, "
    "grace INTEGER NOT NULL, only_changes INTEGER NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL, "
    "version INTEGER NOT NULL, consent TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, next_at REAL, "
    "last_at REAL NOT NULL DEFAULT 0, last_run TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', "
    "client_key TEXT UNIQUE)",
    "CREATE INDEX IF NOT EXISTS automations_due ON automations (status, next_at)",
    # Один запуск: fire_key — ключ срабатывания (версия и срок, событие или ручной запуск); повтор того же отсекается.
    # task_id — сложная задача этого запуска (её id совпадает с id запуска: связь восстановима после сбоя).
    "CREATE TABLE IF NOT EXISTS automation_runs (id TEXT PRIMARY KEY, automation_id TEXT NOT NULL, "
    "version INTEGER NOT NULL, fire_key TEXT NOT NULL, origin TEXT NOT NULL, planned REAL NOT NULL, "
    "created REAL NOT NULL, status TEXT NOT NULL, task_id TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', "
    "result TEXT NOT NULL DEFAULT '', digest TEXT NOT NULL DEFAULT '', model INTEGER NOT NULL DEFAULT 0, "
    "tokens INTEGER NOT NULL DEFAULT 0, finished REAL NOT NULL DEFAULT 0, event TEXT NOT NULL DEFAULT '{}', "
    "UNIQUE (automation_id, fire_key))",
    "CREATE INDEX IF NOT EXISTS automation_runs_status ON automation_runs (status, automation_id)",
    # Состояние наблюдаемого источника: последнее значение, отпечаток, ошибки подряд, когда проверять снова.
    "CREATE TABLE IF NOT EXISTS monitor_state (automation_id TEXT PRIMARY KEY, version INTEGER NOT NULL, "
    "checked REAL NOT NULL, errors INTEGER NOT NULL, retry_at REAL NOT NULL, data TEXT NOT NULL)",
    # Уведомления для ПК и телефона: key отсекает повторы одного события, id — курсор для клиентов.
    "CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, "
    "category TEXT NOT NULL, at REAL NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, level TEXT NOT NULL, "
    "automation_id TEXT NOT NULL, run_id TEXT NOT NULL, task_id TEXT NOT NULL, chat_id TEXT NOT NULL, "
    "action TEXT NOT NULL, read INTEGER NOT NULL, private INTEGER NOT NULL)",
    # Суточный расход автоматизаций (обращения к Gemini, новые задачи, проверки сайтов) и настройки проактивности.
    "CREATE TABLE IF NOT EXISTS proactive_usage (day TEXT NOT NULL, kind TEXT NOT NULL, used INTEGER NOT NULL, "
    "PRIMARY KEY (day, kind))",
    "CREATE TABLE IF NOT EXISTS proactive_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # Подключения внешних сервисов (server/INTEGRATIONS.md): только сведения, без токенов — те в хранилище Windows.
    # epoch меняется при каждом подключении: кнопка, показанная до переподключения, после него не выполнится.
    "CREATE TABLE IF NOT EXISTS integrations (id TEXT PRIMARY KEY, provider TEXT NOT NULL, status TEXT NOT NULL, "
    "account_id TEXT NOT NULL DEFAULT '', account_name TEXT NOT NULL DEFAULT '', scopes TEXT NOT NULL DEFAULT '[]', "
    "settings TEXT NOT NULL DEFAULT '{}', epoch TEXT NOT NULL DEFAULT '', connected_at REAL NOT NULL DEFAULT 0, "
    "last_ok REAL NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '', error_at REAL NOT NULL DEFAULT 0, "
    "version INTEGER NOT NULL DEFAULT 1, updated REAL NOT NULL DEFAULT 0)",
    # Счётчики обращений к сервисам по дням: число, ошибки, время. Без содержимого писем и аргументов.
    "CREATE TABLE IF NOT EXISTS integration_usage (day TEXT NOT NULL, provider TEXT NOT NULL, calls INTEGER NOT NULL, "
    "errors INTEGER NOT NULL, ms INTEGER NOT NULL, PRIMARY KEY (day, provider))",
    # Инструменты MCP-серверов: отпечаток схемы и описания; approved — отпечаток, который пользователь разрешил.
    # Изменившийся инструмент скрыт, пока его не разрешат снова.
    "CREATE TABLE IF NOT EXISTS mcp_tools (server TEXT NOT NULL, name TEXT NOT NULL, fingerprint TEXT NOT NULL, "
    "approved TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 0, read INTEGER NOT NULL DEFAULT 0, "
    "about TEXT NOT NULL DEFAULT '', schema TEXT NOT NULL DEFAULT '{}', problem TEXT NOT NULL DEFAULT '', "
    "seen REAL NOT NULL, PRIMARY KEY (server, name))",
    "CREATE TABLE IF NOT EXISTS mcp_servers (id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, "
    "updated REAL NOT NULL DEFAULT 0)",
    # Визуальные вложения (server/VISION.md): только метаданные — сами изображения в папке vision (DPAPI), не здесь.
    # number — «Изображение N» в чате (с отправки); message_id — сообщение пользователя; удаляются вместе с чатом.
    "CREATE TABLE IF NOT EXISTS vision_attachments (id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, "
    "message_id INTEGER NOT NULL DEFAULT 0, number INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, "
    "mime TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL, size INTEGER NOT NULL, created REAL NOT NULL, "
    "expires REAL NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL, task_id TEXT NOT NULL DEFAULT '', "
    "encrypted INTEGER NOT NULL, sends INTEGER NOT NULL DEFAULT 0, digest TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX IF NOT EXISTS vision_attachments_chat ON vision_attachments (chat_id, number)",
    # Учёт JARVIS Live по дням: секунды соединения, отправленного и полученного звука, кадры, токены, сессии, ошибки.
    "CREATE TABLE IF NOT EXISTS live_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS live_usage (day TEXT NOT NULL, kind TEXT NOT NULL, value INTEGER NOT NULL, "
    "PRIMARY KEY (day, kind))",
    # Учёт Vision по дням: изображения, байты, мультимодальные запросы, токены из usage_metadata. Без содержимого.
    "CREATE TABLE IF NOT EXISTS vision_usage (day TEXT NOT NULL, kind TEXT NOT NULL, value INTEGER NOT NULL, "
    "PRIMARY KEY (day, kind))",
    "CREATE TABLE IF NOT EXISTS vision_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # Последние результаты поиска чата (storage/searches.py): «открой второе» — по сохранённому списку.
    "CREATE TABLE IF NOT EXISTS search_results (id TEXT PRIMARY KEY, chat TEXT NOT NULL, kind TEXT NOT NULL, "
    "query TEXT NOT NULL, source TEXT NOT NULL, items TEXT NOT NULL, shown INTEGER NOT NULL, created REAL NOT NULL)",
    # File Hub (server/FILES.md): история передач ПК <-> телефон, только метаданные. upload — секретный номер
    # незавершённой загрузки с телефона, temp — её временный файл (удаляется при отмене, ошибке и по сроку).
    "CREATE TABLE IF NOT EXISTS transfers (id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, "
    "name TEXT NOT NULL, size INTEGER NOT NULL, received INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, "
    "path TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL, upload TEXT NOT NULL DEFAULT '', "
    "temp TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX IF NOT EXISTS transfers_upload ON transfers (upload)",
    # Персональный профиль (server/INTELLIGENCE.md): pref, alias, project, quick. value — JSON.
    "CREATE TABLE IF NOT EXISTS profile (kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, "
    "position INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL, PRIMARY KEY (kind, key))",
    # Счётчики поручений самому Джарвису (какие программы и сценарии он открывал): без текстов и наблюдения за ПК.
    "CREATE TABLE IF NOT EXISTS usage (tool TEXT NOT NULL, target TEXT NOT NULL, count INTEGER NOT NULL, "
    "last REAL NOT NULL, PRIMARY KEY (tool, target))",
    # JARVIS Studio (server/STUDIO.md): созданные материалы и их версии. spec — проверенная спецификация (JSON), по
    # ней материал правится и экспортируется без модели; path — файл на ПК (клиентам и модели не отдаётся).
    "CREATE TABLE IF NOT EXISTS studio_items (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
    "format TEXT NOT NULL, kind TEXT NOT NULL, chat_id TEXT NOT NULL DEFAULT '', research TEXT NOT NULL DEFAULT '', "
    "parent INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1, path TEXT NOT NULL, size INTEGER NOT NULL, "
    "count INTEGER NOT NULL DEFAULT 0, checks TEXT NOT NULL DEFAULT '{}', spec TEXT NOT NULL DEFAULT '{}', "
    "created REAL NOT NULL, updated REAL NOT NULL, hidden INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS studio_versions (item INTEGER NOT NULL, version INTEGER NOT NULL, path TEXT NOT NULL, "
    "size INTEGER NOT NULL, count INTEGER NOT NULL DEFAULT 0, spec TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', "
    "created REAL NOT NULL, PRIMARY KEY (item, version))",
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
