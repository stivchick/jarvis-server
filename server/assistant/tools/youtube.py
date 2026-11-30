"""Субтитры ролика YouTube для пересказа. Само видео не скачивается. Субтитры — чужой текст."""

import logging
import re
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import requests
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api import _errors as refusals

from assistant.errors import ToolError

log = logging.getLogger(__name__)

TIMEOUT = 15
MAX_PART_CHARS = 12000  # столько же, сколько у read_page
LANGUAGES = ("ru", "en")  # если их нет, берутся любые имеющиеся
CACHE_SECONDS = 600
CACHE_SIZE = 4
SITES = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")

NO_SUBTITLES = "У этого видео нет субтитров, поэтому пересказать его нельзя."
REFUSALS: tuple[tuple[type[Exception], str], ...] = (
    (refusals.TranscriptsDisabled, NO_SUBTITLES),
    (refusals.NoTranscriptFound, NO_SUBTITLES),
    (refusals.RequestBlocked, "YouTube отказал: принял запросы с этого компьютера за автоматические. "
                              "Попробуйте позже."),
    (refusals.AgeRestricted, "YouTube отказал: у видео возрастное ограничение, без входа в аккаунт субтитры не даются."),
    (refusals.VideoUnavailable, "Видео недоступно: возможно, оно удалено или ссылка неверна."),
    (refusals.VideoUnplayable, "YouTube отказал: это видео сейчас нельзя посмотреть (например, оно закрытое, "
                               "ещё не вышло или недоступно в вашей стране)."),
    (refusals.PoTokenRequired, "YouTube отказал: для субтитров этого видео нужна проверка браузера."),
)


class _Session(requests.Session):
    """У библиотеки своих таймаутов нет."""

    def __init__(self) -> None:
        super().__init__()
        self.trust_env = False

    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", TIMEOUT)
        return super().request(method, url, **kwargs)


# Чтобы следующая часть не стоила новых запросов: на частые YouTube отвечает отказом.
_cache: dict[str, tuple[float, str, bool, list[str]]] = {}
_lock = threading.Lock()


def video_id(url: str) -> str:
    """Номер ролика из ссылки. Дальше в сеть уходит только он, и только на YouTube."""
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        parts, host = None, ""
    found = ""
    # Схема обязательна: по ней Command сверяет адрес с командой целиком, а не по отдельным словам.
    if parts and parts.scheme in ("http", "https"):
        path = parts.path.strip("/").split("/")
        if host == "youtu.be":
            found = path[0]
        elif host in SITES:
            if path == ["watch"]:
                found = parse_qs(parts.query).get("v", [""])[0]
            elif len(path) == 2 and path[0] in ("shorts", "live", "embed"):
                found = path[1]
    if not VIDEO_ID.fullmatch(found):
        raise ToolError("Нужна ссылка на видео YouTube вида https://www.youtube.com/watch?v=… или https://youtu.be/…")
    return found


def _split(text: str) -> list[str]:
    """Части не длиннее MAX_PART_CHARS, по возможности без разрыва слов."""
    parts = []
    while len(text) > MAX_PART_CHARS:
        cut = text.rfind(" ", 0, MAX_PART_CHARS + 1)
        cut = cut if cut > 0 else MAX_PART_CHARS
        parts.append(text[:cut])
        text = text[cut:].lstrip()
    return [*parts, text]


def _fetch(video: str) -> tuple[str, bool, list[str]]:
    """Язык, автоматические ли субтитры, части текста."""
    try:
        with _Session() as session:
            available = YouTubeTranscriptApi(http_client=session).list(video)
            try:
                track = available.find_transcript(LANGUAGES)
            except refusals.NoTranscriptFound:
                track = next(iter(available), None)
                if track is None:
                    raise
            snippets = track.fetch()
    except requests.RequestException as exc:
        raise ToolError("YouTube не отвечает. Проверьте интернет и повторите позже.") from exc
    except Exception as exc:  # кроме своих отказов библиотека падает и на неожиданном ответе YouTube
        for kind, message in REFUSALS:
            if isinstance(exc, kind):
                raise ToolError(message) from exc
        log.warning("Субтитры не получены: %s", type(exc).__name__)
        raise ToolError("Не удалось получить субтитры: YouTube отказал или ответил непонятно.") from exc
    text = " ".join(" ".join(s.text for s in snippets).split())
    if not text:
        raise ToolError(NO_SUBTITLES)
    return track.language_code, track.is_generated, _split(text)


def _transcript(video: str) -> tuple[str, bool, list[str]]:
    with _lock:
        saved = _cache.get(video)
    if saved and saved[0] > time.monotonic():
        return saved[1:]
    result = _fetch(video)
    with _lock:
        _cache.pop(video, None)
        _cache[video] = (time.monotonic() + CACHE_SECONDS, *result)
        while len(_cache) > CACHE_SIZE:
            del _cache[next(iter(_cache))]
    return result


def youtube_transcript(url: str, part: int = 1) -> dict[str, Any]:
    language, generated, parts = _transcript(video_id(url))
    part = int(part)
    if not 1 <= part <= len(parts):
        raise ToolError(f"Такой части нет: всего частей {len(parts)}.")
    return {"url": url, "language": language, "auto_generated": generated, "part": part, "parts": len(parts),
            "text": parts[part - 1]}
