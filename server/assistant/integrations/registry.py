"""Подключения внешних сервисов: сведения о них в SQLite (без секретов), проверки перед каждым вызовом, ограничение
частоты и параллельности, счётчики обращений.

Перед каждым вызовом инструмента (require): аккаунт подключён, сервис выдал нужный доступ, переключатель Джарвиса
включён, и — для действия по кнопке — подключение то же, что было при показе кнопки (epoch). Переподключение или
замена аккаунта меняет epoch: старая кнопка не выполнится в другом аккаунте и не «оживёт» после повторного входа."""

import json
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any, Iterator

from assistant.errors import ToolError
from assistant.integrations.models import (CAPABILITIES, CONNECTED, DISABLED, ERROR, NOT_CONNECTED, PENDING,
                                           PROVIDERS, REAUTH, STATUS_TITLES, USABLE, has_scopes, mask_account)
from assistant.storage.db import Database
from assistant.storage.permissions import TITLES, Permissions

log = logging.getLogger(__name__)

PER_MINUTE = {"google": 60, "github": 60, "mcp": 30}   # обращений к сервису в минуту — со всех чатов и задач вместе
PARALLEL = {"google": 4, "github": 4, "mcp": 2}
ERROR_CHARS = 200
# Инструменты, результаты которых сохраняются в tool_results: по префиксу — какой сервис.
CACHE_PREFIXES = {"google": ("gmail_", "calendar_", "drive_", "docs_"), "github": ("github_",), "mcp": ("mcp_",)}


def _now() -> float:
    return time.time()


