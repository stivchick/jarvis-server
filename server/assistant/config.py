"""Все настройки: .env и config.json. Другие модули окружение напрямую не читают."""

import json
import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, TypeVar

from dotenv import load_dotenv

log = logging.getLogger(__name__)

SERVER_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = SERVER_DIR.parent
BROWSER_PROFILE_DIR = SERVER_DIR / "browser-profile"
LOG_PATH = SERVER_DIR / "assistant.log"

DEFAULT_PROMPT = (
    "Ты голосовой ассистент. Отвечай на языке пользователя, по делу и разговорным "
    "стилем: ответ могут озвучить."
)
MIN_SECURE_KEY_LENGTH = 24
DEFAULT_TTS_RATE = 1.4  # во столько раз быстрее обычной речи
Number = TypeVar("Number", int, float)


# ---------- .env ----------

@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = field(repr=False)
    api_access_key: str = field(repr=False)
    github_gist_token: str = field(repr=False)
    gemini_model: str
    gemini_timeout_seconds: int
    history_max_messages: int
    history_max_chars: int
    history_summary: bool
    max_audio_mb: float
    system_prompt: str
    port: int
    tunnel_enabled: bool
    gist_id: str
    cloudflared_path: str
    default_city: str
    lhm_url: str
    wake_words: tuple[str, ...]
    jarvis_debug: bool
    vosk_model_path: str
    tts_rate: float
    follow_up_seconds: int
    ollama_url: str
    semantic_model: str
    tasks_enabled: bool
    proactive_enabled: bool
    pc_config_path: Path
    db_path: Path
    permissions_path: Path
    gist_id_path: Path = SERVER_DIR / "gist_id.txt"
    # Внешние сервисы (server/INTEGRATIONS.md). OAuth-клиент Google типа «Desktop app»: его секрет не считается тайной
    # по правилам Google для настольных приложений, но всё равно не печатается и не уходит модели.
    integrations_enabled: bool = True
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    mcp_config_path: Path = SERVER_DIR / "mcp.json"
    # JARVIS Live (server/LIVE.md): выключен, пока не включён и не названа модель Live.
    live_enabled: bool = False
    live_model: str = ""
    live_voice: str = ""
    # Пределы Live выбирает пользователь в окне и на телефоне (core/live.py); здесь — тайм-аут бездействия по
    # умолчанию и необязательный административный предел расходов, минут в день (0 — нет). Прежние
    # LIVE_MAX_SESSION_MINUTES и LIVE_MAX_DAILY_MINUTES выбор пользователя больше не ограничивают и не читаются.
    live_idle_timeout_seconds: int = 60
    live_spend_cap_minutes: int = 0
    # Поиск YouTube (tools/search.py): с ключом — официальный YouTube Data API v3, без него — страница поиска YouTube.
    youtube_api_key: str = field(default="", repr=False)
    # File Hub (server/FILES.md): предел одного файла в обе стороны и прямой доступ к файлам рабочего стола.
    transfer_max_mb: int = 1024
    desktop_files: bool = True
    # Другая папка вместо настоящего рабочего стола (тесты): путь или off. Пусто — рабочий стол Windows.
    desktop_override: str = ""

    @property
    def max_audio_bytes(self) -> int:
        return int(self.max_audio_mb * 1024 * 1024)


