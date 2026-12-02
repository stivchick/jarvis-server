"""Срабатывание триггеров. Умеет только показать уведомление и произнести текст голосом ПК.

Пока звучит триггер, слово «Джарвис» стоит на паузе: иначе текст триггера микрофон принял бы за команду. Пока
в окне на ПК идёт разговор, триггеры не звучат, а только показываются."""

import logging
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from datetime import time as clock_time
from pathlib import Path
from typing import Any

from assistant.errors import ToolError
from assistant.services.speech import Speaker
from assistant.services.wake import PAUSE_SECONDS, WakeListener
from assistant.storage.rules import Rule, RuleStore
from assistant.tools.triggers import METRICS, condition

log = logging.getLogger(__name__)

SENSOR_SECONDS = 30          # датчики читаются не чаще и только если о них есть правила
COOLDOWN_SECONDS = 600       # одно правило по датчику — не чаще
DOWNLOAD_VOICE_SECONDS = 30  # уведомление о каждой загрузке, голос — не чаще
LATE_SECONDS = 600           # компьютер спал: утреннее, опоздавшее сильнее, уже не нужно
MARGIN = {"disk": 1.0}       # насколько значение должно вернуться, чтобы правило ожило
DEFAULT_MARGIN = 5.0
TWICE = ("cpu_load", "gpu_load")  # скачок на один замер — не повод: нужно два подряд
MAX_ALERTS, ALERT_SECONDS = 20, 24 * 3600
VOICE = "trigger-voice"
VOICE_WAIT = 20
TAIL_SECONDS = 0.7
CPU_SENSORS = re.compile(r"tctl|tdie|package|core max|core average|cpu", re.I)
NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def readings(status: dict[str, Any]) -> dict[str, float]:
    """Показатели из get_pc_status. Чего нет, того в ответе нет."""
    found: dict[str, float] = {}

    def keep(name: str, values: list[Any]) -> None:
        numbers = [float(v) for v in values if isinstance(v, (int, float))]
        if numbers:
            found[name] = max(numbers)

    keep("cpu_load", [status.get("cpu_load_percent")])
    keep("ram", [status.get("ram", {}).get("used_percent")])
    keep("disk", [d.get("used_percent") for d in status.get("disks", [])])
    keep("gpu_load", [g.get("load_percent") for g in status.get("gpu", [])])
    keep("gpu_temp", [g.get("temperature_c") for g in status.get("gpu", [])])
    cpu = []
    for sensor in status.get("sensors", []):
        if sensor.get("kind") == "Temperatures" and CPU_SENSORS.search(sensor.get("sensor", "")):
            number = NUMBER.match(sensor.get("value", ""))
            if number:
                cpu.append(float(number[0].replace(",", ".")))
    keep("cpu_temp", cpu)
    return found


def due_at(rule: Rule, now: float) -> float | None:
    """Когда правило должно было сработать сегодня; None — не сегодня."""
    today = datetime.fromtimestamp(now).date()
    weekend = today.weekday() >= 5
    if (rule.spec["days"] == "weekdays" and weekend) or (rule.spec["days"] == "weekends" and not weekend):
        return None
    return datetime.combine(today, clock_time.fromisoformat(rule.spec["at"])).astimezone().timestamp()