class IntegrationRegistry:
    def __init__(self, db: Database, permissions: Permissions, clock: Callable[[], float] = _now) -> None:
        self._db = db
        self._permissions = permissions
        self._clock = clock
        self._lock = threading.Lock()
        self._calls: dict[str, deque[float]] = {name: deque() for name in PER_MINUTE}
        self._slots = {name: threading.BoundedSemaphore(count) for name, count in PARALLEL.items()}
        self._changed: list[Callable[[], None]] = []  # подписчики: сменился статус (кэш видимых инструментов)

    # ---------- хранение ----------

    def get(self, provider: str) -> dict[str, Any]:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM integrations WHERE id = ?", (provider,)).fetchone()
        if row is None:
            return {"id": provider, "provider": provider, "status": NOT_CONNECTED, "account_id": "", "account_name": "",
                    "scopes": [], "settings": {}, "epoch": "", "connected_at": 0, "last_ok": 0, "last_error": "",
                    "error_at": 0, "version": 0, "updated": 0}
        item = dict(row)
        item["scopes"] = json.loads(item["scopes"] or "[]")
        item["settings"] = json.loads(item["settings"] or "{}")
        return item

    def _save(self, provider: str, **fields: Any) -> dict[str, Any]:
        current = self.get(provider)
        current.update(fields)
        current["version"] = int(current.get("version") or 0) + 1
        current["updated"] = self._clock()
        with self._db.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO integrations (id, provider, status, account_id, account_name, scopes, settings, "
                "epoch, connected_at, last_ok, last_error, error_at, version, updated) VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (provider, provider, current["status"], current["account_id"], current["account_name"],
                 json.dumps(current["scopes"]), json.dumps(current["settings"], ensure_ascii=False), current["epoch"],
                 current["connected_at"], current["last_ok"], str(current["last_error"])[:ERROR_CHARS],
                 current["error_at"], current["version"], current["updated"]))
        for callback in self._changed:
            callback()
        return current

    def on_change(self, callback: Callable[[], None]) -> None:
        self._changed.append(callback)

    def connected(self, provider: str, account_id: str, account_name: str, scopes: list[str],
                  settings: dict[str, Any] | None = None) -> dict[str, Any]:
        """Новое подключение — новый epoch: кнопки, показанные до него, не выполнятся."""
        previous = self.get(provider)
        if previous["account_id"] and previous["account_id"] != account_id:
            log.info("Интеграция %s: подключён другой аккаунт", provider)
        merged = {**previous["settings"], **(settings or {})} if previous["account_id"] == account_id else (settings or {})
        return self._save(provider, status=CONNECTED, account_id=account_id, account_name=account_name,
                          scopes=sorted(set(scopes)), settings=merged, epoch=uuid.uuid4().hex,
                          connected_at=self._clock(), last_error="", error_at=0)

    def set_status(self, provider: str, status: str, error: str = "") -> dict[str, Any]:
        fields: dict[str, Any] = {"status": status}
        if error:
            fields.update(last_error=error, error_at=self._clock())
        if status in (DISABLED, NOT_CONNECTED, REAUTH):
            fields["epoch"] = ""  # ни одна прежняя кнопка больше не выполнится
        return self._save(provider, **fields)

    def pending(self, provider: str) -> None:
        if self.get(provider)["status"] not in USABLE:
            self._save(provider, status=PENDING)

    def update_settings(self, provider: str, changes: dict[str, Any]) -> dict[str, Any]:
        current = self.get(provider)
        return self._save(provider, settings={**current["settings"], **changes})

    def forget(self, provider: str) -> dict[str, Any]:
        """Отключение пользователем: сведения об аккаунте стираются, остаётся только статус."""
        return self._save(provider, status=DISABLED, account_id="", account_name="", scopes=[], epoch="",
                          last_error="", error_at=0, settings={})

    # ---------- проверки ----------

    def binding(self, provider: str) -> str:
        """Метка подключения для кнопки: при выполнении сверяется с текущей."""
        return self.get(provider)["epoch"]

    def require(self, permission: str, bind: str | None = None) -> dict[str, Any]:
        """Все проверки перед обращением к сервису. ToolError — понятная причина отказа."""
        provider, cap = CAPABILITIES[permission]
        if not self._permissions.allowed(permission):
            raise ToolError(f"Разрешение «{TITLES[permission]}» выключено в разделе «Интеграции». Действие не "
                            "выполнено; скажи об этом пользователю.")
        if provider == "mcp":
            return self.get(provider)
        item = self.get(provider)
        title = PROVIDERS[provider].title
        if item["status"] == REAUTH:
            raise ToolError(f"{title}: доступ истёк или отозван. Нужен повторный вход в разделе «Интеграции» на ПК.")
        if item["status"] not in USABLE or not item["epoch"]:
            raise ToolError(f"{title} не подключён. Подключение — в разделе «Интеграции» на ПК.")
        if not has_scopes(cap, item["scopes"]):
            raise ToolError(f"{title} не выдал доступ для «{cap.title}». Переподключите его с этим доступом в "
                            "разделе «Интеграции».")
        if bind is not None and bind != item["epoch"]:
            raise ToolError(f"{title}: подключение сменилось после показа кнопки (вход заново или другой аккаунт). "
                            "Действие не выполнено: попросите ещё раз, кнопка будет новой.")
        return item

    def usable(self, permission: str) -> bool:
        try:
            self.require(permission)
        except ToolError:
            return False
        return True

    # ---------- частота и счётчики ----------

    @contextmanager
    def call(self, provider: str) -> Iterator[None]:
        """Одно обращение: предел в минуту и параллельность. Ждать очереди не будет — сразу понятный отказ."""
        now = self._clock()
        with self._lock:
            calls = self._calls[provider]
            while calls and calls[0] < now - 60:
                calls.popleft()
            if len(calls) >= PER_MINUTE[provider]:
                raise ToolError(f"{PROVIDERS[provider].title}: слишком много обращений за минуту. Повторите позже.")
            calls.append(now)
        slot = self._slots[provider]
        if not slot.acquire(timeout=10):
            raise ToolError(f"{PROVIDERS[provider].title}: занято другими обращениями, повторите позже.")
        started = time.monotonic()
        ok = False
        try:
            yield
            ok = True
        finally:
            slot.release()
            self._count(provider, ok, int((time.monotonic() - started) * 1000))

    def _count(self, provider: str, ok: bool, ms: int) -> None:
        day = time.strftime("%Y-%m-%d", time.localtime(self._clock()))
        try:
            with self._db.connect() as db:
                db.execute("INSERT INTO integration_usage (day, provider, calls, errors, ms) VALUES (?, ?, 1, ?, ?) "
                           "ON CONFLICT (day, provider) DO UPDATE SET calls = calls + 1, errors = errors + excluded.errors, "
                           "ms = ms + excluded.ms", (day, provider, int(not ok), ms))
                if ok:
                    db.execute("UPDATE integrations SET last_ok = ? WHERE id = ?", (self._clock(), provider))
        except Exception:
            log.exception("Счётчик обращений не записан")

    def failed(self, provider: str, error: str) -> None:
        """Сбой связи или сервиса — в карточку (без текста ответа сервиса и личных данных). Не отзыв доступа."""
        if self.get(provider)["status"] in USABLE:
            self._save(provider, status=ERROR, last_error=error[:ERROR_CHARS], error_at=self._clock())

    def recovered(self, provider: str) -> None:
        if self.get(provider)["status"] == ERROR:
            self._save(provider, status=CONNECTED)

    def usage(self, days: int = 1) -> list[dict[str, Any]]:
        since = time.strftime("%Y-%m-%d", time.localtime(self._clock() - (days - 1) * 86400))
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM integration_usage WHERE day >= ? ORDER BY day DESC, provider",
                              (since,)).fetchall()
        return [dict(row) for row in rows]

    # ---------- кэш ----------

    def cached(self, provider: str) -> int:
        with self._db.connect() as db:
            return int(db.execute(f"SELECT COUNT(*) FROM tool_results WHERE {self._like(provider)}",
                                  CACHE_PREFIXES[provider]).fetchone()[0])

    def purge_cache(self, provider: str) -> int:
        """Сохранённые результаты инструментов сервиса (письма, документы) во всех чатах. Сами сообщения чатов, где эти
        данные уже пересказаны, не трогаются: их удаляют вместе с чатом."""
        with self._db.connect() as db:
            return db.execute(f"DELETE FROM tool_results WHERE {self._like(provider)}",
                              CACHE_PREFIXES[provider]).rowcount

    @staticmethod
    def _like(provider: str) -> str:
        return "(" + " OR ".join("instr(tool, ?) = 1" for _ in CACHE_PREFIXES[provider]) + ")"

    # ---------- показ ----------

    def view(self, provider: str) -> dict[str, Any]:
        """Для клиентов: без токенов, без id аккаунта, с замаскированной почтой."""
        item = self.get(provider)
        spec = PROVIDERS[provider]
        allowed = self._permissions.get_all()
        caps = []
        for cap in spec.capabilities:
            caps.append({"permission": cap.permission, "title": cap.title, "service": cap.service,
                         "granted": has_scopes(cap, item["scopes"]) if provider != "mcp" else True,
                         "allowed": allowed.get(cap.permission, False), "changes": cap.changes, "note": cap.note})
        return {"id": provider, "title": spec.title, "status": item["status"],
                "status_title": STATUS_TITLES[item["status"]], "account": mask_account(item["account_name"]),
                "scopes": item["scopes"], "capabilities": caps, "services": [list(s) for s in spec.services],
                "connected_at": item["connected_at"] or None, "last_ok": item["last_ok"] or None,
                "last_error": item["last_error"], "error_at": item["error_at"] or None, "version": item["version"],
                "cached": self.cached(provider) if provider in CACHE_PREFIXES else 0}
