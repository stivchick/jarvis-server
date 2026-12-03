"""Что разрешено и что требует кнопки. Единственное место с правилами безопасности агента."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from assistant.core.command import Command, personal_leaks, personal_marks
from assistant.core.tool import Args, Tool
from assistant.errors import ToolError
from assistant.storage.permissions import TITLES, Permissions
from assistant.tools.apps import AppCatalog

MAX_FOUND_URLS = 60


@dataclass
class Trust:
    """Что уже побывало в разговоре. Живёт вместе с историей чата, а не один запрос."""

    tainted: bool = False   # был чужой текст: страницы, файлы, поиск, присланное
    private: bool = False   # читались личные данные: страницы открываются только по кнопке
    found: set[str] = field(default_factory=set)  # адреса из результатов поиска
    # Основы слов записей долговременной памяти, которые видела модель (любой категории). Запомнить — не значит
    # разрешить отправлять наружу: такие слова уходят во внешний сервис, только если пользователь назвал их сам.
    personal: set[str] = field(default_factory=set)

    def observe(self, tool: Tool) -> None:
        """Вызывается ДО выполнения: чужой текст бывает и в сообщении об ошибке."""
        self.tainted = self.tainted or tool.untrusted
        self.private = self.private or tool.private

    def reveal(self, texts: Iterable[str]) -> None:
        """Вызывается ДО того, как модель увидит записи памяти. Отметка не снимается до конца чата."""
        for text in texts:
            self.personal.update(personal_marks(str(text)))

    def merge(self, other: "Trust") -> None:
        """Отметки только добавляются: задача и чат обмениваются ими, ничего не снимая."""
        self.tainted = self.tainted or other.tainted
        self.private = self.private or other.private
        self.found |= other.found
        self.personal |= other.personal

    @classmethod
    def load(cls, saved: dict[str, Any]) -> "Trust":
        return cls(saved.get("tainted", False), saved.get("private", False), set(saved.get("found", [])),
                   set(saved.get("personal", [])))

    def dump(self) -> dict[str, Any]:
        """personal не обрезается: потеря основы открыла бы утечку. Её объём ограничен самой памятью."""
        return {"tainted": self.tainted, "private": self.private, "found": sorted(self.found)[-MAX_FOUND_URLS:],
                "personal": sorted(self.personal)}


class Policy:
    def __init__(self, permissions: Permissions, catalog: AppCatalog | None) -> None:
        self._permissions = permissions
        self._catalog = catalog

    def level(self) -> str:
        """Уровень автономности: cautious, personal (по умолчанию), extended."""
        return self._permissions.autonomy()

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
    def outgoing(tool: Tool, args: Args) -> list[str]:
        """Что уйдёт внешнему сервису: текст запроса (outbound) и адрес, выбранный моделью."""
        values = [str(value) for value in (tool.outbound(args) if tool.outbound else [])]
        if tool.opens_url:
            values.append(str(args.get("url", "")))
        return [value for value in values if value.strip()]

    @staticmethod
    def leaks(tool: Tool, args: Args, trust: Trust, command: Command = Command()) -> set[str]:
        """Слова записей памяти в том, что уйдёт наружу, кроме названных пользователем в последнем сообщении.
        Независимо от чужого текста: без него модель тоже может сама вписать личное в запрос."""
        return personal_leaks(Policy.outgoing(tool, args), trust.personal, command.text)

    @staticmethod
    def needs_confirmation(tool: Tool, args: Args, trust: Trust, command: Command = Command(),
                           level: str = "personal") -> bool:
        return bool(Policy.reason(tool, args, trust, command, level))

    @staticmethod
    def reason(tool: Tool, args: Args, trust: Trust, command: Command = Command(), level: str = "personal") -> str:
        """Почему нужна кнопка (категория для журнала разработчика) или "" — не нужна. level — уровень автономности.
        Всё выше проверки уровня (confirm, critical, задачи, личное из памяти, слова пользователя для памяти и
        сценариев, критичное) действует на любом уровне."""
        if tool.confirm(args):
            return "always"
        if tool.critical(args):  # удаление, перезапись — кнопкой на любом уровне, «Расширенный» тоже
            return "critical"
        if tool.starts_task and trust.tainted:  # чужой текст не заводит задач: только кнопкой пользователя
            return "task_after_foreign_text"
        if trust.personal and Policy.leaks(tool, args, trust, command):
            return "personal_data_outbound"
        # Слова, которые модель приписывает пользователю, должны быть в его последнем сообщении вместе с глаголом.
        if tool.needs_order and not command.orders(tool.verbs):
            return "not_ordered"
        if tool.must_say and not command.says(tool.must_say(args)):
            return "not_said"
        if tool.must_be_named:
            return "" if command.calls(tool.verbs, tool.must_be_named(args)) else "not_named"
        if trust.tainted and trust.private and tool.outbound:
            sent = [str(value) for value in tool.outbound(args) if str(value).strip()]
            # Запрос наружу после чужого текста и личных данных: из слов пользователя. В «Осторожном» — все слова,
            # иначе большая часть (модель уточняет запрос: «гайд Линг Mobile Legends») и все длинные числа.
            said = command.names([[value] for value in sent]) if level == "cautious" else command.covers(sent)
            if sent and not said:
                return "private_outbound"
        if level == "cautious" and tool.changes and tool.mode != "task":
            return "cautious"  # «Осторожный»: всё, что меняет что-то вне разговора, — кнопкой
        if tool.everyday and level in ("personal", "extended"):  # шаги сценария («scenario») — по-прежнему
            # Прямая просьба пользователя — достаточное согласие на обычное обратимое действие, даже если в чате уже
            # был чужой текст (результаты поиска, страница): нужен глагол в его последнем сообщении, а если у действия
            # есть цель (программа) — и она названа им самим. «Расширенный» — и без этого.
            if level == "extended" or not trust.tainted:
                return ""
            if command.orders(tool.verbs) and (tool.targets is None or command.names(tool.targets(args))):
                return ""
        if not trust.tainted and not (trust.private and tool.opens_url):
            return ""
        # В чате уже был чужой текст. Без кнопки — только то, что пользователь назвал сам.
        ordered = command.orders(tool.verbs)
        if ordered and tool.targets and command.names(tool.targets(args)):
            return ""
        # Адрес открывается без кнопки, только если он из результатов поиска и пока не читались личные
        # данные: иначе выбором адресов можно передать их наружу. Ссылки со страниц — всегда по кнопке.
        if tool.opens_url:
            found = args.get("url") in trust.found and (ordered or not tool.verbs)
            return "url_after_private" if trust.private else ("" if found else "url_not_from_search")
        return "" if tool.safe else ("not_ordered_after_foreign_text" if tool.everyday else "after_foreign_text")
