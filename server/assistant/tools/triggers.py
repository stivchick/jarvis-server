"""Инструменты триггеров: создать (только по кнопке), показать, удалить. Срабатывают они в services/triggers.py.

Действие у триггера одно: сказать текст и показать уведомление. Запускать, печатать, отправлять и закрывать
триггеру нечем — такого поля в правиле нет."""

import re
from typing import Any

from assistant.errors import ToolError
from assistant.storage.rules import Rule, RuleStore

KINDS = ("time", "sensor", "download")
METRICS = {
    "cpu_load": ("загрузка процессора", "%"), "gpu_load": ("загрузка видеокарты", "%"),
    "ram": ("занятость памяти", "%"), "disk": ("занятость самого полного диска", "%"),
    "cpu_temp": ("температура процессора", "°"), "gpu_temp": ("температура видеокарты", "°"),
}
DAYS = {"daily": "каждый день", "weekdays": "по будням", "weekends": "по выходным"}
SAYS = ("text", "briefing")
CLOCK = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
MAX_TEXT = 200


def _line(text: Any) -> str:
    text = " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())
    if len(text) > MAX_TEXT:
        raise ToolError(f"Текст триггера — не длиннее {MAX_TEXT} знаков.")
    return text


def parse(kind: str, text: str = "", at: str = "", days: str = "daily", say: str = "text", city: str = "",
          metric: str = "", direction: str = "above", value: float | None = None,
          speak: bool = True) -> dict[str, Any]:
    """Проверенное правило или отказ. Лишних полей в нём не бывает."""
    if kind not in KINDS:
        raise ToolError("Триггер бывает по времени (time), датчику (sensor) и концу загрузки (download).")
    spec: dict[str, Any] = {"text": _line(text), "speak": bool(speak)}
    if kind == "time":
        found = CLOCK.fullmatch(str(at).strip())
        if not found or days not in DAYS or say not in SAYS:
            raise ToolError("Для триггера по времени нужны at в виде ЧЧ:ММ и days: daily, weekdays или weekends.")
        spec.update(at=f"{int(found[1]):02}:{found[2]}", days=days, say=say, city=_line(city))
        if say == "text" and not spec["text"]:
            raise ToolError("Не сказано, что сообщить.")
    elif kind == "sensor":
        if metric not in METRICS or direction not in ("above", "below"):
            raise ToolError(f"Показатели: {', '.join(METRICS)}; direction — above или below.")
        try:
            limit = float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ToolError("Не указан порог.") from exc
        if not 1 <= limit <= (120 if metric.endswith("temp") else 100):  # отсекает и NaN
            raise ToolError("Такой порог никогда не сработает.")
        spec.update(metric=metric, direction=direction, value=limit)
    return spec


def condition(kind: str, spec: dict[str, Any]) -> str:
    if kind == "time":
        return f"{DAYS[spec['days']]} в {spec['at']}"
    if kind == "sensor":
        name, unit = METRICS[spec["metric"]]
        return f"{name} {'выше' if spec['direction'] == 'above' else 'ниже'} {spec['value']:g}{unit}"
    return "загрузка завершена"


def action(spec: dict[str, Any]) -> str:
    what = "сказать погоду и напоминания" if spec.get("say") == "briefing" else "сообщить"
    text = f": «{spec['text']}»" if spec["text"] else ""
    return what + text + ("" if spec["speak"] else " (без голоса, только уведомление)")


def describe(args: dict[str, Any]) -> str:
    spec = parse(**args)
    return f"Создать триггер: {condition(args['kind'], spec)} → {action(spec)}"


class TriggerTools:
    def __init__(self, store: RuleStore) -> None:
        self._store = store

    def add_trigger(self, **args: Any) -> str:
        spec = parse(**args)
        number = self._store.add(args["kind"], spec)
        return f"Триггер №{number} создан: {condition(args['kind'], spec)} → {action(spec)}."

    def list_triggers(self) -> list[dict[str, Any]]:
        return [self._shown(rule) for rule in self._store.all()]

    @staticmethod
    def _shown(rule: Rule) -> dict[str, Any]:
        return {"id": rule.id, "when": condition(rule.kind, rule.spec), "action": action(rule.spec)}

    def remove_trigger(self, trigger_id: int) -> str:
        if not self._store.remove(int(trigger_id)):
            raise ToolError("Триггера с таким номером нет.")
        return f"Триггер №{int(trigger_id)} удалён."
