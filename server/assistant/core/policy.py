"""Что разрешено и что требует кнопки. Единственное место с правилами безопасности агента."""

from dataclasses import dataclass, field
from typing import Any

from assistant.core.command import Command
from assistant.core.tool import Args, Tool
from assistant.errors import ToolError
from assistant.storage.permissions import TITLES, Permissions
from assistant.tools.apps import AppCatalog

MAX_FOUND_URLS = 60


@dataclass
class Trust:
    """Что уже побывало в разговоре. Живёт вместе с историей чата, а не один запрос."""

    tainted: bool = False
    private: bool = False
    found: set[str] = field(default_factory=set)  # адреса из результатов поиска

    def observe(self, tool: Tool) -> None:
        """Вызывается ДО выполнения: чужой текст бывает и в сообщении об ошибке."""
        self.tainted = self.tainted or tool.untrusted
        self.private = self.private or tool.private

    @classmethod
    def load(cls, saved: dict[str, Any]) -> "Trust":
        return cls(saved.get("tainted", False), saved.get("private", False), set(saved.get("found", [])))

    def dump(self) -> dict[str, Any]:
        return {"tainted": self.tainted, "private": self.private, "found": sorted(self.found)[-MAX_FOUND_URLS:]}


class Policy:
    def __init__(self, permissions: Permissions, catalog: AppCatalog | None) -> None:
        self._permissions = permissions
        self._catalog = catalog

    def check_permission(self, tool: Tool, args: Args) -> None:
        needed = [name for name in (tool.permission, tool.also_needs) if name]
        if tool.permission == "apps" and self._catalog and self._catalog.is_browser(args.get("name", "")):
            needed.append("browser")  # программа «браузер» — это тоже управление браузером
        for permission in needed:
            if not self._permissions.allowed(permission):
                raise ToolError(
                    f"Разрешение «{TITLES[permission]}» выключено в настройках. "
                    "Действие не выполнено; скажи об этом пользователю.")

    @staticmethod
    def needs_confirmation(tool: Tool, args: Args, trust: Trust, command: Command = Command()) -> bool:
        if tool.confirm(args):
            return True
        # Слова, которые модель приписывает пользователю, должны быть в его последнем сообщении вместе с глаголом.
        if tool.needs_order and not command.orders(tool.verbs):
            return True
        if tool.must_say and not command.says(tool.must_say(args)):
            return True
        if tool.must_be_named:
            return not command.calls(tool.verbs, tool.must_be_named(args))
        if trust.tainted and trust.private and tool.outbound:
            sent = [[value] for value in tool.outbound(args) if str(value).strip()]
            if sent and not command.names(sent):
                return True
        if not trust.tainted and not (trust.private and tool.opens_url):
            return False
        # В чате уже был чужой текст. Без кнопки — только то, что пользователь назвал сам.
        ordered = command.orders(tool.verbs)
        if ordered and tool.targets and command.names(tool.targets(args)):
            return False
        # Адрес открывается без кнопки, только если он из результатов поиска и пока не читались личные
        # данные: иначе выбором адресов можно передать их наружу. Ссылки со страниц — всегда по кнопке.
        if tool.opens_url:
            found = args.get("url") in trust.found and (ordered or not tool.verbs)
            return trust.private or not found
        return not tool.safe
