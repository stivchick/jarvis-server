"""Расписания автоматизаций: проверка, следующий срок, пропущенные сроки, описание словами.

Чистые функции: текущее время передаётся явно, поэтому тесты идут на управляемых часах. Абсолютные моменты — Unix
time (UTC). У повторяющихся хранится календарное правило (время ЧЧ:ММ, дни) и часовой пояс, а следующий срок каждый
раз считается заново от календаря: не «прошлый + 24 часа», поэтому переход на летнее время и перевод часов не сдвигают
серию."""

import calendar
import math
import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from datetime import time as clock_time
from typing import Any

from assistant.errors import ToolError

LOCAL = "local"  # часовой пояс Windows этого ПК (как у напоминаний); летнее время учитывает система
EVERY = {"daily": "каждый день", "weekdays": "по будням", "weekends": "по выходным", "days": "по дням недели",
         "weekly": "раз в неделю", "interval": "через интервал", "monthly": "раз в месяц"}
EVENTS = {"download": "когда закончится загрузка файла", "reminder": "когда наступит напоминание",
          "task": "когда завершится задача"}
DAY_NAMES = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
DAY_KEYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
            **{name: number for number, name in enumerate(DAY_NAMES)}}
MISFIRE = {"skip": "пропустить опоздавший запуск", "grace": "выполнить, если опоздание не больше срока",
           "latest": "выполнить один, последний из пропущенных"}
CLOCK = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
OFFSET = re.compile(r"UTC([+-])(\d{1,2}):?(\d{2})?", re.IGNORECASE)
ON_TIME = 120               # опоздание тика: столько — ещё «вовремя»
MAX_AHEAD_DAYS = 366        # одноразовый запуск — не дальше года
MAX_WALK = 10_000           # страховка в переборе дней и интервалов


def zone(name: str) -> tzinfo | None:
    """None — пояс системы. UTC±ЧЧ:ММ — постоянное смещение. Имена IANA — только если в Python есть их база (tzdata):
    на Windows её нет без отдельного пакета, и тогда честный отказ вместо молчаливой подмены."""
    name = (name or LOCAL).strip()
    if name == LOCAL:
        return None
    if name.upper() == "UTC":
        return timezone.utc
    found = OFFSET.fullmatch(name)
    if found:
        hours, minutes = int(found[2]), int(found[3] or 0)
        if hours > 14 or minutes > 59:
            raise ToolError("Смещение часового пояса — от UTC-14:00 до UTC+14:00.")
        sign = 1 if found[1] == "+" else -1
        return timezone(sign * timedelta(hours=hours, minutes=minutes))
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    except ImportError:
        pass
    raise ToolError(f"Часовой пояс «{name}» не поддерживается на этом ПК. Можно: local (как на ПК) или UTC+03:00.")


def zone_name(name: str) -> str:
    zone(name)  # проверка
    found = OFFSET.fullmatch((name or LOCAL).strip())
    if found:
        return f"UTC{found[1]}{int(found[2]):02}:{int(found[3] or 0):02}"
    return (name or LOCAL).strip()


def _day(stamp: float, tz: tzinfo | None) -> date:
    return datetime.fromtimestamp(stamp, tz).date()


def at(day: date, clock: str, tz: tzinfo | None) -> float:
    """Момент «в этот день в ЧЧ:ММ» по календарю пояса. Несуществующее время (переход на летнее) система сдвигает
    вперёд; повторяющееся при переходе назад — первое из двух."""
    naive = datetime.combine(day, clock_time.fromisoformat(clock))
    if tz is None:
        return naive.astimezone().timestamp()
    return naive.replace(tzinfo=tz).timestamp()


def fits(trigger: dict[str, Any], day: date) -> bool:
    every = trigger["every"]
    if every == "weekdays":
        return day.weekday() < 5
    if every == "weekends":
        return day.weekday() >= 5
    if every in ("days", "weekly"):
        return day.weekday() in trigger["days"]
    if every == "monthly":
        return day.day == min(trigger["day"], calendar.monthrange(day.year, day.month)[1])
    return True


