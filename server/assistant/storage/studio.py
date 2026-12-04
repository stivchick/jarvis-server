"""Материалы Studio и их версии (server/STUDIO.md). Только метаданные, проверенная спецификация и путь к файлу."""

import json
import time
from typing import Any

from assistant.storage.db import Database

MAX_ITEMS = 300
MAX_VERSIONS = 20


def _item(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["checks"] = json.loads(item.get("checks") or "{}")
    item["spec"] = json.loads(item.get("spec") or "{}")
    return item


class StudioStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, title: str, fmt: str, kind: str, chat: str, research: str, path: str, size: int, count: int,
            checks: dict[str, Any], spec: dict[str, Any], parent: int = 0) -> dict[str, Any]:
        now = time.time()
        raw = json.dumps(spec, ensure_ascii=False)
        with self._db.connect() as db:
            cursor = db.execute(
                "INSERT INTO studio_items (title, format, kind, chat_id, research, parent, version, path, size, count, "
                "checks, spec, created, updated) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)",
                (title, fmt, kind, chat, research, parent, path, size, count, json.dumps(checks, ensure_ascii=False),
                 raw, now, now))
            item = cursor.lastrowid
            db.execute("INSERT INTO studio_versions (item, version, path, size, count, spec, note, created) "
                       "VALUES (?, 1, ?, ?, ?, ?, ?, ?)", (item, path, size, count, raw, "создан", now))
            db.execute("UPDATE studio_items SET hidden = 1 WHERE id NOT IN (SELECT id FROM studio_items "
                       "ORDER BY updated DESC LIMIT ?)", (MAX_ITEMS,))
        return self.get(item)

    def new_version(self, item: int, path: str, size: int, count: int, checks: dict[str, Any], spec: dict[str, Any],
                    note: str, title: str) -> dict[str, Any]:
        now = time.time()
        raw = json.dumps(spec, ensure_ascii=False)
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("SELECT version FROM studio_items WHERE id = ?", (item,)).fetchone()["version"] + 1
            db.execute("UPDATE studio_items SET version = ?, path = ?, size = ?, count = ?, checks = ?, spec = ?, "
                       "title = ?, updated = ?, hidden = 0 WHERE id = ?",
                       (version, path, size, count, json.dumps(checks, ensure_ascii=False), raw, title, now, item))
            db.execute("INSERT INTO studio_versions (item, version, path, size, count, spec, note, created) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (item, version, path, size, count, raw, note[:200], now))
            db.execute("DELETE FROM studio_versions WHERE item = ? AND version <= ?", (item, version - MAX_VERSIONS))
        return self.get(item)

    def get(self, item: int) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM studio_items WHERE id = ?", (item,)).fetchone()
        return _item(row) if row else None

    def versions(self, item: int) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT version, path, size, count, note, created FROM studio_versions WHERE item = ? "
                              "ORDER BY version DESC", (item,)).fetchall()
        return [dict(r) for r in rows]

    def version(self, item: int, version: int) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM studio_versions WHERE item = ? AND version = ?",
                             (item, version)).fetchone()
        if not row:
            return None
        found = dict(row)
        found["spec"] = json.loads(found["spec"] or "{}")
        return found

    def recent(self, kind: str = "", limit: int = 50, research: str = "") -> list[dict[str, Any]]:
        query, args = "SELECT * FROM studio_items WHERE hidden = 0", []
        if kind:
            query += " AND kind = ?"
            args.append(kind)
        if research:
            query += " AND research = ?"
            args.append(research)
        query += " ORDER BY updated DESC LIMIT ?"
        args.append(max(1, min(200, limit)))
        with self._db.connect() as db:
            rows = db.execute(query, args).fetchall()
        return [_item(r) for r in rows]

    def hide(self, item: int) -> bool:
        """Убрать из списка (файл на диске остаётся: удаление — только через корзину и кнопку)."""
        with self._db.connect() as db:
            return db.execute("UPDATE studio_items SET hidden = 1 WHERE id = ?", (item,)).rowcount > 0
