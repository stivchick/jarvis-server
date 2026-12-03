"""Что такое подключение и какие возможности даёт каждый сервис. Здесь только описания, без сети и базы."""

from dataclasses import dataclass, field

# Статусы подключения
NOT_CONNECTED = "not_connected"
PENDING = "pending"          # открыт вход в браузере, ждём ответа сервиса
CONNECTED = "connected"
DISABLED = "disabled"        # отключено пользователем
REAUTH = "reauth"            # доступ отозван или истёк: нужен повторный вход
ERROR = "error"              # последняя проверка не удалась (сеть, сервис)
STATUS_TITLES = {NOT_CONNECTED: "не подключено", PENDING: "ожидает входа", CONNECTED: "подключено",
                 DISABLED: "отключено", REAUTH: "нужен повторный вход", ERROR: "ошибка подключения"}
USABLE = (CONNECTED, ERROR)  # ошибка сети — не отзыв: следующий вызов может пройти

GOOGLE_SCOPE = "https://www.googleapis.com/auth/"


@dataclass(frozen=True)
class Capability:
    """Возможность Джарвиса: переключатель прав (permission) и доступы сервиса, без которых она не работает. any_scope —
    хватит любого из них (чтение Диска: всё или только созданное Джарвисом)."""

    permission: str
    title: str
    service: str
    scopes: tuple[str, ...] = ()
    any_scope: bool = False
    changes: bool = False
    note: str = ""


@dataclass(frozen=True)
class Provider:
    id: str
    title: str
    capabilities: tuple[Capability, ...] = field(default_factory=tuple)
    services: tuple[tuple[str, str], ...] = ()  # (id, название) — для карточек в клиентах


def _g(name: str) -> str:
    return GOOGLE_SCOPE + name


GOOGLE = Provider("google", "Google", (
    Capability("gmail_read", "Читать письма", "gmail", (_g("gmail.readonly"),)),
    Capability("gmail_draft", "Создавать и менять черновики", "gmail", (_g("gmail.compose"),), changes=True),
    Capability("gmail_send", "Отправлять письма (всегда кнопкой)", "gmail", (_g("gmail.compose"),), changes=True,
               note="Доступ Google gmail.compose позволяет и черновики, и отправку: отправку Джарвис включает отдельно."),
    Capability("gmail_modify", "Отмечать прочитанным, архивировать", "gmail", (_g("gmail.modify"),), changes=True),
    Capability("calendar_read", "Смотреть календари и события", "calendar", (_g("calendar.readonly"),)),
    Capability("calendar_write", "Создавать, менять и отменять события", "calendar", (_g("calendar.events"),),
               changes=True),
    Capability("drive_read", "Искать и читать файлы Диска", "drive", (_g("drive.readonly"), _g("drive.file")),
               any_scope=True, note="С drive.file видны только файлы, созданные Джарвисом; весь Диск — drive.readonly."),
    Capability("drive_write", "Создавать папки и загружать файлы", "drive", (_g("drive.file"),), changes=True,
               note="drive.file: Джарвис видит и меняет только то, что создал сам."),
    Capability("docs_read", "Читать документы", "docs", (_g("documents.readonly"),)),
    Capability("docs_write", "Создавать документы и дописывать в созданные", "docs", (_g("drive.file"),),
               changes=True, note="drive.file: менять можно только документы, созданные Джарвисом."),
), (("gmail", "Gmail"), ("calendar", "Google Календарь"), ("drive", "Google Диск"), ("docs", "Google Документы")))

GITHUB = Provider("github", "GitHub", (
    Capability("github_read", "Читать выбранные репозитории", "github"),
    Capability("github_write", "Создавать issues и комментарии (всегда кнопкой)", "github", changes=True),
), (("github", "GitHub"),))

MCP = Provider("mcp", "MCP", (Capability("mcp", "Инструменты подключённых MCP-серверов", "mcp"),), (("mcp", "MCP"),))

PROVIDERS = {provider.id: provider for provider in (GOOGLE, GITHUB, MCP)}
CAPABILITIES = {cap.permission: (provider.id, cap) for provider in PROVIDERS.values() for cap in provider.capabilities}
# Без них аккаунт не опознать (почта для показа и id, чтобы заметить замену аккаунта). Это не доступ к данным.
IDENTITY_SCOPES = ("openid", "email")


def google_scopes(permissions: list[str]) -> list[str]:
    """Доступы Google для выбранных возможностей: только нужные, без полного доступа ко всему."""
    scopes: list[str] = list(IDENTITY_SCOPES)
    for name in permissions:
        provider, cap = CAPABILITIES.get(name, ("", None))
        if provider != "google" or cap is None:
            continue
        chosen = cap.scopes[-1:] if cap.any_scope else cap.scopes  # для чтения Диска по умолчанию — узкий drive.file
        scopes += [scope for scope in chosen if scope not in scopes]
    return scopes


def has_scopes(cap: Capability, granted: list[str]) -> bool:
    if not cap.scopes:
        return True
    present = [scope in granted for scope in cap.scopes]
    return any(present) if cap.any_scope else all(present)


def mask_account(name: str) -> str:
    """Безопасное имя для показа: ivan.petrov@gmail.com -> iv***@gmail.com."""
    name = str(name or "")
    user, at, domain = name.partition("@")
    if not at:
        return name[:2] + "***" if len(name) > 2 else name
    return f"{user[:2]}***@{domain}"
