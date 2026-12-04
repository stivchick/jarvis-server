"""Сценарии «режим работы»: несколько действий одной фразой.

Шагом бывает только действие из STEP_TOOLS: список зашит в код. Шаги проверяются при создании и заново при
каждом запуске, а выполняет их агент по одному, через те же права и кнопки, что и обычные просьбы."""

import math
import re
from typing import Any
from urllib.parse import urlsplit

from assistant.core.tool import Args, Tool
from assistant.errors import ToolError
from assistant.storage.scenarios import ScenarioStore, Step
from assistant.tools import web
from assistant.tools.apps import AppTools

STEP_TOOLS = ("open_app", "focus_app", "open_url", "set_volume", "computer_do")
STEP_ARGS = {"open_app": ("name",), "focus_app": ("name",), "open_url": ("url",), "set_volume": ("level", "mute"),
             "computer_do": ("app", "name", "action", "role", "text")}
# Шаг Computer Use (server/COMPUTER.md): элемент по роли и имени, ищется заново при каждом запуске, без координат.
DO_ACTIONS = ("click", "double", "right", "invoke", "toggle", "expand", "collapse", "select", "focus", "type", "keys")
MAX_STEPS = 12
MAX_URL = 500
NAME = re.compile(r"[^\W_][\w \-]{1,39}")
WORD = re.compile(r"[^\W\d_]{3,}")


def check_name(name: Any) -> str:
    name = " ".join(str(name).split())
    if not NAME.fullmatch(name) or not WORD.search(name):
        raise ToolError("Имя сценария — от 2 до 40 знаков: буквы, цифры, пробел и дефис.")
    return name


