"""Proactive Runtime: КОГДА выполнять ранее порученную работу. КАК её выполнять решает Task Runtime (core/tasks.py), а
права и кнопки — Agent, Policy и Trust. Второго агента и своего способа вызывать инструменты здесь нет.

Раз в TICK секунд: что наступило — резервируется в SQLite (storage/automations.py) и запускается. Задача — сложная
задача в служебном чате автоматизации; мониторинг и сводка — без Gemini, инструментами чтения через Agent.execute.
В ожидании нет ни одного обращения к Gemini: только чтение базы. Итоги и всё, что требует пользователя, — в устойчивых
уведомлениях (storage/notifications.py)."""

import asyncio
import hashlib
import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from assistant.core import schedule
from assistant.core.agent import Agent
from assistant.core.tasks import STATUS_TITLES as TASK_TITLES
from assistant.core.tasks import TaskRuntime
from assistant.errors import ToolError
from assistant.storage import automations as store_module
from assistant.storage.automations import (ACTIVE, ATTENTION, DONE, EXPIRED, INTERRUPTED, MISSED, NOCHANGE, PAUSED,
                                           RESERVED, RUN_CANCELLED, RUN_DONE, RUN_FAILED, RUN_PARTIAL, RUN_TITLES,
                                           RUNNING, SKIPPED, STATUS_TITLES, TASK_FINISHED, AutomationStore, Busy)
from assistant.storage.chats import AUTO_CHAT, ChatStore
from assistant.storage.notifications import CATEGORIES, Notifications
from assistant.storage.tasks import TaskError
from assistant.tools import automations as config_module
from assistant.tools import monitor

log = logging.getLogger(__name__)

# Пределы для однопользовательского Джарвиса. Задача тратит 4–16 обращений (TASKS.md): 40 в сутки — это 3–10 запусков.
# Бесплатная квота Gemini зависит от модели и аккаунта, поэтому предел консервативный и общий для всех автоматизаций.
LIMITS = {"active": 20, "tasks_day": 10, "model_day": 40, "web_day": 100, "open_tasks": 3}
TICK = 15                 # секунд между проверками сроков: только чтение SQLite, без сети и Gemini
CHECK_TIMEOUT = 30        # одна проверка источника
EVENT_COOLDOWN = 600      # одна автоматизация по событию — не чаще
ERRORS_ALERT = 3          # ошибок подряд — уведомить (один раз на серию) и предложить паузу
ERRORS_ATTENTION = 20     # столько подряд — автоматизация «требует внимания» и не проверяется сама
BACKOFF = (1800, 12 * 3600)  # пауза после ошибки источника: от 30 минут, удваивается, не больше 12 часов
SUGGESTIONS_DAY = 3
RESULT_CHARS = 1500
NO_MUTE = ("confirm", "input")  # без них работа встанет: не выключаются

Deliver = Callable[[str, bool], None]  # (короткая фраза, голосом ли) — сигнал на ПК


