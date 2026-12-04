"""Описание инструмента: всё, что нужно знать о нём агенту и политике, в одной записи."""

from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from google.genai import types

Args = dict[str, Any]
Schema = dict[str, Any]

TEXT: Schema = {"type": "string"}
NUMBER: Schema = {"type": "number"}
ID: Schema = {"type": "integer"}
FLAG: Schema = {"type": "boolean"}

# Чат, из которого пришла просьба: долгому действию нужно знать, куда сообщить результат.
current_chat: ContextVar[str] = ContextVar("current_chat", default="")
# Изображения (id вложений) текущего сообщения пользователя: задача, заведённая этим сообщением, ссылается на них.
current_images: ContextVar[tuple[str, ...]] = ContextVar("current_images", default=())
# Выполняется ли действие после нажатия «Разрешить» (запись в памяти тогда — «подтверждено кнопкой»).
by_button: ContextVar[bool] = ContextVar("by_button", default=False)
# Откуда пришла просьба (для журнала разработчика о кнопках): chat, standard (голос) или live.
current_mode: ContextVar[str] = ContextVar("current_mode", default="chat")


# Смысл внешнего действия. Всё, кроме read, — изменение: свежая кнопка, защита от повтора в задаче, журнал.
EFFECTS = {"read": "чтение", "draft": "черновик", "create": "создание", "change": "изменение", "send": "отправка",
           "publish": "публикация", "delete": "удаление", "share": "изменение доступа", "unknown": "неизвестное действие"}


def choice(*values: str) -> Schema:
    return {"type": "string", "enum": list(values)}


def _never(_: Args) -> bool:
    return False


def always(_: Args) -> bool:
    return True


@dataclass(frozen=True)
class Tool:
    name: str
    about: str
    function: Callable[..., Any]
    props: dict[str, Schema] = field(default_factory=dict)
    required: tuple[str, ...] = ()

    # Политика
    permission: str = ""      # какой переключатель прав нужен
    also_needs: str = ""      # второй переключатель, если одного мало
    untrusted: bool = False   # через него в разговор попадает чужой текст (в нём могут быть «команды»)
    private: bool = False     # личные данные: после них страницы открываются только по кнопке
    # По результату: в нём чужой текст, хотя сам инструмент не untrusted (заметка из «Поделиться»).
    foreign_result: Callable[[Any], bool] = lambda _: False
    safe: bool = False        # можно без кнопки и после чужого текста
    # Обычное обратимое действие (программа, окно, поиск, браузер, звук): по прямой просьбе — без кнопки и после
    # чужого текста, если в последнем сообщении пользователя есть глагол из verbs (уровень «Персональный»).
    everyday: bool = False
    # Существенное (удаление, перезапись): кнопка на любом уровне автономности, даже по прямой просьбе.
    critical: Callable[[Args], bool] = _never
    opens_url: bool = False   # обращается по адресу, выбранному моделью
    confirm: Callable[[Args], bool] = _never          # требует кнопки при любых обстоятельствах
    # После чужого текста — без кнопки, только если в команде пользователя есть и глагол, и все цели.
    verbs: tuple[str, ...] = ()
    targets: Callable[[Args], Iterable[Iterable[str]]] | None = None
    # Имя из аргументов, которое пользователь обязан назвать сам в последнем сообщении. Иначе кнопка — всегда.
    must_be_named: Callable[[Args], str] | None = None
    # Без кнопки — только если в последнем сообщении пользователя есть глагол из verbs (без «не»)...
    needs_order: bool = False
    # ...и прозвучал этот текст из аргументов (все его слова). Где модель пишет за пользователя (память).
    must_say: Callable[[Args], str] | None = None
    # Инструмент из нескольких шагов [{"tool": имя, ...аргументы}]: агент проводит каждый через права и кнопки.
    expand: Callable[[Args], list[Args]] | None = None
    check_step: Callable[[Args], Args] | None = None  # проверка шага прямо перед выполнением
    check: Callable[[Args], None] | None = None       # отказать до показа кнопки
    freeze: Callable[[Args], Args] | None = None      # уточнить аргументы на момент показа кнопки...
    freezes: Callable[[Args], bool] = _never          # ...если для них это нужно
    found_urls: Callable[[Any], Iterable[str]] | None = None  # адреса из результата, открываемые без кнопки
    # Текст из аргументов, который уйдёт внешнему сервису (поисковику, погоде). После чужого текста и личных данных
    # без кнопки — только если пользователь сам назвал его: иначе им можно вынести личное наружу.
    outbound: Callable[[Args], Iterable[str]] | None = None

    # Показ пользователю
    title: str = ""
    describe: Callable[[Args], str] | None = None
    render: Callable[[Any], str] = str                # текст результата после кнопки
    # Делит результат на часть для модели и текст только для пользователя: тот идёт в чат мимо модели.
    for_user: Callable[[Any], tuple[Any, str]] | None = None
    gives_file: bool = False                          # результат — ссылка на файл

    # Журнал действий: какие аргументы увидит модель в следующих сообщениях. Только пути, имена и параметры:
    # не тексты, не запросы и не заголовки окон. По умолчанию — только название инструмента и итог.
    journal: tuple[str, ...] = ()
    # Числа из результата (сколько найдено). Других данных результата в журнале не бывает.
    journal_counts: Callable[[Any], dict[str, int]] | None = None
    unfinished: Callable[[Any], bool] = _never        # по результату: действие начато, но ещё идёт
    # Личные тексты из результата (записи памяти): их слова потом уходят наружу только названными пользователем.
    reveals: Callable[[Any], Iterable[str]] | None = None
    # Результат нужен и в следующих сообщениях чата (прочитанный документ, найденное): сохраняется в базе.
    keep_result: bool = False

    # Сложные задачи. mode: "" — виден модели всегда, "chat" — только в обычном ответе, "task" — только при
    # выполнении задачи (управление её ходом). starts_task — заводит задачу: только первым вызовом ответа на слова
    # пользователя, после чужого текста — по кнопке.
    mode: str = ""
    starts_task: bool = False
    # Получает в аргумент request последнее сообщение пользователя (подставляет Agent, модель его не задаёт).
    takes_request: bool = False
    # Повтор с теми же аргументами — не дубль (клик, прокрутка, клавиши Computer Use): задача его не запрещает.
    repeatable: bool = False
    # Общий изменяемый ресурс (core/resources.py): "desktop" — окна, программы, клавиатура, звук, браузер; "files" —
    # изменение файлов. Действия над одним ресурсом не идут одновременно ни из чата, ни из задачи, ни по кнопке.
    resource: str = ""
    # Что инструмент делает во внешнем сервисе (интеграции, MCP): одно из EFFECTS. Пусто — как раньше, по safe и
    # keep_result. Явное значение решает само: чтение не меняет ничего, всё остальное (и unknown) — меняет.
    effect: str = ""

    @property
    def changes(self) -> bool:
        """Меняет что-то вне разговора (файл, программу, напоминание, память, письмо): повтор не безвреден. Безопасные и
        читающие (их результат сохраняется для следующих сообщений) — не меняют."""
        if self.effect:
            return self.effect != "read"
        return not (self.safe or self.keep_result)

    def declaration(self) -> types.FunctionDeclaration:
        return types.FunctionDeclaration(
            name=self.name, description=self.about,
            parameters_json_schema={"type": "object", "properties": self.props, "required": list(self.required)})

    def describe_call(self, args: Args) -> str:
        """Текст возле кнопок «Разрешить» и «Отмена»."""
        if self.describe:
            return self.describe(args)
        return f"{self.title or self.name}: {', '.join(str(v) for v in args.values())}"