class ScenarioTools:
    """tools — инструменты, которые могут быть шагами; других сценарию не передают."""

    def __init__(self, store: ScenarioStore, tools: dict[str, Tool], apps: AppTools) -> None:
        self._store = store
        self._tools = {name: tools[name] for name in STEP_TOOLS if name in tools}
        self._apps = apps

    # ---------- проверка ----------

    def check_step(self, raw: Any) -> Step:
        """Проверенный шаг: известный инструмент и только его аргументы. Иначе отказ."""
        if not isinstance(raw, dict) or raw.get("tool") not in STEP_TOOLS:
            raise ToolError(f"Шагом сценария может быть только: {', '.join(STEP_TOOLS)}.")
        name = raw["tool"]
        args = {key: value for key, value in raw.items() if key != "tool" and value is not None}
        if set(args) - set(STEP_ARGS[name]):
            raise ToolError(f"У шага {name} лишние параметры.")
        check = getattr(self, f"_check_{name}")
        return {"tool": name, **check(args)}

    def _check_open_app(self, args: Args) -> Args:
        self._apps.check_open(str(args.get("name", "")))
        return {"name": str(args["name"])}

    def _check_focus_app(self, args: Args) -> Args:
        self._tools["open_app"].check({"name": args.get("name", "")})  # та же проверка по AppCatalog
        return {"name": str(args["name"])}

    def _check_computer_do(self, args: Args) -> Args:
        if "computer_do" not in self._tools:
            raise ToolError("Computer Use недоступен: шаг в окне программы не выполнить.")
        app, name = str(args.get("app", "")).strip().lower(), " ".join(str(args.get("name", "")).split())
        action, text = str(args.get("action") or "click"), str(args.get("text") or "")
        if not re.fullmatch(r"[\w.\-]{1,60}", app) or len(name) > 120 or action not in DO_ACTIONS:
            raise ToolError("Шаг в окне: app — процесс программы, name — имя элемента, action — " + ", ".join(DO_ACTIONS))
        if action == "type" and not 1 <= len(text) <= 500 or action != "type" and action != "keys" and not name:
            raise ToolError("Шаг ввода — с текстом до 500 знаков, нажатие — с именем элемента.")
        kept: Args = {"app": app, "name": name, "action": action}
        if args.get("role"):
            kept["role"] = str(args["role"])[:20]
        if text:
            kept["text"] = text
        return kept

    @staticmethod
    def _check_open_url(args: Args) -> Args:
        url = str(args.get("url", "")).strip()
        parts = urlsplit(url) if len(url) <= MAX_URL else None
        if not parts or parts.scheme not in ("http", "https") or not parts.hostname or parts.username \
                or any(c.isspace() or ord(c) < 32 for c in url):
            raise ToolError("Адрес в сценарии — полный, http или https, без пароля.")
        web.check_public_name(url)
        return {"url": url}

    @staticmethod
    def _check_set_volume(args: Args) -> Args:
        level, mute = args.get("level"), args.get("mute")
        kept: Args = {}
        if isinstance(level, (int, float)) and not isinstance(level, bool) and math.isfinite(level) \
                and 0 <= level <= 100:
            kept["level"] = int(level)
        elif level is not None:
            raise ToolError("Громкость — число от 0 до 100.")
        if isinstance(mute, bool):
            kept["mute"] = mute
        elif mute is not None:
            raise ToolError("mute — да или нет.")
        if not kept:
            raise ToolError("Не сказано, какой сделать громкость.")
        return kept

    def check_steps(self, steps: Any) -> list[Step]:
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
            raise ToolError(f"В сценарии должно быть от 1 до {MAX_STEPS} шагов.")
        return [self.check_step(step) for step in steps]

    def check_save(self, args: Args) -> None:
        check_name(args.get("name", ""))
        self.check_steps(args.get("steps"))

    # ---------- инструменты ----------

    def save_scenario(self, name: str, steps: list[Step]) -> str:
        name = check_name(name)
        created = self._store.save(name, self.check_steps(steps))
        return f"Сценарий «{name}» {'создан' if created else 'изменён'}."

    def remove_scenario(self, name: str) -> str:
        if not self._store.remove(name):
            raise ToolError("Такого сценария нет.")
        return f"Сценарий «{check_name(name)}» удалён."

    def list_scenarios(self) -> list[dict[str, Any]]:
        return [{"name": name, "steps": [self.step_text(step) for step in steps]}
                for name, steps in self._store.all()]

    def steps(self, name: str) -> list[Step]:
        found = self._store.get(name)
        if found is None:
            names = ", ".join(f"«{known}»" for known, _ in self._store.all()) or "нет ни одного"
            raise ToolError(f"Такого сценария нет. Сценарии: {names}.")
        return found[1]

    def freeze(self, args: Args) -> Args:
        """Выполнится ровно то, что показано на кнопке, даже если сценарий потом изменят."""
        return {"name": args["name"], "steps": self.steps(args["name"])}

    def expand(self, args: Args) -> list[Step]:
        """Шаги для запуска; проверка каждого — перед самим шагом, в агенте."""
        return list(args["steps"]) if "steps" in args else self.steps(args["name"])

    # ---------- показ ----------

    @staticmethod
    def step_text(step: Step) -> str:
        if step["tool"] == "open_app":
            return f"запустить «{step['name']}»"
        if step["tool"] == "focus_app":
            return f"переключиться на «{step['name']}»"
        if step["tool"] == "open_url":
            return f"открыть {step['url']}"
        if step["tool"] == "computer_do":
            what = {"type": f"ввести «{step.get('text', '')}» в", "keys": f"нажать {step.get('text', '')} в"}.get(
                step.get("action", "click"), "нажать")
            return f"{step['app']}: {what} «{step.get('name', '')}»".replace(" в «»", "")
        parts = [f"громкость {step['level']}%"] if "level" in step else []
        if "mute" in step:
            parts.append("выключить звук" if step["mute"] else "включить звук")
        return ", ".join(parts)

    def _listed(self, steps: list[Step]) -> str:
        return "\n".join(f"{number}. {self.step_text(step)}" for number, step in enumerate(steps, 1))

    def describe_save(self, args: Args) -> str:
        name = check_name(args["name"])
        what = "Изменить" if self._store.get(name) else "Создать"
        return f"{what} сценарий «{name}»:\n{self._listed(self.check_steps(args['steps']))}"

    def describe_run(self, args: Args) -> str:
        return f"Запустить сценарий «{args['name']}»:\n{self._listed(args['steps'])}"
