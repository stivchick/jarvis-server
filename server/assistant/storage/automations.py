"""Автоматизации, их запуски, состояние мониторинга, суточный расход и настройки проактивности.

Каждое срабатывание резервируется в одной транзакции SQLite (BEGIN IMMEDIATE): проверка версии, сдвиг следующего срока,
запись запуска с уникальным ключом (automation_id, fire_key) и расход суточного бюджета. Поэтому два тика, повтор
события или два нажатия «Запустить» не создают двух одинаковых запусков. Сетевых запросов и Gemini внутри транзакций
нет."""

import json
import time
import uuid
from typing import Any

from assistant.storage.chats import AUTO_CHAT
from assistant.storage.db import Database

ACTIVE, PAUSED, DONE, EXPIRED, ATTENTION = "active", "paused", "done", "expired", "attention"
STATUS_TITLES = {ACTIVE: "включена", PAUSED: "на паузе", DONE: "выполнена", EXPIRED: "срок истёк",
                 ATTENTION: "требует внимания"}

RESERVED, RUNNING = "reserved", "running"
RUN_DONE, RUN_PARTIAL, NOCHANGE, RUN_FAILED = "done", "partial", "nochange", "failed"
SKIPPED, MISSED, RUN_CANCELLED, INTERRUPTED = "skipped", "missed", "cancelled", "interrupted"
RUN_ACTIVE = (RESERVED, RUNNING)
RUN_TITLES = {RESERVED: "запускается", RUNNING: "выполняется", RUN_DONE: "готово", RUN_PARTIAL: "готово частично",
              NOCHANGE: "без изменений", RUN_FAILED: "ошибка", SKIPPED: "пропущен", MISSED: "пропущен (опоздание)",
              RUN_CANCELLED: "отменён", INTERRUPTED: "прерван"}
TASK_FINISHED = ("completed", "partial", "failed", "cancelled")
TASK_STALE = ("paused", "interrupted")  # запуск, который сам не продолжится: новый срок его заменяет

MAX_RUNS_KEPT = 50     # запусков одной автоматизации
RESULT_CHARS = 1500

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,          # общий выключатель: без него новые автоматические запуски не начинаются
    "quiet_from": "23:00",    # тихие часы: работа идёт, уведомления копятся, но без звука и голоса
    "quiet_to": "08:00",
    "sound": "beep",          # на ПК: off, beep (сигнал) или voice (короткая фраза, не текст результата)
    "suggestions": True,
    "muted": [],              # категории уведомлений, которые не создаются (кроме нужных для работы)
}


class Busy(Exception):
    """Предыдущий запуск ещё идёт (ручной запуск получает отказ, а не очередь)."""


def _now() -> float:
    return time.time()


class AutomationStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    # ---------- автоматизации ----------

    def create(self, config: dict[str, Any], consent: str, next_at: float | None, max_active: int,
               client_key: str = "") -> tuple[dict[str, Any], bool]:
        """(автоматизация, новая ли). client_key — повтор того же запроса после сетевой ошибки вернёт прежнюю."""
        now = _now()
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if client_key:
                row = db.execute("SELECT * FROM automations WHERE client_key = ?", (client_key,)).fetchone()
                if row:
                    return _automation(row), False
            count = db.execute("SELECT COUNT(*) FROM automations WHERE status IN (?, ?)", (ACTIVE, ATTENTION)
                               ).fetchone()[0]
            if count >= max_active:
                raise ValueError(f"Уже {count} действующих автоматизаций — это предел. Удалите или выключите ненужную.")
            automation_id = uuid.uuid4().hex[:10]
            db.execute(
                "INSERT INTO automations (id, title, request, kind, spec, trigger, tz, misfire, grace, only_changes, "
                "expires, status, version, consent, created, updated, next_at, client_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)",
                (automation_id, config["title"], config["request"], config["kind"], _dump(config["spec"]),
                 _dump(config["trigger"]), config["tz"], config["misfire"], config["grace"],
                 int(config["only_changes"]), config["expires"], ACTIVE,
                 _dump({"version": 1, "by": consent, "at": now}), now, now, next_at, client_key or None))
            row = db.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
        return _automation(row), True

    def get(self, automation_id: str) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
        return _automation(row) if row else None

    def all(self) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM automations ORDER BY created").fetchall()
        return [_automation(row) for row in rows]

    def edit(self, automation_id: str, version: int, config: dict[str, Any], consent: str,
             next_at: float | None) -> dict[str, Any] | None:
        """Новая версия с новым согласием. None — версия не та (изменили с другого устройства) или удалена.
        Зарезервированные, но не начатые запуски прежней версии отменяются: устаревшая версия не выполнится."""
        now = _now()
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
            if row is None or row["version"] != version:
                return None
            fresh = version + 1
            status = ACTIVE if row["status"] in (DONE, EXPIRED, ATTENTION) else row["status"]
            db.execute("UPDATE automations SET title = ?, request = ?, kind = ?, spec = ?, trigger = ?, tz = ?, "
                       "misfire = ?, grace = ?, only_changes = ?, expires = ?, version = ?, consent = ?, updated = ?, "
                       "next_at = ?, status = ?, reason = '' WHERE id = ?",
                       (config["title"], config["request"], config["kind"], _dump(config["spec"]),
                        _dump(config["trigger"]), config["tz"], config["misfire"], config["grace"],
                        int(config["only_changes"]), config["expires"], fresh,
                        _dump({"version": fresh, "by": consent, "at": now}), now, next_at, status, automation_id))
            db.execute("UPDATE automation_runs SET status = ?, reason = ?, finished = ? WHERE automation_id = ? AND "
                       "status = ? AND task_id = ''",
                       (SKIPPED, "Автоматизацию изменили до начала запуска.", now, automation_id, RESERVED))
            db.execute("DELETE FROM monitor_state WHERE automation_id = ?", (automation_id,))  # новый источник
            row = db.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
        return _automation(row)

    def set_status(self, automation_id: str, status: str, reason: str = "", next_at: float | None = None,
                   expect: tuple[str, ...] = (), max_active: int = 0) -> dict[str, Any] | None:
        """None — автоматизации нет или она не в ожидаемом состоянии (expect)."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
            if row is None or (expect and row["status"] not in expect):
                return None
            if max_active and status == ACTIVE and row["status"] != ACTIVE:
                count = db.execute("SELECT COUNT(*) FROM automations WHERE status IN (?, ?)",
                                   (ACTIVE, ATTENTION)).fetchone()[0]
                if count >= max_active:
                    raise ValueError(f"Уже {count} действующих автоматизаций — это предел.")
            db.execute("UPDATE automations SET status = ?, reason = ?, updated = ?, next_at = COALESCE(?, next_at) "
                       "WHERE id = ?", (status, reason, _now(), next_at, automation_id))
            if status != ACTIVE:  # не начатые запуски выключенной не выполнятся
                db.execute("UPDATE automation_runs SET status = ?, reason = ?, finished = ? WHERE automation_id = ? "
                           "AND status = ? AND task_id = ''",
                           (SKIPPED, "Автоматизацию выключили до начала запуска.", _now(), automation_id, RESERVED))
            row = db.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
        return _automation(row)

    def set_next(self, automation_id: str, version: int, next_at: float | None) -> None:
        with self._db.connect() as db:
            db.execute("UPDATE automations SET next_at = ? WHERE id = ? AND version = ?",
                       (next_at, automation_id, version))

    def delete(self, automation_id: str, version: int | None = None) -> bool:
        """Вместе с историей запусков и состоянием мониторинга. Служебный чат удаляет вызывающий (ChatStore)."""
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT version FROM automations WHERE id = ?", (automation_id,)).fetchone()
            if row is None or (version is not None and row["version"] != version):
                return False
            for table in ("automations", "automation_runs", "monitor_state"):
                column = "id" if table == "automations" else "automation_id"
                db.execute(f"DELETE FROM {table} WHERE {column} = ?", (automation_id,))
        return True

    def due(self, now: float) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM automations WHERE status = ? AND next_at IS NOT NULL AND next_at <= ?",
                              (ACTIVE, now)).fetchall()
        return [_automation(row) for row in rows]

    def with_event(self, event: str) -> list[dict[str, Any]]:
        return [a for a in self.all() if a["status"] == ACTIVE and a["trigger"]["type"] == "event"
                and a["trigger"]["event"] == event]

    # ---------- запуски ----------

    def reserve(self, automation: dict[str, Any], fire_key: str, planned: float, origin: str, *,
                next_at: float | None = None, move: bool = False, finish: str = "", skip: str = "", skip_as: str = "",
                budget: tuple[str, str, int] | None = None, open_limit: int = 0,
                event: dict[str, Any] | None = None, now: float | None = None) -> tuple[str, dict[str, Any] | None]:
        """Резервирует одно срабатывание. Возвращает (итог, запуск): run — зарезервирован и его надо начать; skipped или
        missed — записан пропуск с причиной; duplicate — такое срабатывание уже было; stale — автоматизацию изменили,
        выключили или срок уже сдвинут другим тиком: ничего не записано. Busy — для ручного запуска, когда идёт прежний.

        move — сдвинуть следующий срок на next_at (только если он ещё тот, что видел тик); finish — новый статус
        автоматизации (одноразовая выполнена); budget — (день, вид, предел) суточного расхода; now — часы Proactive."""
        now = _now() if now is None else now
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM automations WHERE id = ?", (automation["id"],)).fetchone()
            if row is None or row["version"] != automation["version"]:
                return "stale", None
            if origin != "manual" and row["status"] != ACTIVE:
                return "stale", None
            if move:
                if row["next_at"] != automation["next_at"]:
                    return "stale", None  # другой тик успел раньше
                db.execute("UPDATE automations SET next_at = ? WHERE id = ?", (next_at, automation["id"]))
            if finish:
                db.execute("UPDATE automations SET status = ?, updated = ? WHERE id = ?",
                           (finish, now, automation["id"]))
            if db.execute("SELECT 1 FROM automation_runs WHERE automation_id = ? AND fire_key = ?",
                          (automation["id"], fire_key)).fetchone():
                return "duplicate", None
            if skip:
                return skip_as or SKIPPED, self._insert(db, automation, fire_key, planned, origin, skip_as or SKIPPED,
                                                        skip, event)
            replaced = ""
            for active in db.execute(
                    "SELECT r.id, r.task_id, t.status AS task_status FROM automation_runs r LEFT JOIN tasks t "
                    "ON t.id = r.task_id WHERE r.automation_id = ? AND r.status IN (?, ?)",
                    (automation["id"], *RUN_ACTIVE)).fetchall():
                if active["task_id"] and active["task_status"] in TASK_STALE:
                    # Прерванный или на паузе сам не продолжится: новый срок заменяет его (задачу отменит запускающий).
                    db.execute("UPDATE automation_runs SET status = ?, reason = ?, finished = ? WHERE id = ?",
                               (INTERRUPTED, "Не продолжен; его заменил следующий запуск.", now, active["id"]))
                    replaced = active["task_id"]
                    continue
                if origin == "manual":
                    raise Busy("Предыдущий запуск ещё не закончился.")
                why = ("Предыдущий запуск ждёт вашего решения." if active["task_status"] in
                       ("waiting_confirmation", "waiting_input") else "Предыдущий запуск ещё не закончился.")
                return SKIPPED, self._insert(db, automation, fire_key, planned, origin, SKIPPED, why, event)
            if open_limit and automation["kind"] == "task":
                count = db.execute("SELECT COUNT(*) FROM tasks WHERE chat_id LIKE ? AND status NOT IN (?, ?, ?, ?)",
                                   (AUTO_CHAT + "%", *TASK_FINISHED)).fetchone()[0]
                if count >= open_limit:
                    why = f"Уже {count} автоматические задачи ждут завершения или вашего решения."
                    return SKIPPED, self._insert(db, automation, fire_key, planned, origin, SKIPPED, why, event)
            if budget and not _spend(db, *budget):
                why = BUDGET_WHY.get(budget[1], "Исчерпан суточный лимит автоматизаций.")
                return SKIPPED, self._insert(db, automation, fire_key, planned, origin, SKIPPED, why, event)
            run = self._insert(db, automation, fire_key, planned, origin, RESERVED, "", event)
            db.execute("UPDATE automations SET last_at = ?, last_run = ? WHERE id = ?",
                       (now, run["id"], automation["id"]))
            run["replaced"] = replaced
            return "run", run

    @staticmethod
    def _insert(db, automation: dict[str, Any], fire_key: str, planned: float, origin: str, status: str,
                reason: str, event: dict[str, Any] | None) -> dict[str, Any]:
        run_id, now = uuid.uuid4().hex[:12], _now()
        finished = now if status not in RUN_ACTIVE else 0
        db.execute("INSERT INTO automation_runs (id, automation_id, version, fire_key, origin, planned, created, "
                   "status, reason, finished, event) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (run_id, automation["id"], automation["version"], fire_key, origin, planned, now, status, reason,
                    finished, _dump(event or {})))
        old = db.execute("SELECT id FROM automation_runs WHERE automation_id = ? AND status NOT IN (?, ?) "
                         "ORDER BY created DESC LIMIT -1 OFFSET ?", (automation["id"], *RUN_ACTIVE, MAX_RUNS_KEPT)
                         ).fetchall()
        db.executemany("DELETE FROM automation_runs WHERE id = ?", [(r["id"],) for r in old])
        return _run(db.execute("SELECT * FROM automation_runs WHERE id = ?", (run_id,)).fetchone())

    def run(self, run_id: str) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM automation_runs WHERE id = ?", (run_id,)).fetchone()
        return _run(row) if row else None

    def runs(self, automation_id: str, before: float = 0, limit: int = 20) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM automation_runs WHERE automation_id = ? AND (? = 0 OR created < ?) "
                              "ORDER BY created DESC LIMIT ?",
                              (automation_id, before, before, max(1, min(limit, 50)))).fetchall()
        return [_run(row) for row in rows]

    def active_runs(self) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT * FROM automation_runs WHERE status IN (?, ?) ORDER BY created",
                              RUN_ACTIVE).fetchall()
        return [_run(row) for row in rows]

    def update_run(self, run_id: str, expect: tuple[str, ...] = RUN_ACTIVE, **fields: Any) -> bool:
        """Сравнением статуса: итог одного запуска записывается один раз."""
        if "result" in fields:
            fields["result"] = str(fields["result"])[:RESULT_CHARS]
        if fields.get("status") and fields["status"] not in RUN_ACTIVE:
            fields.setdefault("finished", _now())
        names = ", ".join(f"{name} = ?" for name in fields)
        with self._db.connect() as db:
            return db.execute(f"UPDATE automation_runs SET {names} WHERE id = ? AND status IN "
                              f"({', '.join('?' * len(expect))})", (*fields.values(), run_id, *expect)).rowcount > 0

    def last_result(self, automation_id: str) -> dict[str, Any] | None:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM automation_runs WHERE automation_id = ? AND status IN (?, ?, ?) "
                             "ORDER BY created DESC LIMIT 1", (automation_id, RUN_DONE, RUN_PARTIAL, NOCHANGE)
                             ).fetchone()
        return _run(row) if row else None

    # ---------- мониторинг ----------

    def watch(self, automation_id: str) -> dict[str, Any]:
        with self._db.connect() as db:
            row = db.execute("SELECT * FROM monitor_state WHERE automation_id = ?", (automation_id,)).fetchone()
        if row is None:
            return {"checked": 0, "value": None, "digest": "", "changed": 0, "met": False, "errors": 0, "error": "",
                    "retry_at": 0, "known": [], "text": "", "version": 0}
        state = json.loads(row["data"])
        state.update(checked=row["checked"], errors=row["errors"], retry_at=row["retry_at"], version=row["version"])
        return state

    def save_watch(self, automation_id: str, version: int, state: dict[str, Any]) -> None:
        data = {k: v for k, v in state.items() if k not in ("checked", "errors", "retry_at", "version")}
        with self._db.connect() as db:
            db.execute("INSERT OR REPLACE INTO monitor_state (automation_id, version, checked, errors, retry_at, data) "
                       "VALUES (?, ?, ?, ?, ?, ?)", (automation_id, version, state.get("checked", 0),
                                                     state.get("errors", 0), state.get("retry_at", 0), _dump(data)))

    # ---------- суточный расход и настройки ----------

    def spend(self, day: str, kind: str, limit: int) -> bool:
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return _spend(db, day, kind, limit)

    def usage(self, day: str) -> dict[str, int]:
        with self._db.connect() as db:
            rows = db.execute("SELECT kind, used FROM proactive_usage WHERE day = ?", (day,)).fetchall()
            db.execute("DELETE FROM proactive_usage WHERE day < ?", (day,))  # хранится только сегодняшний
        return {row["kind"]: row["used"] for row in rows}

    def settings(self) -> dict[str, Any]:
        with self._db.connect() as db:
            rows = db.execute("SELECT key, value FROM proactive_settings").fetchall()
        saved = {row["key"]: json.loads(row["value"]) for row in rows}
        return {key: saved.get(key, default) for key, default in DEFAULT_SETTINGS.items()}

    def save_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        with self._db.connect() as db:
            for key, value in changes.items():
                if key in DEFAULT_SETTINGS:
                    db.execute("INSERT OR REPLACE INTO proactive_settings (key, value) VALUES (?, ?)",
                               (key, json.dumps(value, ensure_ascii=False)))
        return self.settings()


BUDGET_WHY = {"tasks": "Исчерпан суточный лимит новых автоматических задач.",
              "web": "Исчерпан суточный лимит проверок сайтов."}


def _spend(db, day: str, kind: str, limit: int) -> bool:
    """Расход резервируется до работы: несколько частей не превысят предел и вместе."""
    db.execute("INSERT OR IGNORE INTO proactive_usage (day, kind, used) VALUES (?, ?, 0)", (day, kind))
    return db.execute("UPDATE proactive_usage SET used = used + 1 WHERE day = ? AND kind = ? AND used < ?",
                      (day, kind, limit)).rowcount > 0


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _automation(row) -> dict[str, Any]:
    return {"id": row["id"], "title": row["title"], "request": row["request"], "kind": row["kind"],
            "spec": json.loads(row["spec"]), "trigger": json.loads(row["trigger"]), "tz": row["tz"],
            "misfire": row["misfire"], "grace": row["grace"], "only_changes": bool(row["only_changes"]),
            "expires": row["expires"], "status": row["status"], "version": row["version"],
            "consent": json.loads(row["consent"]), "created": row["created"], "updated": row["updated"],
            "next_at": row["next_at"], "last_at": row["last_at"], "last_run": row["last_run"], "reason": row["reason"]}


def _run(row) -> dict[str, Any]:
    return {"id": row["id"], "automation_id": row["automation_id"], "version": row["version"],
            "fire_key": row["fire_key"], "origin": row["origin"], "planned": row["planned"], "created": row["created"],
            "status": row["status"], "task_id": row["task_id"], "reason": row["reason"], "result": row["result"],
            "digest": row["digest"], "model": row["model"], "tokens": row["tokens"], "finished": row["finished"],
            "event": json.loads(row["event"] or "{}")}
