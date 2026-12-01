"""Сценарии: имя и список шагов. Что может быть шагом, решает tools/scenarios.py."""

import json
import time
from typing import Any

from assistant.errors import ToolError
from assistant.storage.db import Database

MAX_SCENARIOS = 30

Step = dict[str, Any]


def key(name: str) -> str:
    return " ".join(str(name).casefold().replace("ё", "е").split())


class ScenarioStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(self, name: str, steps: list[Step]) -> bool:
        """True — создан новый, False — заменён прежний с тем же именем."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            exists = db.execute("SELECT 1 FROM scenarios WHERE key = ?", (key(name),)).fetchone() is not None
            if not exists and db.execute("SELECT COUNT(*) FROM scenarios").fetchone()[0] >= MAX_SCENARIOS:
                raise ToolError(f"Уже есть {MAX_SCENARIOS} сценариев, это предел. Удалите ненужный.")
            db.execute("INSERT INTO scenarios (key, name, steps, updated) VALUES (?, ?, ?, ?) ON CONFLICT (key) "
                       "DO UPDATE SET name = excluded.name, steps = excluded.steps, updated = excluded.updated",
                       (key(name), name, json.dumps(steps, ensure_ascii=False), time.time()))
        return not exists

    def get(self, name: str) -> tuple[str, list[Step]] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM scenarios WHERE key = ?", (key(name),)).fetchone()
        return (row["name"], json.loads(row["steps"])) if row else None

    def all(self) -> list[tuple[str, list[Step]]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM scenarios ORDER BY name").fetchall()
        return [(row["name"], json.loads(row["steps"])) for row in rows]

    def remove(self, name: str) -> bool:
        with self._db.connect() as db:
            return db.execute("DELETE FROM scenarios WHERE key = ?", (key(name),)).rowcount > 0
