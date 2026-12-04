"""История File Hub: передачи ПК → телефон и телефон → ПК. Только метаданные (имя, размер, статус, путь на ПК),
копий файлов здесь нет. Незавершённая загрузка с телефона — та же запись со статусом sending и временным файлом."""

import secrets
import sqlite3
import time
from typing import Any

from assistant.storage.db import Database

TO_PHONE, TO_PC = "to_phone", "to_pc"
# ready — ссылка готова; downloading — телефон забирает; sending — телефон отправляет; done; cancelled; error.
STATUSES = ("ready", "downloading", "sending", "done", "cancelled", "error")
MAX_ITEMS = 200


def _item(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "direction": row["direction"], "name": row["name"], "size": row["size"],
            "received": row["received"], "status": row["status"], "path": row["path"], "created": int(row["created"]),
            "updated": int(row["updated"]), "error": row["error"]}


class TransferStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def _trim(self, db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM transfers WHERE status NOT IN ('sending') AND id NOT IN "
                   "(SELECT id FROM transfers ORDER BY created DESC, id DESC LIMIT ?)", (MAX_ITEMS,))

    def outgoing(self, name: str, size: int, path: str) -> int:
        """ПК → телефон: ссылка готова. Сбой записи не мешает самой передаче."""
        now = time.time()
        try:
            with self._db.connect() as db:
                new = db.execute("INSERT INTO transfers (direction, name, size, received, status, path, created, "
                                 "updated, upload, temp, error) VALUES (?, ?, ?, 0, 'ready', ?, ?, ?, '', '', '')",
                                 (TO_PHONE, name, size, path, now, now)).lastrowid
                self._trim(db)
                return int(new)
        except sqlite3.Error:
            return 0

    def incoming(self, name: str, size: int, folder: str, temp: str) -> tuple[int, str]:
        """Телефон → ПК: запись и секретный номер загрузки для частей (в URL, не угадать)."""
        now = time.time()
        upload = secrets.token_urlsafe(18)
        with self._db.connect() as db:
            new = db.execute("INSERT INTO transfers (direction, name, size, received, status, path, created, updated, "
                             "upload, temp, error) VALUES (?, ?, ?, 0, 'sending', ?, ?, ?, ?, ?, '')",
                             (TO_PC, name, size, folder, now, now, upload, temp)).lastrowid
            self._trim(db)
        return int(new), upload

    def by_upload(self, upload: str) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM transfers WHERE upload = ? AND upload != ''", (upload,)).fetchone()
        return {**_item(row), "temp": row["temp"]} if row else None

    def get(self, transfer: int) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM transfers WHERE id = ?", (int(transfer),)).fetchone()
        return _item(row) if row else None

    def progress(self, transfer: int, received: int) -> None:
        with self._db.connect() as db:
            db.execute("UPDATE transfers SET received = ?, updated = ? WHERE id = ?",
                       (received, time.time(), int(transfer)))

    def finish(self, transfer: int, status: str, path: str = "", error: str = "") -> None:
        """Итог: путь — настоящий путь сохранённого файла; номер загрузки и временный файл больше не нужны."""
        assert status in STATUSES
        with self._db.connect() as db:
            db.execute("UPDATE transfers SET status = ?, path = CASE WHEN ? != '' THEN ? ELSE path END, error = ?, "
                       "updated = ?, upload = CASE WHEN ? IN ('done', 'cancelled', 'error') THEN '' ELSE upload END, "
                       "temp = CASE WHEN ? IN ('done', 'cancelled', 'error') THEN '' ELSE temp END WHERE id = ?",
                       (status, path, path, error[:200], time.time(), status, status, int(transfer)))

    def mark(self, transfer: int, status: str) -> bool:
        """Статус передачи на телефон: downloading (ссылку забрали) или done/error (сообщил телефон). Завершённая
        передача обратно не открывается."""
        assert status in STATUSES
        with self._db.connect() as db:
            return db.execute("UPDATE transfers SET status = ?, updated = ? WHERE id = ? AND direction = ? AND "
                              "status IN ('ready', 'downloading')",
                              (status, time.time(), int(transfer), TO_PHONE)).rowcount > 0

    def stale(self, older: float) -> list[dict[str, Any]]:
        """Загрузки с телефона, которые давно не продолжались: их временные файлы удаляются."""
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM transfers WHERE status = 'sending' AND updated < ?",
                              (time.time() - older,)).fetchall()
        return [{**_item(row), "temp": row["temp"]} for row in rows]

    def all(self, direction: str = "", limit: int = 50) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            if direction:
                rows = db.execute("SELECT * FROM transfers WHERE direction = ? ORDER BY created DESC, id DESC LIMIT ?",
                                  (direction, limit)).fetchall()
            else:
                rows = db.execute("SELECT * FROM transfers ORDER BY created DESC, id DESC LIMIT ?",
                                  (limit,)).fetchall()
        return [_item(row) for row in rows]

    def last_received(self) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM transfers WHERE direction = ? AND status = 'done' "
                             "ORDER BY updated DESC, id DESC LIMIT 1", (TO_PC,)).fetchone()
        return _item(row) if row else None
