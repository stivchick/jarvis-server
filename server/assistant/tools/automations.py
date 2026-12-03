"""Конфигурация автоматизации: проверка того, что прислали модель или форма, и предпросмотр перед включением.

Модель только предлагает: сервер проверяет каждое поле, а включает автоматизацию пользователь — кнопкой, на которой
видна вся конфигурация, или подтверждением в форме после такого же предпросмотра. Инструменты модели (create, list,
control) — в tools/catalog.py; исполнение — core/proactive.py."""

import time
from datetime import datetime, timedelta
from typing import Any

from assistant.core import schedule
from assistant.errors import ToolError
from assistant.tools import monitor

KINDS = {"task": "сложная задача (Gemini)", "monitor": "мониторинг без модели", "digest": "сводка без модели"}
DIGEST_PARTS = {"reminders": "напоминания на сегодня и завтра", "pc": "состояние компьютера", "weather": "погода",
                "calendar": "события Google Календаря на сегодня", "gmail": "непрочитанные письма Gmail"}
MIN_HOURS = {"task": 1.0, "monitor": 0.5, "digest": 1.0}  # самый частый повтор: мониторинг сайта — раз в 30 минут
GRACE = {"once": 3600, "schedule": 6 * 3600, "event": 0}  # насколько опоздавший запуск ещё выполняется
TITLE_CHARS, GOAL_CHARS = 80, 500
MAX_DAYS_VALID = 366


def _line(value: Any, limit: int) -> str:
    return monitor.clean(value, limit)


