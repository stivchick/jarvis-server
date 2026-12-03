"""Временное хранение визуальных вложений.

Где: папка vision рядом с базой (server/vision): не пользовательские папки из config.json, не fronted/, не «Файлы».
Файловые инструменты и проводник туда не ходят (guard.py закрывает папку сервера). Имя файла — случайный id, исходное
имя не сохраняется нигде. В SQLite — только метаданные (размеры, источник, срок, статус), без пикселей и без текста.

Шифрование: в Windows содержимое шифруется DPAPI (CryptProtectData) для текущего пользователя Windows — другой
пользователь ПК или копия диска без входа в эту учётную запись его не прочтут, но любая программа, запущенная от
имени того же пользователя, — прочтёт. Если DPAPI недоступен, на диск ничего не пишется: изображение живёт только в
памяти процесса (после перезапуска его нет). Без шифрования на диск — только явный тестовый PlainForTests.

Срок: черновик (загружен, ещё не отправлен) — DRAFT_SECONDS; отправленное — пока включено «Сохранение визуальных
вложений» — до retention часов (по умолчанию 24), общий объём до MAX_STORE_BYTES (старые удаляются первыми). Если
сохранение выключено — файл удаляется сразу после ответа. Удаление — обычное удаление файла: это не гарантированное
затирание носителя (SSD, теневые копии)."""

import ctypes
import hashlib
import logging
import os
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from assistant.errors import ToolError
from assistant.storage.db import Database
from assistant.vision.images import Prepared

log = logging.getLogger(__name__)

SOURCES = ("upload", "gallery", "camera", "clipboard", "screen", "local_file")
DRAFT = "draft"        # загружено, ещё не отправлено в Gemini
SENT = "sent"          # отправлено с сообщением: доступно до срока
EXPIRED = "expired"    # срок вышел, файла нет
DELETED = "deleted"    # удалено пользователем или вместе с чатом, файла нет
DISCARDED = "discarded"  # сохранение выключено: файл удалён после ответа
GONE = (EXPIRED, DELETED, DISCARDED)
STATUS_TITLES = {DRAFT: "не отправлено", SENT: "доступно", EXPIRED: "срок хранения истёк",
                 DELETED: "удалено", DISCARDED: "не сохранялось после ответа"}
DRAFT_SECONDS = 30 * 60
DEFAULT_HOURS = 24
MAX_HOURS = 72
MAX_STORE_BYTES = 200 * 1024 * 1024
MAX_CHAT_IMAGES = 40          # строк на чат (включая удалённые) — старые строки чистятся
ID_CHARS = 24


class Dpapi:
    """CryptProtectData/CryptUnprotectData текущего пользователя Windows. Вне Windows — недоступно."""

    def __init__(self) -> None:
        self.available = False
        if os.name != "nt":
            return
        try:
            from ctypes import wintypes

            class Blob(ctypes.Structure):
                _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

            self._Blob = Blob
            crypt = ctypes.WinDLL("crypt32", use_last_error=True)
            self._protect, self._unprotect = crypt.CryptProtectData, crypt.CryptUnprotectData
            for fn in (self._protect, self._unprotect):
                fn.restype = wintypes.BOOL
            self._free = ctypes.WinDLL("kernel32").LocalFree
            self.available = True
        except (OSError, AttributeError):
            log.warning("DPAPI недоступен: изображения хранятся без шифрования")

    def _call(self, fn: Any, data: bytes) -> bytes:
        buffer = ctypes.create_string_buffer(data, len(data))
        source = self._Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        out = self._Blob()
        # CRYPTPROTECT_UI_FORBIDDEN = 1: никаких окон
        if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
            raise OSError(ctypes.get_last_error())
        try:
            return ctypes.string_at(out.data, out.size)
        finally:
            self._free(out.data)

    def protect(self, data: bytes) -> bytes:
        return self._call(self._protect, data)

    def unprotect(self, data: bytes) -> bytes:
        return self._call(self._unprotect, data)


class PlainForTests:
    """Явный тестовый backend: файлы без шифрования. В работе сервера не используется."""
    available = True
    encrypts = False

    @staticmethod
    def protect(data: bytes) -> bytes:
        return data

    @staticmethod
    def unprotect(data: bytes) -> bytes:
        return data