def _day(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def _clock(stamp: float | None) -> str:
    return datetime.fromtimestamp(stamp).strftime("%d.%m %H:%M") if stamp else ""


def _short(text: str, limit: int = 400) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


class Proactive:
    def __init__(self, store: AutomationStore, notifications: Notifications, tasks: TaskRuntime, chats: ChatStore,
                 enabled: bool = True, deliver: Deliver | None = None, clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self.notifications = notifications
        self.tasks = tasks
        self.agent: Agent | None = None   # после сборки Agent (ему нужны инструменты автоматизаций)
        self.chats = chats
        self.available = enabled          # PROACTIVE=0 в .env выключает всё целиком
        self._deliver = deliver
        self.clock = clock
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ticker: asyncio.Task | None = None
        self._jobs: set[asyncio.Task] = set()
        self._checks = asyncio.Semaphore(2)
        if enabled:
            tasks.automation_gate = self.gate_model
            tasks.automation_alive = self.gate_alive

    # ---------- жизнь ----------

    def enabled(self) -> bool:
        return self.available and bool(self.store.settings()["enabled"])

    async def start(self) -> None:
        if not self.available:
            return
        self._loop = asyncio.get_running_loop()
        await asyncio.to_thread(self.recover)
        self._ticker = asyncio.create_task(self._run())

    async def stop(self) -> None:
        jobs = [job for job in (self._ticker, *self._jobs) if job]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        self._ticker = None

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # один сбой не должен остановить все автоматизации
                log.exception("Ошибка проверки автоматизаций")
            await asyncio.sleep(TICK)

    def recover(self) -> None:
        """После перезапуска: связь запуска с задачей восстанавливается по id (они совпадают); не начатое и прерванное
        не повторяется само — следующий срок придёт по расписанию, а вручную можно запустить сразу."""
        for run in self.store.active_runs():
            if run["task_id"]:
                continue  # за ним следит _follow: задачу Task Runtime уже перевёл в «прервана» или «на паузе»
            automation = self.store.get(run["automation_id"])
            if automation and automation["kind"] == "task" and self.tasks.store.get(run["id"]):
                self.store.update_run(run["id"], status=RUNNING, task_id=run["id"])
                continue
            self.store.update_run(run["id"], status=INTERRUPTED,
                                  reason="Джарвис перезапустился до конца запуска. Он не повторяется сам: дождитесь "
                                         "следующего срока или запустите вручную.")

    # ---------- тик ----------

    async def tick(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        await asyncio.to_thread(self._follow, now)
        if self.enabled():
            for automation, run in await asyncio.to_thread(self._due, now):
                await self._launch(automation, run)
        await asyncio.to_thread(self._suggest, now)

    def _due(self, now: float) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        started = []
        for automation in self.store.due(now):
            try:
                found = self._fire(automation, now)
            except Exception:
                log.exception("Автоматизация %s не зарезервирована", automation["id"])
                continue
            if found:
                started.append((automation, found))
        return started

    def _fire(self, automation: dict[str, Any], now: float) -> dict[str, Any] | None:
        tz = schedule.zone(automation["tz"])
        trigger = automation["trigger"]
        if automation["expires"] and now >= automation["expires"]:
            if self.store.set_status(automation["id"], EXPIRED, "Срок действия истёк.", expect=(ACTIVE,)):
                self.notify(f"expired:{automation['id']}", "missed", f"«{automation['title']}»: срок действия истёк",
                            "Автоматизация больше не запускается. Её можно изменить или удалить.",
                            automation=automation["id"], private=False)
            return None
        planned, missed = schedule.due(trigger, automation["next_at"], now, tz)
        following = schedule.next_after(trigger, now, tz)
        once = trigger["type"] == "once"
        fire_key = f"v{automation['version']}:{int(planned)}"
        run_it, why = schedule.decide(automation["misfire"], automation["grace"], planned, now)
        if automation["kind"] == "monitor" and run_it:
            watch = self.store.watch(automation["id"])
            if watch["version"] == automation["version"] and watch["retry_at"] > now:
                self.store.set_next(automation["id"], automation["version"], following)  # пауза после ошибок
                return None
        if not run_it:
            outcome, run = self.store.reserve(automation, fire_key, planned, "schedule", next_at=following, move=True,
                                              finish=ATTENTION if once else "", skip=why, skip_as=MISSED, now=now)
            if outcome == MISSED:
                self.notify(f"missed:{automation['id']}:{int(planned) if once else _day(now)}", "missed",
                            f"«{automation['title']}»: запуск пропущен", why + (
                                " Запустите вручную, если это ещё нужно." if once else
                                " Следующий — " + _clock(following) + "."),
                            automation=automation["id"], run=run["id"] if run else "", private=False)
            return None
        outcome, run = self.store.reserve(automation, fire_key, planned, "schedule", next_at=following, move=True,
                                          finish=DONE if once else "", budget=self._budget(automation, now),
                                          open_limit=LIMITS["open_tasks"], now=now)
        if outcome == "run" and run and missed:
            self.store.update_run(run["id"], reason=f"Пропущено сроков: {missed}; выполняется только последний.")
        if outcome == SKIPPED and run:
            if once:  # одноразовая не выполнена — не «выполнена», а ждёт решения пользователя
                self.store.set_status(automation["id"], ATTENTION, run["reason"])
            self._skipped(automation, run, now)
        return run if outcome == "run" else None

    def _budget(self, automation: dict[str, Any], now: float) -> tuple[str, str, int] | None:
        if automation["kind"] == "task":
            return _day(now), "tasks", LIMITS["tasks_day"]
        if automation["kind"] == "monitor":
            return _day(now), "web", LIMITS["web_day"]
        return None

    def _skipped(self, automation: dict[str, Any], run: dict[str, Any], now: float) -> None:
        """Пропуск из-за лимита или незаконченного прежнего — одно уведомление в сутки на причину, без спама."""
        mark = hashlib.sha256(run["reason"].encode()).hexdigest()[:8]
        self.notify(f"skip:{automation['id']}:{_day(now)}:{mark}", "missed",
                    f"«{automation['title']}»: запуск пропущен", run["reason"], automation=automation["id"],
                    run=run["id"], private=False)

    # ---------- запуск ----------

    async def _launch(self, automation: dict[str, Any], run: dict[str, Any]) -> None:
        if automation["kind"] == "task":
            await self._start_task(automation, run)
            return
        job = asyncio.create_task(self._check(automation, run))
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    def _stale(self, run: dict[str, Any]) -> str:
        """Причина не начинать зарезервированный запуск или "". Между резервом и началом автоматизацию могли удалить,
        изменить (новая версия — новое согласие), поставить на паузу или выключить все автоматические запуски. Ручной
        запуск пользователь сделал сам: ему мешают только удаление и правка."""
        automation = self.store.get(run["automation_id"])
        if automation is None:
            return "Автоматизацию удалили до начала запуска."
        if automation["version"] != run["version"]:
            return "Автоматизацию изменили до начала запуска: старая версия не выполняется."
        if run["origin"] != "manual":
            if automation["status"] in (PAUSED, EXPIRED, ATTENTION):
                return f"Автоматизация {STATUS_TITLES[automation['status']]}: запуск не начат."
            if not self.enabled():
                return "Автоматические запуски выключены: запуск не начат."
        return ""

    async def _claim(self, run: dict[str, Any]) -> bool:
        """Зарезервированный запуск -> «выполняется» сравнением статуса, затем проверка, что он всё ещё нужен. Отмена,
        успевшая раньше, не даёт ему начаться; изменение, успевшее раньше, отменяет его с понятной причиной."""
        if not await asyncio.to_thread(self.store.update_run, run["id"], (RESERVED,), status=RUNNING):
            return False  # отменили до начала
        why = await asyncio.to_thread(self._stale, run)
        if why:
            await asyncio.to_thread(self.store.update_run, run["id"], status=RUN_CANCELLED, reason=why)
            return False
        return True

    def gate_alive(self, state: dict[str, Any]) -> str:
        """Перед каждым действием задачи автоматизации и перед кнопкой её задачи: автоматизация та же (не удалена и не
        изменена). Пауза останавливает только будущие запуски; идущий останавливают отменой запуска."""
        info = state.get("automation") or {}
        automation = self.store.get(str(info.get("id", "")))
        if automation is None or automation["version"] != info.get("version"):
            return "автоматизацию изменили или удалили — этот запуск остановлен"
        return ""

    async def _start_task(self, automation: dict[str, Any], run: dict[str, Any]) -> None:
        """Сложная задача в служебном чате: id задачи = id запуска, поэтому связь восстановима и повтор не создаст
        второй задачи."""
        if not await self._claim(run):
            return
        chat = AUTO_CHAT + automation["id"]
        await asyncio.to_thread(self.chats.ensure, chat)
        stale = await asyncio.to_thread(self.tasks.store.open_in, chat)
        if stale and stale["status"] in store_module.TASK_STALE:  # прежний запуск сам не продолжится
            try:
                await self.tasks.control(stale["id"], "cancel")
            except TaskError:
                pass
        info = {"id": automation["id"], "run": run["id"], "version": automation["version"],
                "title": automation["title"], "origin": run["origin"], "event": run["event"]}
        try:
            await asyncio.to_thread(self.tasks.create, chat, automation["spec"]["goal"], None, run["id"], info)
        except TaskError as exc:
            if await asyncio.to_thread(self.tasks.store.get, run["id"]) is None:
                await asyncio.to_thread(self.store.update_run, run["id"], status=RUN_FAILED, reason=str(exc))
                await asyncio.to_thread(self.notify, f"run:{run['id']}:end", "error",
                                        f"«{automation['title']}»: не запустилась", str(exc),
                                        automation=automation["id"], run=run["id"], private=False)
                return
        await asyncio.to_thread(self.store.update_run, run["id"], status=RUNNING, task_id=run["id"])

    async def _check(self, automation: dict[str, Any], run: dict[str, Any]) -> None:
        """Мониторинг или сводка: инструменты чтения через Agent.execute (права проверяются там же), без Gemini."""
        if not await self._claim(run):
            return  # отменили, изменили или выключили до начала
        try:
            async with self._checks:
                if automation["kind"] == "monitor":
                    status, result, notify = await self._watch(automation)
                else:
                    status, result, notify = await self._digest(automation, run)
        except asyncio.CancelledError:
            await asyncio.to_thread(self.store.update_run, run["id"], status=INTERRUPTED,
                                    reason="Джарвис остановился посреди проверки.")
            raise
        except Exception as exc:
            log.exception("Сбой проверки автоматизации %s", automation["id"])
            status, result, notify = RUN_FAILED, f"Внутренняя ошибка: {type(exc).__name__}", None
        reason = result if status == RUN_FAILED else ""
        await asyncio.to_thread(self.store.update_run, run["id"], status=status, result=result, reason=reason,
                                digest=hashlib.sha256(result.encode()).hexdigest()[:16])
        if notify:
            key, category, title, text = notify
            await asyncio.to_thread(self.notify, key, category, title, text, automation=automation["id"],
                                    run=run["id"])

    async def _read(self, name: str, args: dict[str, Any]) -> Any:
        """Единственный путь выполнения инструментов (Agent.execute): права проверяются при каждой проверке."""
        if self.agent is None or self.agent.find(name) is None:
            raise ToolError("Этот источник сейчас недоступен.")
        return await self.agent.execute(name, args, "", CHECK_TIMEOUT)

    async def _watch(self, automation: dict[str, Any]) -> tuple[str, str, tuple | None]:
        spec, now, version = automation["spec"], self.clock(), automation["version"]
        state = await asyncio.to_thread(self.store.watch, automation["id"])
        if state["version"] != version:  # источник изменили: начинаем с чистого листа
            state = {"checked": 0, "errors": 0, "retry_at": 0, "version": version, "value": None, "digest": "",
                     "text": "", "known": [], "met": False, "flips": 0, "down": 0}
        title = automation["title"]
        try:
            if spec["source"] in ("gmail", "github", "drive", "calendar"):
                name, args = monitor.service_read(spec)
                found = monitor.service_items(spec["source"], spec, await self._read(name, args))
                outcome = self._compare_items(state, spec, found, title, automation["id"])
            elif spec["source"] == "search":
                found = monitor.publications(await self._read("web_search", {"query": spec["query"],
                                                                              "news": spec.get("news", True)}))
                if not found and not state["checked"]:
                    raise ToolError("Поиск ничего не вернул.")
                outcome = self._compare_search(state, found, title, automation["id"])
            else:
                page = await self._read("read_page", {"url": spec["url"]})
                text = page.get("text", "") if isinstance(page, dict) else ""
                if not text.strip():
                    raise ToolError("Страница пустая: сравнивать нечего.")
                outcome = self._compare_page(state, spec, text, title, automation["id"])
        except (ToolError, TimeoutError) as exc:
            why = str(exc) if isinstance(exc, ToolError) else "Источник не ответил вовремя."
            return await asyncio.to_thread(self._failed, automation, state, why, now)
        state.update(checked=now, errors=0, retry_at=0, down=0)
        await asyncio.to_thread(self.store.save_watch, automation["id"], version, state)
        return outcome

    def _compare_page(self, state: dict[str, Any], spec: dict[str, Any], text: str, title: str,
                      automation_id: str) -> tuple[str, str, tuple | None]:
        if spec["mode"] == "change":
            clean = monitor.normalize(text)
            mark = monitor.digest(clean)
            first = not state.get("digest")
            old = state.get("text", "")
            state.update(text=clean, digest=mark)
            if first:
                return NOCHANGE, "Первая проверка: исходное состояние страницы сохранено.", None
            if old == clean:
                return NOCHANGE, "Без изменений.", None
            significant, added = monitor.compare(old, clean)
            if not significant:
                return NOCHANGE, "Изменения незначительные (время, счётчики, мелкие правки).", None
            result = "Страница изменилась." + (f" Новое: {added}" if added else "")
            # Номер изменения, а не только отпечаток: A → B → A → B — два разных события, и второе B тоже сообщается.
            state["changes"] = state.get("changes", 0) + 1
            return RUN_DONE, result, (f"change:{automation_id}:{state['changes']}:{mark}", "change",
                                      f"«{title}»: страница изменилась", result)
        value, unit = monitor.number(text, spec["anchor"])  # ToolError — неоднозначно: условие не оценивается
        first = not state["checked"]
        monitor.same_unit(spec.get("unit", ""), None if first else state.get("unit"), unit)
        state["unit"] = unit
        met, alert = monitor.crossed(spec["mode"], spec["value"], value, bool(state.get("met")))
        if first:
            alert = met and spec.get("initial", True)
        state.update(value=value, met=met)
        shown = f"{value:g}{(' ' + unit) if unit else ''}"
        if not alert:
            return NOCHANGE, f"Значение {shown}: " + ("условие уже выполнено, уведомление было." if met else
                                                       "условие не выполнено."), None
        state["flips"] = state.get("flips", 0) + 1
        sign = "ниже" if spec["mode"] == "below" else "выше"
        result = f"Значение {shown} — {sign} порога {spec['value']:g}{(' ' + unit) if unit else ''}."
        return RUN_DONE, result, (f"threshold:{automation_id}:{state['flips']}", "change", f"«{title}»: условие "
                                                                                           "выполнено", result)

    @staticmethod
    def _compare_search(state: dict[str, Any], found: list[dict[str, str]], title: str,
                        automation_id: str) -> tuple[str, str, tuple | None]:
        known = list(state.get("known", []))
        fresh = [item for item in found if item["url"] not in known]
        first = not state["checked"]
        state["known"] = ([item["url"] for item in fresh] + known)[:monitor.MAX_KNOWN]
        if first:
            return NOCHANGE, f"Первая проверка: запомнено публикаций — {len(found)}.", None
        if not fresh:
            return NOCHANGE, "Новых публикаций нет.", None
        lines = "\n".join(f"• {item['title'] or item['url']} — {item['url']}" for item in fresh[:5])
        result = f"Новых публикаций: {len(fresh)}.\n{lines}"
        mark = hashlib.sha256("".join(item["url"] for item in fresh).encode()).hexdigest()[:12]
        return RUN_DONE, result, (f"news:{automation_id}:{mark}", "change", f"«{title}»: новые публикации", result)

    @staticmethod
    def _compare_items(state: dict[str, Any], spec: dict[str, Any], found: list[dict[str, str]], title: str,
                       automation_id: str) -> tuple[str, str, tuple | None]:
        """Источники интеграций: сравнение ключей объектов (id, sha, время изменения) с прошлой проверкой. Первая
        проверка только запоминает. Календарь сравнивается целиком (появилось и пропало), остальное — «новое»."""
        keys = [item["key"] for item in found]
        first = not state["checked"]
        if spec["source"] == "calendar":
            before = list(state.get("current", []))
            fresh = [item for item in found if item["key"] not in before]
            gone = len([key for key in before if key not in keys])
            state["current"] = keys[:monitor.MAX_KNOWN]
        else:
            known = list(state.get("known", []))
            fresh, gone = [item for item in found if item["key"] not in known], 0
            state["known"] = ([item["key"] for item in fresh] + known)[:monitor.MAX_KNOWN]
        if first:
            return NOCHANGE, f"Первая проверка: исходное состояние сохранено (объектов: {len(found)}).", None
        if not fresh and not gone:
            return NOCHANGE, "Без изменений.", None
        lines = "\n".join(f"• {item['label']}" for item in fresh[:5])
        result = (f"Новое или изменённое: {len(fresh)}." if fresh else "") + \
            (f" Пропало: {gone}." if gone else "") + (f"\n{lines}" if lines else "")
        state["changes"] = state.get("changes", 0) + 1  # A → B → A → B — каждое изменение своё событие
        mark = hashlib.sha256("".join(keys).encode()).hexdigest()[:12]
        return RUN_DONE, result.strip(), (f"items:{automation_id}:{state['changes']}:{mark}", "change",
                                          f"«{title}»: {monitor.SOURCES[spec['source']]} — есть изменения",
                                          result.strip())

    def _failed(self, automation: dict[str, Any], state: dict[str, Any], why: str,
                now: float) -> tuple[str, str, tuple | None]:
        """Недоступный источник — не изменение: значение не выдумывается, проверка откладывается (backoff)."""
        errors = state.get("errors", 0) + 1
        state.update(errors=errors, error=why, down=state.get("down") or now,
                     retry_at=now + min(BACKOFF[0] * 2 ** (errors - 1), BACKOFF[1]))
        self.store.save_watch(automation["id"], automation["version"], state)
        if errors >= ERRORS_ATTENTION:
            self.store.set_status(automation["id"], ATTENTION, f"Источник не отвечает {errors} проверок подряд: "
                                                               f"{why}", expect=(ACTIVE,))
        notify = None
        if errors == ERRORS_ALERT:  # одно уведомление на серию ошибок
            notify = (f"down:{automation['id']}:{int(state['down'])}", "error",
                      f"«{automation['title']}»: источник недоступен", f"{why} Ошибок подряд: {errors}. Проверки "
                                                                       "продолжатся реже.")
        return RUN_FAILED, why, notify

    async def _digest(self, automation: dict[str, Any], run: dict[str, Any]) -> tuple[str, str, tuple | None]:
        spec, parts = automation["spec"], []
        now = self.clock()
        for part in spec["parts"]:
            try:
                if part == "reminders":
                    parts.append(self._reminders(await self._read("list_reminders", {}), now))
                elif part == "pc":
                    parts.append(_pc(await self._read("get_pc_status", {})))
                elif part == "weather":
                    parts.append(_weather(await self._read("get_weather", {"city": spec.get("city", "")})))
                elif part == "calendar":
                    parts.append(_calendar(await self._read("calendar_list_events", {"day": "today"})))
                elif part == "gmail":
                    parts.append(_unread(await self._read("gmail_list_unread", {"max_results": 5})))
            except (ToolError, TimeoutError) as exc:
                parts.append(f"{config_module.DIGEST_PARTS[part].capitalize()}: не удалось получить "
                             f"({exc if isinstance(exc, ToolError) else 'нет ответа'}).")
        result = "\n".join(parts)
        mark = hashlib.sha256(result.encode()).hexdigest()[:16]
        last = await asyncio.to_thread(self.store.last_result, automation["id"])
        if automation["only_changes"] and last and last["digest"] == mark:
            return NOCHANGE, result, None
        return RUN_DONE, result, (f"run:{run['id']}:end", "result", f"«{automation['title']}»: сводка готова",
                                  result)

    @staticmethod
    def _reminders(items: Any, now: float) -> str:
        today = datetime.fromtimestamp(now).date()
        soon = [item for item in items or [] if isinstance(item, dict) and
                datetime.fromtimestamp(item.get("at", 0)).date() <= today + timedelta(days=1)]
        if not soon:
            return "Напоминаний на сегодня и завтра нет."
        return "Напоминания: " + "; ".join(f"{item.get('due', '')} {item.get('text', '')}" for item in soon[:10]) + "."

    # ---------- события ----------

    def event(self, kind: str, key: str, data: dict[str, Any], targets: tuple[str, ...] = (), chat: str = "") -> None:
        """Из другого потока: загрузка завершилась, напоминание наступило, задача завершилась. Событие — данные, а не
        команда: в задачу оно попадает только записью программы. События самих автоматизаций их не запускают."""
        if not self.enabled() or chat.startswith(AUTO_CHAT) or self._loop is None:
            return
        now = self.clock()
        safe = {name: monitor.clean(value, 100) for name, value in data.items()}
        for automation in self.store.with_event(kind):
            target = automation["trigger"].get("target", "")
            if target and target not in targets:
                continue
            if now - automation["last_at"] < EVENT_COOLDOWN:
                log.info("Автоматизация %s: событие чаще, чем раз в %s с — пропущено", automation["id"], EVENT_COOLDOWN)
                continue
            done = DONE if kind == "task" else ""  # завершение одной задачи бывает один раз
            outcome, run = self.store.reserve(
                automation, f"v{automation['version']}:ev:{key}"[:200], now, "event", finish=done,
                budget=self._budget(automation, now), open_limit=LIMITS["open_tasks"],
                event=safe, now=now)
            if outcome == SKIPPED and run:
                self._skipped(automation, run, now)
            if outcome == "run" and run:
                asyncio.run_coroutine_threadsafe(self._launch(automation, run), self._loop)

    # ---------- слежение за запусками-задачами ----------

    def _follow(self, now: float) -> None:
        for run in self.store.active_runs():
            if run["task_id"]:
                self._follow_task(run)
        for automation in self.store.with_event("task"):  # «когда завершится задача №…»
            task = self.tasks.store.get(automation["trigger"]["target"])
            if task and task["status"] in TASK_FINISHED and not task["chat_id"].startswith(AUTO_CHAT):
                self.event("task", task["id"], {"задача": task["state"].get("title", "")}, (task["id"],))
        for automation in self.store.all():  # часы перевели назад: срок не должен уехать далеко вперёд
            trigger = automation["trigger"]
            if automation["status"] == ACTIVE and trigger["type"] == "schedule" and automation["next_at"]:
                expected = schedule.next_after(trigger, now, schedule.zone(automation["tz"]))
                if expected and automation["next_at"] > expected + 60:
                    self.store.set_next(automation["id"], automation["version"], expected)

    def _follow_task(self, run: dict[str, Any]) -> None:
        task = self.tasks.store.get(run["task_id"])
        automation = self.store.get(run["automation_id"])
        title = automation["title"] if automation else "Автоматизация"
        common = {"automation": run["automation_id"], "run": run["id"], "task": run["task_id"],
                  "chat": task["chat_id"] if task else ""}
        if task is None:
            self.store.update_run(run["id"], status=RUN_CANCELLED, reason="Задача запуска удалена.")
            return
        status, state = task["status"], task["state"]
        if status in TASK_FINISHED:
            mapped = {"completed": RUN_DONE, "partial": RUN_PARTIAL, "failed": RUN_FAILED,
                      "cancelled": RUN_CANCELLED}[status]
            result = state.get("result") or state.get("reason") or TASK_TITLES[status]
            budget = state.get("budget", {})
            if self.store.update_run(run["id"], status=mapped, result=result, reason=state.get("reason", ""),
                                     model=budget.get("model", 0), tokens=budget.get("tokens", 0)):
                category = "result" if mapped in (RUN_DONE, RUN_PARTIAL) else "error"
                if mapped != RUN_CANCELLED:
                    self.notify(f"run:{run['id']}:end", category, f"«{title}»: {TASK_TITLES[status]}",
                                _short(result, RESULT_CHARS), **common)
            return
        if status == "waiting_confirmation" and state.get("pending"):
            first = state["pending"][0]
            self.notify(f"run:{run['id']}:confirm:{first['id']}", "confirm", f"«{title}»: нужно подтверждение",
                        _short(first.get("text", ""), 300), level="action", **common)
        elif status == "waiting_input":
            self.notify(f"run:{run['id']}:ask:{state.get('question_id', 0)}", "input", f"«{title}»: нужен ответ",
                        _short(state.get("question", ""), 300), level="action", **common)
        elif status in store_module.TASK_STALE:
            self.notify(f"run:{run['id']}:{status}:{int(task['updated'])}", "error",
                        f"«{title}»: {TASK_TITLES[status]}", _short(state.get("reason", ""), 300), **common)

    # ---------- ограничения для задач ----------

    def gate_model(self, state: dict[str, Any]) -> str:
        """Перед каждым обращением задачи автоматизации к Gemini: та же версия автоматизации и общий суточный бюджет."""
        info = state.get("automation") or {}
        automation = self.store.get(str(info.get("id", "")))
        if automation is None or automation["version"] != info.get("version"):
            return "автоматизацию изменили или удалили — этот запуск остановлен"
        now = self.clock()
        if not self.store.spend(_day(now), "model", LIMITS["model_day"]):
            self.notify(f"budget:model:{_day(now)}", "error", "Автоматизации: исчерпан суточный лимит Gemini",
                        f"На сегодня потрачено {LIMITS['model_day']} обращений. Новые обращения автоматизаций — завтра; "
                        "ваши обычные запросы это не ограничивает.", private=False)
            return f"исчерпан суточный лимит обращений автоматизаций к Gemini ({LIMITS['model_day']})"
        return ""

    # ---------- уведомления ----------

    def notify(self, key: str, category: str, title: str, text: str = "", level: str = "info", automation: str = "",
               run: str = "", task: str = "", chat: str = "", action: str = "", private: bool = True) -> int | None:
        settings = self.store.settings()
        if category in settings["muted"] and category not in NO_MUTE:
            return None
        number = self.notifications.add(key, category, title, text, level, automation, run, task, chat, action,
                                        private)
        if number and self._deliver and self._audible(settings, self.clock()):
            try:  # сигнал на ПК — только коротко; длинные итоги не озвучиваются
                self._deliver(f"Джарвис: {CATEGORIES.get(category, 'уведомление').lower()}.",
                              settings["sound"] == "voice")
            except Exception:
                log.exception("Сигнал уведомления не подан")
        return number

    def mark_stale(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Для клиентов: «нужно подтверждение», кнопка которого уже не действует (срок вышел, задача ушла дальше),
        помечается stale. Телефон забирает уведомления поздно — старое не должно выглядеть доступным. Согласие не
        продлевается: открыв задачу и попросив продолжить, пользователь получит новую кнопку после новой проверки."""
        for item in items:
            if item["category"] != "confirm":
                continue
            task = self.tasks.store.get(item["task_id"]) if item["task_id"] else None
            pending = self.agent.pending if self.agent else None
            live = bool(task and pending and task["status"] == "waiting_confirmation" and
                        any(pending.active(p["id"]) for p in task["state"].get("pending", [])))
            item["stale"] = not live
        return items

    @staticmethod
    def _audible(settings: dict[str, Any], now: float) -> bool:
        if settings["sound"] == "off":
            return False
        return not quiet(settings, now)

    # ---------- предложения ----------

    def _suggest(self, now: float) -> None:
        """Только по известным фактам и правилам, без Gemini. Отклонённое не появляется снова той же неделей."""
        if not self.store.settings()["suggestions"]:
            return
        week = time.strftime("%G-%V", time.localtime(now))
        for automation in self.store.all():
            if automation["status"] != ACTIVE:
                continue
            if automation["kind"] == "monitor":
                watch = self.store.watch(automation["id"])
                if watch["version"] == automation["version"] and watch["errors"] >= ERRORS_ALERT:
                    self._offer(f"suggest:pause:{automation['id']}:{week}", now,
                                f"Приостановить «{automation['title']}»?",
                                f"Источник не отвечает {watch['errors']} проверок подряд. Пауза остановит проверки, "
                                "пока вы не включите их снова.", automation["id"], f"pause:{automation['id']}")
            runs = self.store.runs(automation["id"], limit=3)
            if len(runs) == 3 and all(r["status"] == SKIPPED and "решения" in r["reason"] for r in runs):
                self._offer(f"suggest:waiting:{automation['id']}:{week}", now,
                            f"«{automation['title']}» ждёт вашего решения",
                            "Новые запуски пропускаются, пока прежний ждёт подтверждения или ответа. Откройте его.",
                            automation["id"], f"open:{automation['id']}")

    def _offer(self, key: str, now: float, title: str, text: str, automation: str, action: str) -> None:
        if self.notifications.seen(key):
            return
        today = [n for n in self.notifications.page(limit=50) if n["category"] == "suggestion"
                 and _day(n["at"]) == _day(now)]
        if len(today) < SUGGESTIONS_DAY:
            self.notify(key, "suggestion", title, text, automation=automation, action=action, private=False)

    async def accept(self, number: int) -> dict[str, Any]:
        """Принять предложение. Действия — только безопасные (пауза), остальное — переход в клиенте."""
        item = await asyncio.to_thread(self.notifications.get, number)
        if item is None or item["category"] != "suggestion" or not item["action"]:
            raise ToolError("Предложение уже неактуально.")
        kind, _, automation_id = item["action"].partition(":")
        await asyncio.to_thread(self.notifications.close_action, number)
        if kind == "pause":
            await asyncio.to_thread(self.pause, automation_id)
        return {"ok": True, "action": kind, "automation_id": automation_id}

    # ---------- управление ----------

    def limits(self) -> dict[str, int]:
        return dict(LIMITS)

    def create(self, raw: dict[str, Any], consent: str, client_key: str = "") -> tuple[dict[str, Any], bool]:
        if not self.available:
            raise ToolError("Автоматизации выключены в настройках сервера (PROACTIVE=0).")
        now = self.clock()
        config = config_module.normalize(raw, now)
        if config["kind"] == "task" and not self.tasks.enabled:
            raise ToolError("Сложные задачи выключены (TASKS=0): доступны мониторинг и сводки.")
        try:
            return self.store.create(config, consent, config_module.first_run(config, now), LIMITS["active"],
                                     client_key[:80])
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def edit(self, automation_id: str, version: int, raw: dict[str, Any], consent: str) -> dict[str, Any]:
        now = self.clock()
        if self.store.get(automation_id) is None:
            raise ToolError("Автоматизация не найдена.")
        config = config_module.normalize(raw, now)
        changed = self.store.edit(automation_id, version, config, consent, config_module.first_run(config, now))
        if changed is None:
            raise ToolError("Автоматизацию уже изменили на другом устройстве. Обновите и повторите.")
        return changed

    def pause(self, automation_id: str) -> dict[str, Any]:
        """Новых запусков не будет; уже идущий запуск продолжается (его отменяют отдельно)."""
        changed = self.store.set_status(automation_id, PAUSED, "Поставлено на паузу.", expect=(ACTIVE, ATTENTION))
        if changed is None:
            raise ToolError(self._why_not(automation_id, "поставить на паузу"))
        return changed

    def resume(self, automation_id: str) -> dict[str, Any]:
        """Следующий срок — от текущего момента: пропущенное за паузу не догоняется."""
        automation = self.store.get(automation_id)
        if automation is None:
            raise ToolError("Автоматизация не найдена.")
        now = self.clock()
        following = schedule.next_after(automation["trigger"], now, schedule.zone(automation["tz"]))
        if automation["trigger"]["type"] == "once" and following is None:
            raise ToolError("Время одноразового запуска прошло: запустите вручную или измените время.")
        if automation["expires"] and automation["expires"] <= now:
            raise ToolError("Срок действия истёк: измените срок.")
        try:
            changed = self.store.set_status(automation_id, ACTIVE, "", following, expect=(PAUSED, ATTENTION),
                                            max_active=LIMITS["active"])
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        if changed is None:
            raise ToolError(self._why_not(automation_id, "включить"))
        self.store.save_watch(automation_id, automation["version"], {**self.store.watch(automation_id),
                                                                     "errors": 0, "retry_at": 0})
        return changed

    def _why_not(self, automation_id: str, verb: str) -> str:
        automation = self.store.get(automation_id)
        if automation is None:
            return "Автоматизация не найдена."
        return f"Сейчас автоматизация {STATUS_TITLES[automation['status']]}: {verb} нельзя."

    async def run_now(self, automation_id: str, request_id: str = "") -> dict[str, Any]:
        """Ручной запуск пользователем: работает и при выключенном общем режиме, но в тех же суточных пределах.
        Повтор того же request_id (сетевая ошибка) вернёт тот же запуск; два клиента сразу — второму отказ."""
        automation = await asyncio.to_thread(self.store.get, automation_id)
        if automation is None:
            raise ToolError("Автоматизация не найдена.")
        now = self.clock()
        key = f"manual:{(request_id or uuid.uuid4().hex)[:60]}"
        try:
            outcome, run = await asyncio.to_thread(
                self.store.reserve, automation, key, now, "manual", budget=self._budget(automation, now),
                open_limit=LIMITS["open_tasks"], now=now)
        except Busy as exc:
            raise ToolError(str(exc)) from exc
        if outcome == "duplicate":
            found = [r for r in await asyncio.to_thread(self.store.runs, automation_id, 0, 50) if r["fire_key"] == key]
            if found:
                return found[0]
        if outcome == "stale" or run is None:
            raise ToolError("Автоматизацию только что изменили. Обновите и повторите.")
        if outcome == "run":
            await self._launch(automation, run)
            return await asyncio.to_thread(self.store.run, run["id"]) or run
        return run  # пропуск с причиной (лимит)

    async def cancel_run(self, run_id: str) -> dict[str, Any]:
        """Отмена идущего запуска — отдельно от выключения расписания. Начатое действие не прерывается (TASKS.md)."""
        run = await asyncio.to_thread(self.store.run, run_id)
        if run is None:
            raise ToolError("Запуск не найден.")
        if run["status"] not in store_module.RUN_ACTIVE:
            raise ToolError("Запуск уже закончился.")
        if run["task_id"]:
            try:
                await self.tasks.control(run["task_id"], "cancel")
            except TaskError as exc:
                raise ToolError(str(exc)) from exc
            await asyncio.to_thread(self._follow_task, run)
        elif not await asyncio.to_thread(self.store.update_run, run_id, (RESERVED,), status=RUN_CANCELLED,
                                         reason="Отменён пользователем до начала."):
            raise ToolError("Проверка уже идёт и закончится сама за несколько секунд.")
        return await asyncio.to_thread(self.store.run, run_id) or run

    async def delete(self, automation_id: str, version: int | None = None) -> None:
        """Вместе с историей запусков и служебным чатом (о чём клиент предупреждает до удаления). Уведомления остаются
        в журнале до своего срока хранения. Идущая задача запуска останавливается: её чат удалён."""
        if not await asyncio.to_thread(self.store.delete, automation_id, version):
            raise ToolError("Автоматизация не найдена или уже изменена на другом устройстве.")
        await asyncio.to_thread(self.chats.delete, AUTO_CHAT + automation_id)

    def all_off(self) -> None:
        self.store.save_settings({"enabled": False})

    # ---------- инструменты модели (выполняются в потоке, как все инструменты) ----------

    def create_tool(self, **args: Any) -> dict[str, Any]:
        """Только после кнопки, на которой была вся конфигурация (Tool.confirm=always): это и есть согласие."""
        automation, _ = self.create(args, "button")
        return {"id": automation["id"], "title": automation["title"], "next": _clock(automation["next_at"])}

    def list_tool(self) -> list[dict[str, Any]]:
        return [{"id": a["id"], "title": a["title"], "kind": a["kind"], "status": STATUS_TITLES[a["status"]],
                 "when": schedule.describe(a["trigger"], schedule.zone(a["tz"])),
                 "next": _clock(a["next_at"]) if a["status"] == ACTIVE else ""} for a in self.store.all()]

    def control_tool(self, action: str, automation_id: str = "") -> dict[str, Any]:
        if action == "all_off":
            self.all_off()
            return {"status": "все автоматические запуски выключены; включить снова — в настройках автоматизаций"}
        if not automation_id:
            raise ToolError("Нужен automation_id из list_automations.")
        if action == "pause":
            return {"status": STATUS_TITLES[self.pause(automation_id)["status"]]}
        if action == "resume":
            return {"status": STATUS_TITLES[self.resume(automation_id)["status"]]}
        if self._loop is None:
            raise ToolError("Автоматизации ещё не запущены.")
        if action == "run":
            run = asyncio.run_coroutine_threadsafe(self.run_now(automation_id), self._loop).result(CHECK_TIMEOUT)
            return {"status": RUN_TITLES.get(run["status"], run["status"]), "reason": run["reason"]}
        if action == "delete":
            asyncio.run_coroutine_threadsafe(self.delete(automation_id), self._loop).result(CHECK_TIMEOUT)
            return {"status": "удалена вместе с историей запусков"}
        raise ToolError("action — pause, resume, run, delete или all_off.")

    def describe_control(self, args: dict[str, Any]) -> str:
        automation = self.store.get(str(args.get("automation_id", "")))
        name = f"«{automation['title']}»" if automation else str(args.get("automation_id", ""))
        return {"pause": f"Поставить на паузу автоматизацию {name}", "resume": f"Снова включить автоматизацию {name}",
                "run": f"Запустить сейчас автоматизацию {name} (расход — как у обычного запуска)",
                "delete": f"Удалить автоматизацию {name} вместе с историей запусков",
                "all_off": "Выключить все автоматические запуски"}.get(str(args.get("action")), "Автоматизация")

    def describe_create(self, args: dict[str, Any]) -> str:
        return config_module.preview_text(config_module.normalize(args, self.clock()), LIMITS)

    def check_create(self, args: dict[str, Any]) -> None:
        if not self.available:
            raise ToolError("Автоматизации выключены в настройках сервера (PROACTIVE=0).")
        config = config_module.normalize(args, self.clock())
        if config["kind"] == "task" and not self.tasks.enabled:
            raise ToolError("Сложные задачи выключены (TASKS=0): доступны мониторинг и сводки.")

    def reminder_due(self, item: dict[str, Any]) -> None:
        self.event("reminder", f"{item['id']}@{item['at']}", {"напоминание": item.get("text", "")},
                   (str(item["id"]), str(item.get("series") or "")))

    def downloaded(self, file: Any, chat: str = "") -> None:
        try:
            stamp = int(file.stat().st_mtime)
        except OSError:
            stamp = int(self.clock())
        self.event("download", f"{file}|{stamp}", {"имя файла": file.name}, chat=chat)

    # ---------- показ ----------

    def view(self, automation: dict[str, Any], runs: int = 0) -> dict[str, Any]:
        """Для клиентов: без внутренних ключей запусков, данных мониторинга и отметок Trust."""
        tz = schedule.zone(automation["tz"])
        last = self.store.last_result(automation["id"])
        recent = self.store.runs(automation["id"], limit=max(1, runs))
        current = next((r for r in recent if r["status"] in store_module.RUN_ACTIVE), None)
        task = self.tasks.store.get(current["task_id"]) if current and current["task_id"] else None
        watch = self.store.watch(automation["id"]) if automation["kind"] == "monitor" else None
        chat = AUTO_CHAT + automation["id"]
        view = {
            "id": automation["id"], "title": automation["title"], "request": automation["request"],
            "kind": automation["kind"], "kind_title": config_module.KINDS[automation["kind"]],
            "what": config_module.what(automation), "when": schedule.describe(automation["trigger"], tz),
            "tz": automation["tz"], "status": automation["status"],
            "status_title": STATUS_TITLES[automation["status"]], "reason": automation["reason"],
            "next_at": automation["next_at"] if automation["status"] == ACTIVE else None,
            "last_at": automation["last_at"] or None, "version": automation["version"],
            "consent": {"by": automation["consent"]["by"], "at": automation["consent"]["at"]},
            "expires": automation["expires"] or None, "only_changes": automation["only_changes"],
            "misfire": automation["misfire"], "created": automation["created"], "updated": automation["updated"],
            "chat_id": chat if self.chats.exists(chat) else "", "form": config_module.form(automation),
            "last": run_view(last) if last else None,
            "running": {**run_view(current), "task_status": task["status"] if task else "",
                        "task_status_title": TASK_TITLES.get(task["status"], "") if task else ""} if current else None,
        }
        if watch is not None and watch["version"] == automation["version"]:
            view["monitor"] = {"checked": watch["checked"] or None, "errors": watch["errors"],
                               "error": watch.get("error", "") if watch["errors"] else "",
                               "retry_at": watch["retry_at"] or None, "value": watch.get("value")}
        if runs:
            view["runs"] = [run_view(run) for run in recent[:runs]]
        return view

    def summary(self) -> dict[str, Any]:
        """Компактно для /api/state: без списков."""
        unread, latest = self.notifications.counts()
        if not self.available:
            return {"available": False, "enabled": False, "unread": unread, "latest": latest}
        automations = self.store.all()
        upcoming = [a["next_at"] for a in automations if a["status"] == ACTIVE and a["next_at"]]
        waiting = 0
        for run in self.store.active_runs():
            task = self.tasks.store.get(run["task_id"]) if run["task_id"] else None
            waiting += bool(task and task["status"] in ("waiting_confirmation", "waiting_input"))
        return {"available": True, "enabled": self.enabled(), "quiet": quiet(self.store.settings(), self.clock()),
                "active": sum(a["status"] == ACTIVE for a in automations),
                "attention": sum(a["status"] == ATTENTION for a in automations),
                "unread": unread, "latest": latest, "next_at": min(upcoming) if upcoming else None,
                "waiting": waiting}

    def usage(self) -> dict[str, Any]:
        used = self.store.usage(_day(self.clock()))
        return {"model": used.get("model", 0), "model_max": LIMITS["model_day"], "tasks": used.get("tasks", 0),
                "tasks_max": LIMITS["tasks_day"], "web": used.get("web", 0), "web_max": LIMITS["web_day"],
                "active_max": LIMITS["active"]}


def quiet(settings: dict[str, Any], now: float) -> bool:
    """Тихие часы по времени ПК; интервал может переходить через полночь (23:00–08:00)."""
    start, end = settings.get("quiet_from") or "", settings.get("quiet_to") or ""
    if not start or not end or start == end:
        return False
    clock = time.strftime("%H:%M", time.localtime(now))
    return start <= clock < end if start < end else clock >= start or clock < end


def run_view(run: dict[str, Any]) -> dict[str, Any]:
    return {"id": run["id"], "status": run["status"], "status_title": RUN_TITLES.get(run["status"], run["status"]),
            "origin": run["origin"], "planned": run["planned"], "created": run["created"],
            "finished": run["finished"] or None, "task_id": run["task_id"], "reason": run["reason"],
            "result": run["result"], "model": run["model"], "tokens": run["tokens"]}


def _pc(status: Any) -> str:
    if not isinstance(status, dict):
        return "Состояние компьютера: нет данных."
    parts = []
    if isinstance(status.get("cpu_load_percent"), (int, float)):
        parts.append(f"процессор {status['cpu_load_percent']:g}%")
    ram = status.get("ram") or {}
    if isinstance(ram.get("used_percent"), (int, float)):
        parts.append(f"память {ram['used_percent']:g}%")
    disks = [d.get("used_percent") for d in status.get("disks", []) if isinstance(d.get("used_percent"), (int, float))]
    if disks:
        parts.append(f"самый полный диск {max(disks):g}%")
    return "Состояние компьютера: " + (", ".join(parts) if parts else "нет данных") + "."


def _weather(weather: Any) -> str:
    if not isinstance(weather, dict):
        return "Погода: нет данных."
    now, days = weather.get("now") or {}, weather.get("days") or [{}]
    temp = now.get("temp")
    place = str(weather.get("place", "")).split(",")[0]
    shown = f"{round(temp)}°" if isinstance(temp, (int, float)) else "нет данных"
    top = days[0].get("max") if days else None
    return (f"Погода{', ' + place if place else ''}: сейчас {shown}, {now.get('sky') or 'без описания'}"
            + (f"; днём до {round(top)}°" if isinstance(top, (int, float)) else "") + ".")


def _calendar(found: Any) -> str:
    events = (found or {}).get("events", []) if isinstance(found, dict) else []
    if not events:
        return "Календарь: событий на сегодня нет."
    shown = "; ".join(f"{monitor.clean(e.get('start', ''), 20)[-5:] if not e.get('all_day') else 'весь день'} "
                      f"{monitor.clean(e.get('title', ''), 80)}" for e in events[:8])
    return f"Календарь ({len(events)}): {shown}."


def _unread(found: Any) -> str:
    messages = (found or {}).get("messages", []) if isinstance(found, dict) else []
    if not messages:
        return "Почта: непрочитанных во входящих нет."
    shown = "; ".join(f"{monitor.clean(m.get('from', ''), 60)} — {monitor.clean(m.get('subject', ''), 80)}"
                      for m in messages[:5])
    return f"Почта: непрочитанных — {len(messages)}{'+' if len(messages) >= 5 else ''}: {shown}."