class Triggers:
    """tools — только безопасные инструменты (safe): из них собирается утренняя сводка."""

    def __init__(self, store: RuleStore, speaker: Speaker, wake: WakeListener,
                 tools: dict[str, Callable[..., Any]], status: Callable[[], dict[str, Any]]) -> None:
        self._store = store
        self._speaker = speaker
        self._wake = wake
        self._tools = tools
        self._status = status
        self._alerts: deque[dict[str, Any]] = deque(maxlen=MAX_ALERTS)
        self._lock = threading.Lock()
        self._last_id = 0
        self._sensors_at = float("-inf")
        self._over: dict[int, int] = {}  # сколько замеров подряд порог превышен
        self._voiced_download = float("-inf")
        self._queue: queue.Queue[tuple[str, int]] = queue.Queue(maxsize=10)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.speaking = False

    # ---------- жизнь ----------

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._voice, name="trigger-voice", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None

    # ---------- условия ----------

    def tick(self, now: float | None = None) -> None:
        """Вызывается планировщиком раз в несколько секунд, в отдельном потоке."""
        now = time.time() if now is None else now
        rules = self._store.all()
        for rule in rules:
            if rule.kind == "time":
                self._check_time(rule, now)
        sensors = [rule for rule in rules if rule.kind == "sensor"]
        self._over = {rule.id: self._over.get(rule.id, 0) for rule in sensors}
        if not sensors or 0 <= now - self._sensors_at < SENSOR_SECONDS:
            return
        self._sensors_at = now
        values = readings(self._status())
        for rule in sensors:
            self._check_sensor(rule, values, now)

    def _check_time(self, rule: Rule, now: float) -> None:
        due = due_at(rule, now)
        if due is None or not due <= now < due + LATE_SECONDS or rule.fired >= due or rule.created > due:
            return
        self._store.mark(rule.id, now, True)  # до сообщения: сбой не должен повторять его каждые 5 секунд
        text = self._briefing(rule.spec, now) if rule.spec["say"] == "briefing" else rule.spec["text"]
        self._fire(text, rule.spec["speak"])

    def _check_sensor(self, rule: Rule, values: dict[str, float], now: float) -> None:
        value = values.get(rule.spec["metric"])
        if value is None:  # датчик пропал: это не «норма»
            return
        sign = 1 if rule.spec["direction"] == "above" else -1
        excess = (value - rule.spec["value"]) * sign
        if not rule.armed:
            if excess <= -MARGIN.get(rule.spec["metric"], DEFAULT_MARGIN):
                self._store.mark(rule.id, rule.fired, True)
            self._over[rule.id] = 0
            return
        self._over[rule.id] = self._over.get(rule.id, 0) + 1 if excess > 0 else 0
        needed = 2 if rule.spec["metric"] in TWICE else 1
        if self._over[rule.id] < needed or 0 <= now - rule.fired < COOLDOWN_SECONDS:
            return
        self._over[rule.id] = 0
        self._store.mark(rule.id, now, False)
        name, unit = METRICS[rule.spec["metric"]]
        shown = f"{name[0].upper()}{name[1:]} {value:g}{unit}."
        self._fire(f"{rule.spec['text'] or condition(rule.kind, rule.spec).capitalize()}. {shown}", rule.spec["speak"])

    def downloaded(self, file: Path) -> None:
        """Из download.py после каждой удачной загрузки. Ошибка здесь не должна портить загрузку."""
        try:
            rules = [rule for rule in self._store.all() if rule.kind == "download"]
            if not rules:
                return
            now = time.time()
            loud = now - self._voiced_download >= DOWNLOAD_VOICE_SECONDS
            name = "".join(c if c.isprintable() else " " for c in file.name)[:100]
            for rule in rules:
                self._store.mark(rule.id, now, True)
                words = f"{rule.spec['text'] or 'Загрузка завершена'}: {name}."
                self._fire(words, rule.spec["speak"] and loud)
                if rule.spec["speak"] and loud:
                    self._voiced_download = now
        except Exception:
            log.exception("Триггер о загрузке не сработал")

    def _briefing(self, spec: dict[str, Any], now: float) -> str:
        parts = [spec["text"]] if spec["text"] else []
        try:
            weather = self._tools["get_weather"](spec["city"])
            current, today = weather.get("now", {}), (weather.get("days") or [{}])[0]
            parts.append(f"Погода, {weather['place'].split(',')[0]}: сейчас {_degrees(current.get('temp'))}, "
                         f"{current.get('sky') or 'без описания'}; днём до {_degrees(today.get('max'))}, "
                         f"вероятность осадков {today.get('rain_chance')}%.")
        except (ToolError, KeyError, TypeError, IndexError) as exc:
            log.info("Погода для сводки не получена: %s", exc)
            parts.append("Погоду узнать не удалось.")
        day = datetime.fromtimestamp(now).date()
        items = [item for item in self._tools["list_reminders"]()
                 if datetime.fromtimestamp(item["at"]).date() <= day]
        parts.append("Напоминания на сегодня: " + "; ".join(
            f"{item['due'][-5:]} {item['text']}" for item in items[:10]) + "." if items
            else "Напоминаний на сегодня нет.")
        return " ".join(parts)

    # ---------- действие ----------

    def _fire(self, text: str, speak: bool) -> None:
        log.info("Сработал триггер")  # без текста: в журнале программы личного не бывает
        with self._lock:
            self._last_id = max(self._last_id + 1, int(time.time() * 1000))  # растёт и после перезапуска
            self._alerts.append({"id": self._last_id, "text": text, "at": int(time.time())})
        if speak:
            try:
                self._queue.put_nowait((text, self._speaker.ticket()))  # «стоп» отменит и ещё не прозвучавшее
            except queue.Full:
                log.warning("Очередь голоса триггеров полна, остаётся уведомление")

    def say(self, text: str) -> None:
        """Короткая фраза голосом ПК без записи в уведомления триггеров (сигнал уведомления автоматизации). Пауза
        «Джарвиса» и ожидание диктовки — те же, что у триггера."""
        try:
            self._queue.put_nowait((text, self._speaker.ticket()))
        except queue.Full:
            log.warning("Очередь голоса полна, фраза пропущена")

    def alerts(self) -> list[dict[str, Any]]:
        fresh = time.time() - ALERT_SECONDS
        with self._lock:
            return [dict(item) for item in self._alerts if item["at"] >= fresh]

    def _voice(self) -> None:
        while not self._stop.is_set():
            try:
                text, ticket = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._say(text, ticket)
            except Exception as exc:  # уведомление уже показано
                log.warning("Триггер не озвучен: %s", exc)

    def _say(self, text: str, ticket: int) -> None:
        self.speaking = True  # раньше проверки: окно, открывшее разговор сейчас, подождёт конца фразы
        ended = threading.Event()
        holder = threading.Thread(target=self._hold, args=(ended,), daemon=True)
        try:
            if self._wake.paused(besides=VOICE):
                return
            deadline = time.monotonic() + VOICE_WAIT
            while self._wake.busy():  # пользователь диктует «Джарвису»: пауза выбросила бы его фразу
                if self._stop.is_set() or time.monotonic() > deadline:
                    return
                self._stop.wait(0.3)
            while not self._wake.pause(VOICE):
                if self._stop.is_set() or time.monotonic() > deadline:
                    return
                self._stop.wait(0.3)
            holder.start()
            self._speaker.speak(text, ticket)
            self._stop.wait(TAIL_SECONDS)  # хвост своего голоса «Джарвису» не слышен
        finally:
            ended.set()
            if holder.is_alive():
                holder.join(PAUSE_SECONDS / 3)
            self._wake.resume(VOICE)
            self.speaking = False

    def _hold(self, ended: threading.Event) -> None:
        """Пауза «Джарвиса» истекает сама: длинный текст продлевает её."""
        while not ended.wait(PAUSE_SECONDS / 3) and not self._stop.is_set():
            self._wake.pause(VOICE)


def _degrees(value: Any) -> str:
    return f"{round(value)}°" if isinstance(value, (int, float)) else "нет данных"
