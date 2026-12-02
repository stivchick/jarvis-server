"""Контекст чата между сообщениями: результаты инструментов и сводка старой части беседы.

Всё привязано к чату и удаляется вместе с ним (ChatStore._delete). Сохранённое не становится доверенным: у
результата остаётся отметка untrusted, а отметки Trust живут в самом чате и отсюда не читаются."""

import json
import time
from dataclasses import dataclass
from typing import Any

from assistant.storage.db import Database

MAX_RESULT_CHARS = 20_000         # одного результата; дальше — обрезано с пометкой
MAX_RESULTS_PER_CHAT = 40
MAX_CHAT_RESULT_CHARS = 200_000   # всех результатов одного чата
RESULT_DAYS = 30


@dataclass(frozen=True)
class Result:
    id: int
    tool: str
    created: float
    about: str      # аргументы из журнала (пути, имена, параметры), JSON
    source: str     # путь или адрес, если есть
    content: str
    size: int       # исходный размер до обрезки
    cut: bool
    untrusted: bool
    private: bool


@dataclass(frozen=True)
class Summary:
    text: str
    upto: int       # последний номер сообщения, вошедшего в сводку
    version: int
    tainted: bool


def as_text(output: Any) -> tuple[str, str]:
    """Текстовое представление результата и его вид. Байты (картинки, звук) не сохраняются."""
    if isinstance(output, (bytes, bytearray)):
        return "(двоичные данные не сохранены)", "binary"
    if isinstance(output, str):
        return output, "text"
    return json.dumps(output, ensure_ascii=False, default=str), "json"


class ContextStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    # ---------- результаты инструментов ----------

    def add_results(self, chat_id: str, results: list[dict[str, Any]]) -> None:
        """Только в существующий чат: удалённый за время ответа не получает строк-сирот."""
        if not results:
            return
        now = time.time()
        with self._db.connect() as db:
            if not db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                return
            for item in results:
                content = item["content"]
                db.execute(
                    "INSERT INTO tool_results (chat_id, tool, created, about, source, kind, content, size, cut, "
                    "untrusted, private) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (chat_id, item["tool"], now, item.get("about", "{}"), item.get("source", ""),
                     item.get("kind", "text"), content[:MAX_RESULT_CHARS], len(content),
                     int(len(content) > MAX_RESULT_CHARS), int(item.get("untrusted", False)),
                     int(item.get("private", False))))
            self._prune(db, chat_id, now)

    @staticmethod
    def _prune(db, chat_id: str, now: float) -> None:
        """Старше срока, сверх числа и сверх объёма — самые давние уходят первыми."""
        db.execute("DELETE FROM tool_results WHERE created < ?", (now - RESULT_DAYS * 86400,))
        rows = db.execute("SELECT id, length(content) AS chars FROM tool_results WHERE chat_id = ? ORDER BY id DESC",
                          (chat_id,)).fetchall()
        total, dropped = 0, []
        for number, row in enumerate(rows):
            total += row["chars"]
            if number >= MAX_RESULTS_PER_CHAT or (total > MAX_CHAT_RESULT_CHARS and number > 0):
                dropped.append((row["id"],))
        db.executemany("DELETE FROM tool_results WHERE id = ?", dropped)

    def results(self, chat_id: str) -> list[Result]:
        """Новые первыми."""
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM tool_results WHERE chat_id = ? ORDER BY id DESC", (chat_id,)).fetchall()
        return [self._result(row) for row in rows]

    def result(self, chat_id: str, result_id: int) -> Result | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM tool_results WHERE chat_id = ? AND id = ?",
                             (chat_id, int(result_id))).fetchone()
        return self._result(row) if row else None

    @staticmethod
    def _result(row) -> Result:
        return Result(row["id"], row["tool"], row["created"], row["about"], row["source"], row["content"],
                      row["size"], bool(row["cut"]), bool(row["untrusted"]), bool(row["private"]))

    # ---------- сводка ----------

    def summary(self, chat_id: str) -> Summary | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM chat_summaries WHERE chat_id = ?", (chat_id,)).fetchone()
        return Summary(row["text"], row["upto"], row["version"], bool(row["tainted"])) if row else None

    def set_summary(self, chat_id: str, text: str, upto: int, tainted: bool) -> bool:
        """Только вперёд: сводка, составленная параллельно по более раннему месту, не затирает новую. Отметка о
        чужом тексте не снимается никогда. False — не сохранено."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                return False
            old = db.execute("SELECT * FROM chat_summaries WHERE chat_id = ?", (chat_id,)).fetchone()
            if old and old["upto"] >= upto:
                return False
            db.execute("INSERT OR REPLACE INTO chat_summaries VALUES (?, ?, ?, ?, ?, ?)",
                       (chat_id, text, upto, (old["version"] if old else 0) + 1,
                        int(tainted or bool(old and old["tainted"])), time.time()))
        return True

    def cleanup(self) -> None:
        """При запуске: строки чатов, которых больше нет (например, база старой версии чистила только messages)."""
        with self._db.connect() as db:
            for table in ("tool_results", "chat_summaries"):
                db.execute(f"DELETE FROM {table} WHERE chat_id NOT IN (SELECT id FROM chats)")
