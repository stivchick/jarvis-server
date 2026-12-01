"""Правила «если… то…». Публичных инструментов здесь нет: только хранение."""

import json
import time
from dataclasses import dataclass
from typing import Any

from assistant.errors import ToolError
from assistant.storage.db import Database

MAX_RULES = 20


@dataclass(frozen=True)
class Rule:
    id: int
    kind: str             # time, sensor, download
    spec: dict[str, Any]  # условие и что сказать
    created: float
    fired: float          # когда сработало в последний раз, 0 — ещё ни разу
    armed: bool           # False — сработало и ждёт, пока значение вернётся в норму


class RuleStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, kind: str, spec: dict[str, Any]) -> int:
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")  # два нажатия сразу не обойдут предел
            if db.execute("SELECT COUNT(*) FROM rules").fetchone()[0] >= MAX_RULES:
                raise ToolError(f"Уже есть {MAX_RULES} триггеров, это предел. Удалите ненужный.")
            return db.execute("INSERT INTO rules (kind, spec, created) VALUES (?, ?, ?)",
                              (kind, json.dumps(spec, ensure_ascii=False), time.time())).lastrowid

    def all(self) -> list[Rule]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM rules ORDER BY id").fetchall()
        return [Rule(r["id"], r["kind"], json.loads(r["spec"]), r["created"], r["fired"], bool(r["armed"]))
                for r in rows]

    def remove(self, rule_id: int) -> bool:
        with self._db.connect() as db:
            return db.execute("DELETE FROM rules WHERE id = ?", (rule_id,)).rowcount > 0

    def mark(self, rule_id: int, fired: float, armed: bool) -> None:
        with self._db.connect() as db:
            db.execute("UPDATE rules SET fired = ?, armed = ? WHERE id = ?", (fired, int(armed), rule_id))
