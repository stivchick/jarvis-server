"""Долговременная память: записи о пользователе, общие для всех чатов. Пишется только по слову пользователя
(инструмент remember под Policy) или его действием во вкладке «Память». Поиск и векторы — в tools/memory.py."""

import hashlib
import json
import re
import sqlite3
import time
from array import array
from typing import Any

from assistant.errors import ToolError
from assistant.storage.db import Database

CATEGORIES = {
    "profile": "О пользователе",
    "preferences": "Предпочтения",
    "projects": "Проекты",
    "facts": "Факты",
    "decisions": "Решения",
    "instructions": "Постоянные указания",
    "other": "Прочее",
}
SOURCES = {"chat": "сказано в чате", "button": "подтверждено кнопкой", "ui": "добавлено во вкладке «Память»"}
ACTIVE, OUTDATED = "active", "outdated"  # outdated — есть более новая похожая запись; удаляет только пользователь
MAX_TEXT_CHARS = 500
MAX_MEMORIES = 1000

_NOT_WORD = re.compile(r"[\W_]+")


def normalize(text: str) -> str:
    """Для сравнения дубликатов: регистр, ё, знаки и лишние пробелы не важны."""
    return " ".join(_NOT_WORD.sub(" ", text.casefold().replace("ё", "е")).split())


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def clean_text(text: Any) -> str:
    """Одна строка без служебных знаков: запись не изобразит заголовок или новую строку списка в контексте."""
    flat = " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())
    if not flat:
        raise ToolError("Что запомнить — не сказано.")
    if len(flat) > MAX_TEXT_CHARS:
        raise ToolError(f"Слишком длинно для памяти: до {MAX_TEXT_CHARS} символов. Скажите короче.")
    return flat


def check_category(category: Any) -> str:
    category = str(category or "other").strip().lower()
    if category not in CATEGORIES:
        raise ToolError(f"Такой категории нет. Есть: {', '.join(CATEGORIES)}.")
    return category


def item(row: sqlite3.Row) -> dict[str, Any]:
    meta = json.loads(row["meta"] or "{}")
    return {"id": row["id"], "text": row["text"], "category": row["category"],
            "category_title": CATEGORIES.get(row["category"], row["category"]), "created": int(row["created"]),
            "updated": int(row["updated"]), "source": row["source"],
            "source_title": SOURCES.get(row["source"], row["source"]), "confidence": row["confidence"],
            "status": row["status"], "outdated": row["status"] == OUTDATED,
            **({"newer": meta["newer"]} if meta.get("newer") else {})}


class MemoryStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, text: str, category: str, source: str, chat_id: str = "",
            confidence: str = "") -> tuple[dict[str, Any], bool]:
        """Запись и True либо уже существующая такая же и False: дубликатов не бывает (norm UNIQUE)."""
        text, category = clean_text(text), check_category(category)
        norm = normalize(text)
        if not norm:
            raise ToolError("Что запомнить — не сказано.")
        now = time.time()
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            same = db.execute("SELECT * FROM memories WHERE norm = ?", (norm,)).fetchone()
            if same:
                return item(same), False
            if db.execute("SELECT COUNT(*) FROM memories").fetchone()[0] >= MAX_MEMORIES:
                raise ToolError(f"Память заполнена ({MAX_MEMORIES} записей). Удалите ненужное во вкладке «Память».")
            new_id = db.execute(
                "INSERT INTO memories (text, norm, category, created, updated, source, chat_id, confidence, status, "
                "meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}')",
                (text, norm, category, now, now, source, chat_id, confidence or source, ACTIVE)).lastrowid
            return item(db.execute("SELECT * FROM memories WHERE id = ?", (new_id,)).fetchone()), True

    def get(self, memory_id: int) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM memories WHERE id = ?", (int(memory_id),)).fetchone()
        return item(row) if row else None

    def many(self, ids: list[int]) -> list[dict[str, Any]]:
        found = [self.get(number) for number in dict.fromkeys(int(i) for i in ids)]
        return [entry for entry in found if entry]

    def all(self, category: str = "") -> list[dict[str, Any]]:
        """Новые первыми."""
        with self._db.connect() as db:
            if category:
                rows = db.execute("SELECT * FROM memories WHERE category = ? ORDER BY updated DESC, id DESC",
                                  (category,)).fetchall()
            else:
                rows = db.execute("SELECT * FROM memories ORDER BY updated DESC, id DESC").fetchall()
        return [item(row) for row in rows]

    def count(self) -> int:
        with self._db.connect() as db:
            return db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]

    def update(self, memory_id: int, text: str | None = None, category: str | None = None) -> dict[str, Any]:
        """Изменённый текст — уже другой вектор: прежний удаляется в той же транзакции."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM memories WHERE id = ?", (int(memory_id),)).fetchone()
            if row is None:
                raise ToolError("Такой записи в памяти нет.")
            new_text = clean_text(text) if text is not None else row["text"]
            new_category = check_category(category) if category is not None else row["category"]
            norm = normalize(new_text)
            if not norm:
                raise ToolError("Текст записи пустой.")
            clash = db.execute("SELECT id FROM memories WHERE norm = ? AND id != ?", (norm, row["id"])).fetchone()
            if clash:
                raise ToolError(f"Такая запись уже есть: №{clash['id']}.")
            db.execute("UPDATE memories SET text = ?, norm = ?, category = ?, updated = ?, status = ?, meta = '{}' "
                       "WHERE id = ?", (new_text, norm, new_category, time.time(), ACTIVE, row["id"]))
            if norm != row["norm"]:
                db.execute("DELETE FROM memory_vectors WHERE memory_id = ?", (row["id"],))
            return item(db.execute("SELECT * FROM memories WHERE id = ?", (row["id"],)).fetchone())

    def mark_outdated(self, ids: list[int], newer: int) -> None:
        """Пометка, а не удаление: устаревшее ли — решает пользователь."""
        with self._db.connect() as db:
            db.executemany("UPDATE memories SET status = ?, meta = ? WHERE id = ? AND id != ?",
                           [(OUTDATED, json.dumps({"newer": newer}), int(i), newer) for i in ids])

    def delete(self, ids: list[int]) -> int:
        """Запись и её вектор — одной транзакцией: удалённое не найдётся и поиском по смыслу."""
        numbers = [(int(i),) for i in dict.fromkeys(ids)]
        with self._db.connect() as db:
            db.executemany("DELETE FROM memory_vectors WHERE memory_id = ?", numbers)
            return sum(db.execute("DELETE FROM memories WHERE id = ?", number).rowcount for number in numbers)

    def ids_in(self, category: str = "") -> list[int]:
        return [entry["id"] for entry in self.all(category)]

    # ---------- векторы ----------

    def vectors(self, model: str) -> list[tuple[dict[str, Any], array]]:
        """Только у существующих записей и только к их нынешнему тексту."""
        with self._db.connect() as db:
            rows = db.execute("SELECT m.*, v.vector, v.digest FROM memories m JOIN memory_vectors v "
                              "ON v.memory_id = m.id WHERE v.model = ?", (model,)).fetchall()
        found = []
        for row in rows:
            if row["digest"] != digest(row["text"]):
                continue
            vector = array("f")
            vector.frombytes(row["vector"])
            found.append((item(row), vector))
        return found

    def missing_vectors(self, model: str, limit: int) -> list[tuple[int, str]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT id, text FROM memories WHERE id NOT IN "
                              "(SELECT memory_id FROM memory_vectors WHERE model = ?) ORDER BY id LIMIT ?",
                              (model, limit)).fetchall()
        return [(row["id"], row["text"]) for row in rows]

    def set_vector(self, memory_id: int, text: str, model: str, vector: list[float]) -> None:
        """Только если запись ещё есть и её текст не менялся, пока считался вектор."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT text FROM memories WHERE id = ?", (int(memory_id),)).fetchone()
            if row is None or row["text"] != text:
                return
            db.execute("INSERT OR REPLACE INTO memory_vectors VALUES (?, ?, ?, ?)",
                       (int(memory_id), model, digest(text), array("f", vector).tobytes()))

    def forget_other_models(self, model: str) -> None:
        with self._db.connect() as db:
            db.execute("DELETE FROM memory_vectors WHERE model != ?", (model,))

    def cleanup(self) -> None:
        """Векторы без записи (после сбоя или старой версии) не хранятся."""
        with self._db.connect() as db:
            db.execute("DELETE FROM memory_vectors WHERE memory_id NOT IN (SELECT id FROM memories)")