class VisionStore:
    def __init__(self, db: Database, folder: Path, clock: Callable[[], float] = time.time,
                 crypto: Dpapi | None = None) -> None:
        self._db = db
        self.folder = folder
        self._clock = clock
        self._crypto = crypto if crypto is not None else Dpapi()
        self._lock = threading.Lock()
        self._memory: dict[str, bytes] = {}  # без DPAPI: только в памяти, на диск не пишется
        folder.mkdir(parents=True, exist_ok=True)

    # ---------- настройки ----------

    def settings(self) -> dict[str, Any]:
        with self._db.connect() as db:
            rows = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM vision_settings")}
        hours = int(rows.get("hours", DEFAULT_HOURS)) if str(rows.get("hours", "")).isdigit() else DEFAULT_HOURS
        detail = rows.get("detail", "normal")
        return {"hours": max(1, min(MAX_HOURS, hours)), "detail": detail if detail in ("normal", "high") else "normal",
                "encrypted": self._encrypts(), "in_memory": not self._crypto.available}

    def _encrypts(self) -> bool:
        return bool(self._crypto.available and getattr(self._crypto, "encrypts", True))

    def update_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        values: dict[str, str] = {}
        if "hours" in changes:
            values["hours"] = str(max(1, min(MAX_HOURS, int(changes["hours"]))))
        if changes.get("detail") in ("normal", "high"):
            values["detail"] = str(changes["detail"])
        with self._db.connect() as db:
            for key, value in values.items():
                db.execute("INSERT INTO vision_settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET "
                           "value = excluded.value", (key, value))
        return self.settings()

    # ---------- запись ----------

    def _path(self, attachment_id: str) -> Path:
        if not attachment_id.isalnum() or len(attachment_id) != ID_CHARS:
            raise ToolError("Неверный номер вложения.")
        return self.folder / f"{attachment_id}.bin"

    def add(self, chat_id: str, image: Prepared, source: str) -> dict[str, Any]:
        """Черновик: принадлежит чату chat_id; в Gemini ещё не отправлялся."""
        if source not in SOURCES:
            source = "upload"
        if not chat_id:
            raise ToolError("Вложение относится к чату: нужен id чата.")
        attachment_id = secrets.token_hex(ID_CHARS // 2)
        path = self._path(attachment_id)
        if self._crypto.available:
            temp = path.with_suffix(".tmp")
            temp.write_bytes(self._crypto.protect(image.data))
            temp.replace(path)
        else:
            self._memory[attachment_id] = image.data
        now = self._clock()
        with self._db.connect() as db:
            db.execute("INSERT INTO vision_attachments (id, chat_id, message_id, number, source, mime, width, height, "
                       "size, created, expires, status, detail, task_id, encrypted, sends, digest) VALUES "
                       "(?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, 0, ?)",
                       (attachment_id, chat_id, source, image.mime, image.width, image.height, len(image.data), now,
                        now + DRAFT_SECONDS, DRAFT, image.detail, int(self._encrypts()),
                        hashlib.sha256(image.data).hexdigest()[:16]))
        self.count("images")
        self.count("bytes", len(image.data))
        self.sweep()
        return self.get(attachment_id, chat_id)

    def attach(self, chat_id: str, ids: list[str], keep: bool) -> list[dict[str, Any]]:
        """Отправка с сообщением: черновики этого чата получают номер «Изображение N» по порядку и срок хранения.
        Чужой чат, повтор, неизвестный или удалённый id — отказ целиком (ничего не отправляется)."""
        if len(set(ids)) != len(ids):
            raise ToolError("Одно и то же изображение указано дважды.")
        hours = self.settings()["hours"]
        now = self._clock()
        found = []
        with self._lock, self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for attachment_id in ids:
                row = db.execute("SELECT * FROM vision_attachments WHERE id = ? AND chat_id = ?",
                                 (attachment_id, chat_id)).fetchone()
                if row is None or row["status"] != DRAFT or row["expires"] < now:
                    raise ToolError("Изображение не найдено в этом чате или уже недоступно: прикрепите его снова.")
                found.append(dict(row))
            number = db.execute("SELECT COALESCE(MAX(number), 0) FROM vision_attachments WHERE chat_id = ?",
                                (chat_id,)).fetchone()[0]
            for item in found:
                number += 1
                expires = now + hours * 3600 if keep else now + 600  # без сохранения — только на этот ответ
                db.execute("UPDATE vision_attachments SET status = ?, number = ?, expires = ? WHERE id = ?",
                           (SENT, number, expires, item["id"]))
                item.update(status=SENT, number=number, expires=expires)
        return [self._view(item) for item in found]

    def adopt(self, chat_id: str, image: Prepared, source: str, keep: bool) -> dict[str, Any]:
        """Снимок, сделанный по просьбе в чате (инструмент): сразу «отправленный» с номером."""
        draft = self.add(chat_id, image, source)
        return self.attach(chat_id, [draft["id"]], keep)[0]

    def link_message(self, chat_id: str, ids: list[str], message_id: int) -> None:
        with self._db.connect() as db:
            for attachment_id in ids:
                db.execute("UPDATE vision_attachments SET message_id = ? WHERE id = ? AND chat_id = ?",
                           (message_id, attachment_id, chat_id))

    def link_task(self, chat_id: str, ids: list[str], task_id: str) -> None:
        with self._db.connect() as db:
            for attachment_id in ids:
                db.execute("UPDATE vision_attachments SET task_id = ? WHERE id = ? AND chat_id = ?",
                           (task_id, attachment_id, chat_id))

    def sent(self, ids: list[str]) -> None:
        """Сколько раз вложение ушло в Gemini: повторная передача ограничена (context.MAX_SENDS)."""
        with self._db.connect() as db:
            for attachment_id in ids:
                db.execute("UPDATE vision_attachments SET sends = sends + 1 WHERE id = ?", (attachment_id,))

    def discard(self, ids: list[str]) -> None:
        """Сохранение выключено: после ответа (и после ошибки, отмены) файлов нет, остаётся «не сохранялось».
        Вложения, на которые опирается заведённая задача, живут до своего короткого срока (attach, keep=False)."""
        if not ids:
            return
        with self._db.connect() as db:
            linked = {r["id"] for r in db.execute(
                f"SELECT id FROM vision_attachments WHERE task_id != '' AND id IN ({','.join('?' * len(ids))})", ids)}
        for attachment_id in ids:
            if attachment_id not in linked:
                self._drop(attachment_id, DISCARDED)

    # ---------- чтение ----------

    def get(self, attachment_id: str, chat_id: str) -> dict[str, Any]:
        """Только в своём чате: чужой id выглядит так же, как несуществующий."""
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM vision_attachments WHERE id = ? AND chat_id = ?",
                             (attachment_id, chat_id)).fetchone()
        if row is None:
            raise ToolError("Изображение не найдено в этом чате.")
        item = dict(row)
        if item["status"] not in GONE and item["expires"] < self._clock():
            self._drop(item["id"], EXPIRED)
            item["status"] = EXPIRED
        return self._view(item)

    def read(self, attachment_id: str, chat_id: str) -> bytes:
        item = self.get(attachment_id, chat_id)
        if item["status"] in GONE:
            raise ToolError(f"Оригинала изображения нет ({STATUS_TITLES[item['status']]}): прикрепите его снова.")
        if attachment_id in self._memory:
            return self._memory[attachment_id]
        if not self._crypto.available:  # без DPAPI файлов нет: после перезапуска памяти тоже нет
            self._drop(attachment_id, DELETED)
            raise ToolError("Файл изображения пропал: прикрепите его снова.")
        try:
            blob = self._path(attachment_id).read_bytes()
        except FileNotFoundError as exc:
            self._drop(attachment_id, DELETED)
            raise ToolError("Файл изображения пропал: прикрепите его снова.") from exc
        if item["encrypted"]:
            return self._crypto.unprotect(blob)
        if getattr(self._crypto, "encrypts", True):  # старая незашифрованная запись — не читается
            self._drop(attachment_id, DELETED)
            raise ToolError("Файл изображения недоступен: прикрепите его снова.")
        return blob

    def for_chat(self, chat_id: str) -> list[dict[str, Any]]:
        """Отправленные вложения чата по номеру (вместе с недоступными: о них модель тоже должна знать)."""
        self.sweep()
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM vision_attachments WHERE chat_id = ? AND number > 0 ORDER BY number",
                              (chat_id,)).fetchall()
        return [self._view(dict(r)) for r in rows]

    def statuses(self, ids: list[str]) -> dict[str, str]:
        if not ids:
            return {}
        now = self._clock()
        with self._db.connect() as db:
            rows = db.execute(f"SELECT id, status, expires FROM vision_attachments WHERE id IN "
                              f"({','.join('?' * len(ids))})", ids).fetchall()
        found = {r["id"]: (EXPIRED if r["status"] not in GONE and r["expires"] < now else r["status"]) for r in rows}
        return {i: found.get(i, DELETED) for i in ids}

    @staticmethod
    def _view(item: dict[str, Any]) -> dict[str, Any]:
        return {"id": item["id"], "chat_id": item["chat_id"], "message_id": item["message_id"],
                "number": item["number"], "source": item["source"], "mime_type": item["mime"],
                "width": item["width"], "height": item["height"], "size": item["size"], "created_at": item["created"],
                "expires_at": item["expires"], "status": item["status"], "status_title": STATUS_TITLES[item["status"]],
                "detail": item["detail"], "task_id": item["task_id"], "private": True,
                "encrypted": bool(item["encrypted"]), "sends": item["sends"]}

    # ---------- удаление ----------

    def _drop(self, attachment_id: str, status: str) -> None:
        self._memory.pop(attachment_id, None)
        try:
            self._path(attachment_id).unlink(missing_ok=True)
        except OSError:
            log.warning("Файл вложения не удалён (занят)")
        with self._db.connect() as db:
            db.execute("UPDATE vision_attachments SET status = ? WHERE id = ? AND status NOT IN (?, ?, ?)",
                       (status, attachment_id, *GONE))

    def delete(self, attachment_id: str, chat_id: str) -> dict[str, Any]:
        self.get(attachment_id, chat_id)  # чужой чат — «не найдено»
        self._drop(attachment_id, DELETED)
        return self.get(attachment_id, chat_id)

    def purge(self) -> int:
        """«Удалить все сохранённые изображения»: файлы удаляются, строки остаются со статусом «удалено»."""
        with self._db.connect() as db:
            ids = [r["id"] for r in db.execute("SELECT id FROM vision_attachments WHERE status NOT IN (?, ?, ?)",
                                               GONE)]
        for attachment_id in ids:
            self._drop(attachment_id, DELETED)
        return len(ids)

    def sweep(self) -> None:
        """Истёкшие, удалённые вместе с чатом (строки нет — файл сирота) и сверх общего объёма. Без сети и модели."""
        now = self._clock()
        with self._lock:
            with self._db.connect() as db:
                expired = [r["id"] for r in db.execute(
                    "SELECT id FROM vision_attachments WHERE status NOT IN (?, ?, ?) AND expires < ?", (*GONE, now))]
                live = db.execute("SELECT id, size FROM vision_attachments WHERE status NOT IN (?, ?, ?) "
                                  "ORDER BY created DESC", GONE).fetchall()
                known = {r["id"] for r in db.execute("SELECT id FROM vision_attachments")}
                # Старые строки удалённых вложений: не больше MAX_CHAT_IMAGES на чат.
                db.execute("DELETE FROM vision_attachments WHERE status IN (?, ?, ?) AND id NOT IN (SELECT id FROM "
                           "vision_attachments v2 WHERE v2.chat_id = vision_attachments.chat_id ORDER BY created DESC "
                           "LIMIT ?)", (*GONE, MAX_CHAT_IMAGES))
            total, over = 0, []
            for row in live:
                total += row["size"]
                if total > MAX_STORE_BYTES:
                    over.append(row["id"])
            for attachment_id in expired + over:
                self._drop(attachment_id, EXPIRED)
            for path in self.folder.glob("*"):
                if path.stem not in known or path.suffix == ".tmp":
                    try:
                        path.unlink()
                    except OSError:
                        pass

    def forget_chat(self, chat_id: str) -> None:
        with self._db.connect() as db:
            ids = [r["id"] for r in db.execute("SELECT id FROM vision_attachments WHERE chat_id = ?", (chat_id,))]
            db.execute("DELETE FROM vision_attachments WHERE chat_id = ?", (chat_id,))
        for attachment_id in ids:
            self._memory.pop(attachment_id, None)
            self._path(attachment_id).unlink(missing_ok=True)

    # ---------- учёт ----------

    def count(self, kind: str, value: int = 1) -> None:
        day = time.strftime("%Y-%m-%d", time.localtime(self._clock()))
        try:
            with self._db.connect() as db:
                db.execute("INSERT INTO vision_usage (day, kind, value) VALUES (?, ?, ?) ON CONFLICT (day, kind) DO "
                           "UPDATE SET value = value + excluded.value", (day, kind, int(value)))
        except Exception:
            log.exception("Учёт Vision не записан")

    def usage(self, days: int = 7) -> dict[str, Any]:
        since = time.strftime("%Y-%m-%d", time.localtime(self._clock() - (days - 1) * 86400))
        with self._db.connect() as db:
            rows = db.execute("SELECT day, kind, value FROM vision_usage WHERE day >= ? ORDER BY day DESC",
                              (since,)).fetchall()
            stored = db.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM vision_attachments WHERE status NOT IN "
                                "(?, ?, ?)", GONE).fetchone()
        days_out: dict[str, dict[str, int]] = {}
        for row in rows:
            days_out.setdefault(row["day"], {})[row["kind"]] = row["value"]
        return {"days": [{"day": day, **values} for day, values in days_out.items()],
                "stored": {"count": stored[0], "bytes": stored[1]}}