def _text(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def _required(name: str) -> str:
    value = _text(name)
    if not value:
        raise RuntimeError(f"Не задана переменная {name}. Скопируйте .env.example в .env и заполните.")
    return value


def _number(name: str, default: Number, kind: Callable[[str], Number]) -> Number:
    raw = _text(name)
    try:
        return kind(raw) if raw else default
    except ValueError as exc:
        raise RuntimeError(f"В .env неверное число {name}={raw}") from exc


def _load_env() -> None:
    load_dotenv(SERVER_DIR / ".env", encoding="utf-8-sig")


def load_port() -> int:
    """Порт нужен окну раньше остальных настроек: проверить, не запущен ли уже сервер."""
    _load_env()
    return _number("PORT", 8000, int)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Читается один раз: после чтения секреты убираются из окружения."""
    _load_env()
    words = _text("WAKE_WORDS", "джарвис,джервис,жарвис").split(",")
    settings = Settings(
        gemini_api_key=_required("GEMINI_API_KEY"),
        api_access_key=_required("API_ACCESS_KEY"),
        github_gist_token=_text("GITHUB_GIST_TOKEN"),
        gemini_model=_text("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        gemini_timeout_seconds=_number("GEMINI_TIMEOUT_SECONDS", 60, int),
        history_max_messages=max(0, _number("HISTORY_MAX_MESSAGES", 200, int)),
        history_max_chars=max(0, _number("HISTORY_MAX_CHARS", 40_000, int)),
        history_summary=_text("HISTORY_SUMMARY", "1") != "0",
        max_audio_mb=min(14.0, _number("MAX_AUDIO_MB", 10.0, float)),
        system_prompt=_text("SYSTEM_PROMPT", DEFAULT_PROMPT),
        port=_number("PORT", 8000, int),
        tunnel_enabled=_text("TUNNEL") == "1",
        gist_id=_text("GIST_ID"),
        cloudflared_path=_text("CLOUDFLARED_PATH"),
        default_city=_text("DEFAULT_CITY"),
        lhm_url=_text("LHM_URL", "http://127.0.0.1:8085/data.json"),
        wake_words=tuple(w.strip().lower() for w in words if w.strip()),
        jarvis_debug=_text("JARVIS_DEBUG") == "1",
        vosk_model_path=_text("VOSK_MODEL_PATH"),
        tts_rate=min(3.0, max(0.5, _number("TTS_RATE", DEFAULT_TTS_RATE, float))),
        follow_up_seconds=min(30, max(3, _number("FOLLOW_UP_SECONDS", 8, int))),
        ollama_url=_text("OLLAMA_URL", "http://127.0.0.1:11434"),
        semantic_model=_text("SEMANTIC_MODEL", "bge-m3"),
        tasks_enabled=_text("TASKS", "1") != "0",
        proactive_enabled=_text("PROACTIVE", "1") != "0",
        pc_config_path=Path(os.getenv("ASSISTANT_CONFIG") or SERVER_DIR / "config.json"),
        db_path=Path(os.getenv("ASSISTANT_DB") or SERVER_DIR / "data.db"),
        permissions_path=Path(os.getenv("ASSISTANT_PERMISSIONS") or SERVER_DIR / "permissions.json"),
        integrations_enabled=_text("INTEGRATIONS", "1") != "0",
        google_client_id=_text("GOOGLE_CLIENT_ID"),
        google_client_secret=_text("GOOGLE_CLIENT_SECRET"),
        mcp_config_path=Path(os.getenv("ASSISTANT_MCP_CONFIG") or SERVER_DIR / "mcp.json"),
        live_enabled=_text("LIVE_ENABLED", "0") == "1",
        live_model=_text("GEMINI_LIVE_MODEL"),
        live_voice=_text("GEMINI_LIVE_VOICE"),
        live_idle_timeout_seconds=max(15, min(600, _number("LIVE_IDLE_TIMEOUT_SECONDS", 60, int))),
        live_spend_cap_minutes=max(0, min(1440, _number("LIVE_SPEND_CAP_MINUTES", 0, int))),
        youtube_api_key=_text("YOUTUBE_API_KEY"),
        transfer_max_mb=max(1, min(20_000, _number("TRANSFER_MAX_MB", 1024, int))),
        desktop_files=_text("DESKTOP_FILES", "1") != "0",
        desktop_override=os.getenv("ASSISTANT_DESKTOP", ""),
    )
    # Чтобы ключи не получали запускаемые программы и cloudflared.
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "API_ACCESS_KEY", "GITHUB_GIST_TOKEN", "GOOGLE_CLIENT_SECRET",
                 "GOOGLE_CLIENT_ID", "YOUTUBE_API_KEY"):
        os.environ.pop(name, None)
    return settings


def check_access_key(settings: Settings, pc_enabled: bool) -> None:
    if (pc_enabled or settings.tunnel_enabled) and len(settings.api_access_key) < MIN_SECURE_KEY_LENGTH:
        raise RuntimeError(
            f"С управлением ПК или туннелем API_ACCESS_KEY должен быть не короче {MIN_SECURE_KEY_LENGTH} символов.")
    if settings.tunnel_enabled and len(set(settings.api_access_key)) < 12:
        log.warning("API_ACCESS_KEY легко угадать, а сервер открыт в интернет. Сгенерируйте случайный ключ.")


# ---------- config.json ----------

@dataclass(frozen=True)
class AppSpec:
    """Разрешённая программа."""

    command: str = ""
    args: tuple[str, ...] = ()
    processes: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    allow_input: bool = False
    force_close: bool = False

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "AppSpec":
        process = raw.get("process") or ()
        return cls(
            command=raw.get("command") or "",
            args=tuple(raw.get("args") or ()),
            processes=(process,) if isinstance(process, str) else tuple(process),
            aliases=tuple(a.lower() for a in raw.get("aliases") or ()),
            allow_input=raw.get("allow_input") is True,
            force_close=raw.get("force_close") is True,
        )


@dataclass(frozen=True)
class DownloadConfig:
    """Раздел downloads. Без него и с пустым allow скачивание заблокировано полностью."""

    allow: tuple[str, ...] = ()
    folder: str = ""  # пусто — первая из folders
    max_mb: float = 500
    extra_types: frozenset[str] = frozenset()

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "DownloadConfig":
        allow, types = raw.get("allow") or (), raw.get("extra_types") or ()
        if isinstance(allow, str) or isinstance(types, str):
            raise TypeError("allow и extra_types — это списки")
        return cls(
            allow=tuple(str(a) for a in allow),
            folder=os.path.expandvars(str(raw.get("folder") or "")),
            max_mb=min(20_000.0, max(1.0, float(raw.get("max_mb") or cls.max_mb))),
            extra_types=frozenset("." + str(t).strip().lower().lstrip(".") for t in types),
        )


@dataclass(frozen=True)
class PcConfig:
    folders: list[Path] = field(default_factory=list)
    apps: dict[str, AppSpec] = field(default_factory=dict)
    downloads: DownloadConfig = DownloadConfig()


def load_pc_config(path: Path) -> PcConfig | None:
    """None — файла нет, управление компьютером выключено."""
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        folders = [Path(os.path.expandvars(f)).expanduser().resolve() for f in raw.get("folders", [])]
        items = list(raw.get("apps", {}).items())
        downloads_raw = raw.get("downloads") or {}
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        raise RuntimeError(f"Ошибка в {path}: {exc}. В путях пишите / вместо \\.") from exc
    apps: dict[str, AppSpec] = {}
    for name, value in items:
        try:
            apps[name.lower()] = AppSpec.from_raw(value)
        except (AttributeError, TypeError) as exc:  # одна ошибка не должна мешать остальным программам
            log.warning("config.json: программа «%s» пропущена, описание неверное: %s", name, exc)
    try:
        downloads = DownloadConfig.from_raw(downloads_raw)
    except (AttributeError, TypeError, ValueError) as exc:  # ошибка в списке не должна его расширить
        log.warning("config.json: раздел downloads неверный, скачивание выключено: %s", exc)
        downloads = DownloadConfig()
    return PcConfig(folders, apps, downloads)