def normalize(raw: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """Проверенная конфигурация из плоских полей (одинаковых у модели и формы) или ToolError с причиной."""
    now = time.time() if now is None else now
    kind = str(raw.get("kind") or "task").strip()
    if kind not in KINDS:
        raise ToolError("Вид автоматизации — task (задача), monitor (мониторинг) или digest (сводка).")
    tz_name = schedule.zone_name(str(raw.get("tz") or schedule.LOCAL))
    tz = schedule.zone(tz_name)
    if raw.get("event"):
        trigger_raw = {"type": "event", "event": raw.get("event"), "target": raw.get("target")}
    elif raw.get("when") or raw.get("in_minutes") not in (None, ""):
        trigger_raw = {"type": "once", "when": raw.get("when"), "in_minutes": raw.get("in_minutes")}
    else:
        trigger_raw = {"type": "schedule", "every": raw.get("every"), "at": raw.get("at"), "days": raw.get("days"),
                       "hours": raw.get("hours"), "day": raw.get("day")}
    trigger = schedule.parse(trigger_raw, now, tz, MIN_HOURS[kind])
    if kind == "task":
        goal = _line(raw.get("goal"), GOAL_CHARS)
        if len(goal) < 3:
            raise ToolError("Нужна цель (goal): что сделать при каждом запуске.")
        spec: dict[str, Any] = {"goal": goal}
    elif kind == "monitor":
        if trigger["type"] != "schedule":
            raise ToolError("Мониторинг идёт по расписанию: every=interval с hours (не чаще раза в 30 минут) или "
                            "каждый день в at.")
        spec = monitor.check_spec(raw)
    else:
        if trigger["type"] == "event":
            raise ToolError("Сводка бывает по расписанию или один раз.")
        parts = raw.get("parts") or []  # без молчаливой подстановки: сводку без модели называют явно
        parts = [parts] if isinstance(parts, str) else parts
        chosen = [str(part).strip() for part in parts if str(part).strip() in DIGEST_PARTS] if \
            isinstance(parts, list) else []
        if not chosen:
            raise ToolError(f"Части сводки — {', '.join(DIGEST_PARTS)}.")
        spec = {"parts": list(dict.fromkeys(chosen)), "city": _line(raw.get("city"), 60)}
    title = _line(raw.get("title"), TITLE_CHARS) or _title(kind, spec)
    misfire = str(raw.get("misfire") or "grace").strip()
    if misfire not in schedule.MISFIRE:
        raise ToolError("Пропуски — skip, grace или latest.")
    expires = 0.0
    until = str(raw.get("until") or "").strip()
    if until:
        try:
            day = datetime.fromisoformat(until[:10]).date()
        except ValueError as exc:
            raise ToolError("Срок действия (until) — дата ГГГГ-ММ-ДД.") from exc
        expires = schedule.at(day + timedelta(days=1), "00:00", tz)
        if expires <= now or expires > now + MAX_DAYS_VALID * 86400:
            raise ToolError("Срок действия — дата в будущем, не дальше года.")
    request = str(raw.get("request") or "").strip()[:1000]
    return {"title": title, "request": request or (spec.get("goal") if kind == "task" else title), "kind": kind,
            "spec": spec, "trigger": trigger, "tz": tz_name, "misfire": misfire,
            "grace": GRACE[trigger["type"]], "only_changes": bool(raw.get("only_changes")) or kind == "monitor",
            "expires": expires}


def _title(kind: str, spec: dict[str, Any]) -> str:
    if kind == "task":
        return _line(spec["goal"], 40)
    if kind == "monitor":
        if spec["source"] in ("page", "search"):
            return _line("Мониторинг: " + (spec.get("query") or spec.get("url", "")), 60)
        return _line("Мониторинг: " + monitor.describe(spec), 60)
    return "Сводка"


def first_run(config: dict[str, Any], now: float) -> float | None:
    trigger = config["trigger"]
    if trigger["type"] == "event":
        return None
    return schedule.next_after(trigger, now - 1, schedule.zone(config["tz"]))


def what(config: dict[str, Any]) -> str:
    spec = config["spec"]
    if config["kind"] == "task":
        return spec["goal"]
    if config["kind"] == "monitor":
        return monitor.describe(spec)
    return "сводка: " + ", ".join(DIGEST_PARTS[part] for part in spec["parts"]) + \
        (f" ({spec['city']})" if spec.get("city") and "weather" in spec["parts"] else "")


def preview(config: dict[str, Any], limits: dict[str, int], now: float | None = None) -> list[dict[str, str]]:
    """Всё существенное, что пользователь подтверждает: что, когда, как часто, откуда, что можно без него, расход,
    когда закончится, куда придут результаты и что ещё спросит кнопку."""
    now = time.time() if now is None else now
    tz = schedule.zone(config["tz"])
    kind, trigger = config["kind"], config["trigger"]
    following = first_run(config, now)
    when = schedule.describe(trigger, tz)
    if following:
        when += "; первый раз " + datetime.fromtimestamp(following, tz).strftime("%d.%m.%Y %H:%M")
    zone_text = "как на этом ПК" if config["tz"] == schedule.LOCAL else config["tz"]
    lines = [("Что", what(config)), ("Когда", f"{when} (часовой пояс: {zone_text})")]
    if kind == "task":
        lines += [
            ("Источники", "поиск в интернете, страницы, погода и другие инструменты чтения Джарвиса"),
            ("Без вас разрешено", "только искать, читать и готовить итог. Всё, что меняет файлы, программы, "
                                  "напоминания, память или отправляет данные, спросит кнопку"),
            ("Расход", f"каждый запуск — сложная задача, до 16 обращений к Gemini; на все автоматизации не больше "
                       f"{limits['model_day']} обращений и {limits['tasks_day']} задач в сутки"),
        ]
    elif kind == "monitor":
        lines += [
            ("Источник", config["spec"].get("url") or "поиск в интернете (новости)"),
            ("Без вас разрешено", "только прочитать источник и сравнить с прошлой проверкой; Gemini не используется"),
            ("Расход", f"одна проверка за запуск; на все мониторинги не больше {limits['web_day']} в сутки"),
        ]
    else:
        lines += [
            ("Источники", ", ".join(DIGEST_PARTS[part] for part in config["spec"]["parts"])),
            ("Без вас разрешено", "только прочитать эти сведения; Gemini не используется"),
            ("Расход", "без обращений к Gemini"),
        ]
    misfire = {"skip": "опоздавший запуск пропускается",
               "grace": f"опоздавший не больше чем на {config['grace'] // 3600} ч выполняется, иначе пропускается",
               "latest": "из пропущенных выполняется один, последний"}[config["misfire"]]
    if trigger["type"] != "event":
        lines.append(("Если ПК был выключен", misfire + "; пропущенные не накапливаются"))
    if trigger["type"] == "once" or (trigger["type"] == "event" and trigger["event"] == "task"):
        ends = "после одного запуска"
    elif config["expires"]:
        ends = "после " + datetime.fromtimestamp(config["expires"] - 1, tz).strftime("%d.%m.%Y")
    else:
        ends = "пока вы её не выключите или не удалите"
    lines.append(("Окончание", ends))
    lines.append(("Результаты", "уведомление на ПК и телефоне и история запусков" +
                  ("; только если что-то изменилось" if config["only_changes"] else "")))
    if kind == "task":
        lines.append(("Подтверждения", "задача остановится и подождёт кнопки в уведомлении; без вас она ничего не "
                                       "изменит"))
    return [{"name": name, "value": value} for name, value in lines]


def preview_text(config: dict[str, Any], limits: dict[str, int]) -> str:
    return "\n".join([f"Включить автоматизацию «{config['title']}»?"] +
                     [f"{item['name']}: {item['value']}" for item in preview(config, limits)])


def form(automation: dict[str, Any]) -> dict[str, Any]:
    """Плоские поля для формы изменения: те же, что принимает normalize."""
    trigger, spec, tz = automation["trigger"], automation["spec"], schedule.zone(automation["tz"])
    fields: dict[str, Any] = {"title": automation["title"], "kind": automation["kind"], "tz": automation["tz"],
                              "misfire": automation["misfire"], "only_changes": automation["only_changes"]}
    if automation["expires"]:
        fields["until"] = datetime.fromtimestamp(automation["expires"] - 1, tz).strftime("%Y-%m-%d")
    if trigger["type"] == "once":
        fields["when"] = datetime.fromtimestamp(trigger["at"], tz).strftime("%Y-%m-%dT%H:%M")
    elif trigger["type"] == "event":
        fields.update(event=trigger["event"], target=trigger.get("target", ""))
    else:
        fields["every"] = trigger["every"]
        for key in ("at", "hours", "day"):
            if key in trigger:
                fields[key] = trigger[key]
        if "days" in trigger:
            fields["days"] = [list(schedule.DAY_KEYS)[d] for d in trigger["days"]]
    if automation["kind"] == "task":
        fields["goal"] = spec["goal"]
    elif automation["kind"] == "monitor":
        fields.update({k: v for k, v in spec.items() if k != "initial"})
        if "initial" in spec:
            fields["initial"] = spec["initial"]
    else:
        fields.update(parts=spec["parts"], city=spec.get("city", ""))
    return fields