def next_after(trigger: dict[str, Any], after: float, tz: tzinfo | None) -> float | None:
    """Первый срок строго позже after; None — сроков больше нет."""
    kind = trigger["type"]
    if kind == "once":
        return trigger["at"] if trigger["at"] > after else None
    if kind != "schedule":
        return None  # событие: срока нет
    if trigger["every"] == "interval":  # прошедшее время, а не часы на стене: перевод часов интервал не меняет
        start, step = trigger["start"], trigger["hours"] * 3600
        if after < start:
            return start
        return start + (math.floor((after - start) / step) + 1) * step
    day = _day(after, tz)
    for shift in range(400):
        candidate = day + timedelta(days=shift)
        if fits(trigger, candidate):
            moment = at(candidate, trigger["at"], tz)
            if moment > after:
                return moment
    return None


def due(trigger: dict[str, Any], planned: float, now: float, tz: tzinfo | None) -> tuple[float, int]:
    """Последний наступивший срок, начиная с planned (он уже наступил), и сколько более ранних пропущено. Пропущенные
    не накапливаются: выполняется не больше одного (coalescing)."""
    latest, missed = planned, 0
    if trigger["type"] == "schedule" and trigger["every"] == "interval":
        step = trigger["hours"] * 3600
        count = int((now - planned) // step)
        return planned + count * step, count
    for _ in range(MAX_WALK):
        following = next_after(trigger, latest, tz)
        if following is None or following > now:
            break
        latest, missed = following, missed + 1
    return latest, missed


def decide(policy: str, grace: float, planned: float, now: float) -> tuple[bool, str]:
    """Выполнять ли наступивший срок при опоздании now - planned (компьютер спал, был выключен)."""
    late = now - planned
    if late <= ON_TIME or policy == "latest":
        return True, ""
    if policy == "grace" and late <= grace:
        return True, ""
    return False, f"Срок прошёл {_ago(late)} назад: компьютер или Джарвис были выключены."


def _ago(seconds: float) -> str:
    if seconds < 3600:
        return f"{int(seconds // 60)} мин"
    if seconds < 2 * 86400:
        return f"{int(seconds // 3600)} ч"
    return f"{int(seconds // 86400)} дн."


# ---------- проверка того, что прислали модель или форма ----------

def _clock(value: Any) -> str:
    found = CLOCK.fullmatch(str(value or "").strip())
    if not found:
        raise ToolError("Время — в виде ЧЧ:ММ, например 09:00.")
    return f"{int(found[1]):02}:{found[2]}"


def _days(value: Any) -> list[int]:
    items = value if isinstance(value, list) else str(value or "").replace(";", ",").split(",")
    days = set()
    for item in items:
        key = str(item).strip().lower()[:3]
        if key.isdigit() and 0 <= int(key) <= 6:
            days.add(int(key))
        elif key in DAY_KEYS:
            days.add(DAY_KEYS[key])
        elif key:
            raise ToolError("Дни недели — mon, tue, wed, thu, fri, sat, sun.")
    if not days:
        raise ToolError("Не указаны дни недели.")
    return sorted(days)


def parse(raw: dict[str, Any], now: float, tz: tzinfo | None, min_hours: float) -> dict[str, Any]:
    """Проверенный запуск или отказ с понятной причиной. Лишних полей в нём не бывает."""
    kind = str(raw.get("type") or "").strip()
    if kind == "once":
        if raw.get("in_minutes") not in (None, ""):
            try:
                minutes = float(raw["in_minutes"])
            except (TypeError, ValueError) as exc:
                raise ToolError("in_minutes — число минут.") from exc
            if not 1 <= minutes <= MAX_AHEAD_DAYS * 1440:
                raise ToolError("Через сколько минут — от 1 до года.")
            moment = now + minutes * 60
        else:
            text = str(raw.get("when") or raw.get("at") or "").strip()
            try:
                moment = datetime.fromisoformat(text.replace(" ", "T"))
            except ValueError as exc:
                raise ToolError("Время одного запуска — ГГГГ-ММ-ДДTЧЧ:ММ.") from exc
            if moment.tzinfo is None:
                moment = moment.astimezone() if tz is None else moment.replace(tzinfo=tz)
            moment = moment.timestamp()
        if moment <= now:
            raise ToolError("Это время уже прошло.")
        if moment > now + MAX_AHEAD_DAYS * 86400:
            raise ToolError("Не дальше чем через год.")
        return {"type": "once", "at": round(moment)}
    if kind == "schedule":
        every = str(raw.get("every") or "").strip()
        if every not in EVERY:
            raise ToolError(f"Повтор — один из: {', '.join(EVERY)}.")
        trigger: dict[str, Any] = {"type": "schedule", "every": every}
        if every == "interval":
            try:
                hours = float(raw.get("hours"))  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ToolError("Интервал — число часов (hours).") from exc
            if not min_hours <= hours <= 24 * 31:  # отсекает и NaN
                raise ToolError(f"Интервал — от {min_hours:g} ч до 31 дня.")
            trigger.update(hours=round(hours, 2), start=round(now + hours * 3600))
            return trigger
        trigger["at"] = _clock(raw.get("at"))
        if every in ("days", "weekly"):
            days = _days(raw.get("days"))
            if every == "weekly" and len(days) != 1:
                raise ToolError("Раз в неделю — ровно один день.")
            trigger["days"] = days
        if every == "monthly":
            try:
                number = int(raw.get("day"))  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ToolError("Для раза в месяц нужно число месяца (day).") from exc
            if not 1 <= number <= 31:
                raise ToolError("Число месяца — от 1 до 31.")
            trigger["day"] = number
        return trigger
    if kind == "event":
        event = str(raw.get("event") or "").strip()
        if event not in EVENTS:
            raise ToolError(f"Событие — одно из: {', '.join(EVENTS)}.")
        target = re.sub(r"[^0-9A-Za-z_-]", "", str(raw.get("target") or ""))[:40]
        if event in ("reminder", "task") and not target:
            raise ToolError("Для этого события нужен номер напоминания или задачи (target).")
        return {"type": "event", "event": event, "target": target}
    raise ToolError("Запуск бывает once (один раз), schedule (по расписанию) или event (по событию).")


def describe(trigger: dict[str, Any], tz: tzinfo | None) -> str:
    kind = trigger["type"]
    if kind == "once":
        return "один раз, " + datetime.fromtimestamp(trigger["at"], tz).strftime("%d.%m.%Y в %H:%M")
    if kind == "event":
        words = EVENTS[trigger["event"]]
        return words + (f" №{trigger['target']}" if trigger.get("target") else "")
    every = trigger["every"]
    if every == "interval":
        return f"каждые {trigger['hours']:g} ч"
    clock = f"в {trigger['at']}"
    if every in ("days", "weekly"):
        return ("по " if every == "days" else "каждую неделю, ") + ", ".join(DAY_NAMES[d] for d in trigger["days"]) \
            + f" {clock}"
    if every == "monthly":
        return f"каждый месяц {trigger['day']}-го числа {clock}" + (" (или в последний день)" if trigger["day"] > 28
                                                                     else "")
    return f"{EVERY[every]} {clock}"


def period(trigger: dict[str, Any]) -> float:
    """Самый короткий промежуток между запусками (для лимитов и защиты от перевода часов назад)."""
    if trigger["type"] != "schedule":
        return 0.0
    if trigger["every"] == "interval":
        return trigger["hours"] * 3600
    return 86400.0 if trigger["every"] in ("daily", "weekdays", "weekends", "days") else 7 * 86400.0
