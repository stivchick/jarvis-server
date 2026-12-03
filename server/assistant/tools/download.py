"""Скачивание файлов только из белого списка (downloads.allow в config.json).

До загрузки проверяются источник, https, статус, тип, расширение и размер. При загрузке всё это ещё раз,
плюс первые байты и фактический размер. Каждое перенаправление сверяется с белым списком заново.
Файл появляется в папке только целиком; всё недокачанное удаляется."""

import contextvars
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as NotReady
from contextlib import contextmanager
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx2

from assistant.config import DownloadConfig
from assistant.core.tool import current_chat
from assistant.errors import ToolError
from assistant.tools import guard, web
from assistant.tools.files import OPEN_TYPES, Folders

log = logging.getLogger(__name__)

TIMEOUT = 15
MAX_REDIRECTS = 5
START_BYTES = 1024        # столько первых байт нужно, чтобы узнать содержимое
MAX_SECONDS = 60 * 60
WAIT_SECONDS = 40         # дольше чат не ждёт: файл докачается, результат придёт отдельным сообщением
MAX_AT_ONCE = 2
FREE_SPACE_MARGIN = 200 * 1024 * 1024
MB = 1024 * 1024

DEFAULT_TYPES = frozenset(OPEN_TYPES) | {".gz", ".xz", ".tar", ".json", ".xml", ".srt"}
PAGES = {"text/html", "application/xhtml+xml"}
UNKNOWN = {"", "application/octet-stream", "binary/octet-stream", "application/x-download", "application/download",
           "application/force-download", "application/x-msdownload", "application/x-msdos-program"}
NOT_FILES = ("application/json", "application/problem+json", "application/xml", "application/javascript")
KINDS = {  # расширение -> допустимые начала Content-Type; остальные файлы должны быть application/*
    **dict.fromkeys((".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"), ("image/",)),
    **dict.fromkeys((".mp3", ".wav", ".flac", ".ogg", ".m4a", ".mp4", ".mkv", ".avi", ".mov", ".webm"),
                    ("audio/", "video/", "application/ogg", "application/mp4", "application/x-matroska")),
    **dict.fromkeys((".txt", ".md", ".csv", ".log", ".json", ".xml", ".srt"), ("text/", "application/")),
    ".djvu": ("image/", "application/"), ".rtf": ("text/rtf", "application/"), ".fb2": ("text/", "application/"),
    ".zip": ("application/", "multipart/x-zip"),
}
MAGIC = {  # с чего обязан начинаться файл
    ".pdf": (b"%PDF",), ".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF8",), ".webp": (b"RIFF",), ".wav": (b"RIFF",), ".bmp": (b"BM",), ".flac": (b"fLaC", b"ID3"),
    ".7z": (b"7z\xbc\xaf",), ".rar": (b"Rar!",), ".gz": (b"\x1f\x8b",), ".xz": (b"\xfd7zXZ",), ".rtf": (b"{\\rtf",),
    ".exe": (b"MZ",), ".msi": (b"\xd0\xcf\x11\xe0",),
    **dict.fromkeys((".zip", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub"), (b"PK",)),
}
PAGE_START = re.compile(rb"^(\xef\xbb\xbf)?\s*(<!doctype\s+html|<html|<head|<body|<script)", re.I)


def human(size: int | None) -> str:
    if size is None:
        return "размер неизвестен"
    return f"{size / MB:.1f} МБ" if size >= MB else f"{max(size / 1024, 0.1):.1f} КБ"


# ---------- белый список ----------

def _host(value: str) -> str:
    """Имя сайта в одном виде: без регистра, точки в конце и с punycode вместо национальных букв."""
    return value.rstrip(".").encode("idna").decode("ascii").lower()


def _plain_path(path: str) -> str:
    """Путь без процентного кодирования. Обход папок через .. отклоняется в любом виде."""
    for _ in range(5):
        decoded = unquote(path)
        if decoded == path:
            if "\\" in path or ".." in path.split("/") or any(ord(c) < 32 for c in path):
                break
            return path or "/"
        path = decoded
    raise ToolError("Адрес выглядит подозрительно: скачивание заблокировано.")


@dataclass(frozen=True)
class Source:
    """Запись белого списка: example.com, *.example.com (только поддомены) или example.com/папка/."""

    host: str
    subdomains: bool = False
    prefix: str = "/"

    @classmethod
    def parse(cls, text: str) -> "Source":
        value = text.strip().removeprefix("https://")
        host, _, path = value.removesuffix("*").partition("/")
        subdomains = host.startswith("*.")
        host = _host(host[2:] if subdomains else host)
        if not re.fullmatch(r"[a-z0-9_-]+(\.[a-z0-9_-]+)+", host):  # нужна точка: «*.com» и «localhost» не подходят
            raise ValueError("нужно имя сайта, например example.com или *.example.com")
        return cls(host, subdomains, _plain_path("/" + path))

    def covers(self, host: str, path: str) -> bool:
        same = host.endswith("." + self.host) if self.subdomains else host == self.host
        inside = path == self.prefix or path.startswith(self.prefix if self.prefix.endswith("/") else self.prefix + "/")
        return same and inside

    def __str__(self) -> str:
        return ("*." if self.subdomains else "") + self.host + (self.prefix if self.prefix != "/" else "")


# ---------- что предлагает сервер ----------

@dataclass(frozen=True)
class Remote:
    url: str
    name: str
    size: int | None
    kind: str


def _clean_name(name: str) -> str:
    """Имя от сервера без папок, служебных знаков и невидимых символов, меняющих порядок букв."""
    name = re.split(r"[\\/]", name)[-1]
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C" and c not in '<>:"|?*')
    stem, suffix = os.path.splitext(" ".join(name.split()).strip(". "))
    return stem[:100].strip(". ") + suffix[:12]


def _names(disposition: str, *urls: str) -> list[str]:
    """Возможные имена файла по убыванию надёжности."""
    header = Message()
    header["Content-Disposition"] = disposition or "attachment"
    found = [header.get_filename() or ""]
    found += [unquote(urlsplit(url).path.rsplit("/", 1)[-1]) for url in urls]
    return [clean for clean in map(_clean_name, found) if clean]


def _size(response: httpx2.Response) -> int | None:
    total = response.headers.get("content-range", "").rpartition("/")[2] if response.status_code == 206 else \
        response.headers.get("content-length", "")
    return int(total) if total.isascii() and total.isdigit() else None


def _kind(response: httpx2.Response) -> str:
    return response.headers.get("content-type", "").partition(";")[0].strip().lower()


def _fits(suffix: str, kind: str) -> bool:
    if kind in UNKNOWN:
        return True
    allowed = KINDS.get(suffix, ("application/",))
    return kind.startswith(allowed) and (suffix in (".json", ".xml", ".fb2") or kind not in NOT_FILES)


def _check_start(suffix: str, start: bytes) -> None:
    if PAGE_START.search(start[:1024]):
        raise ToolError("Сервер прислал веб-страницу вместо файла. Файл не сохранён.")
    magic = MAGIC.get(suffix)
    if (magic and not start.startswith(magic)) or (suffix != ".exe" and start.startswith(b"MZ")):
        raise ToolError(f"Содержимое не похоже на {suffix}. Файл не сохранён.")


class DownloadTool:
    """notify(чат, текст) сообщает о загрузке, которая закончилась уже после ответа.
    saved(файл) вызывается после каждой удачной загрузки."""

    def __init__(self, config: DownloadConfig, folders: Folders, allowed: Callable[[], bool],
                 notify: Callable[[str, str], None], saved: Callable[[Path], None] = lambda file: None) -> None:
        self._folders = folders
        self._default_folder = config.folder
        self._max_bytes = int(config.max_mb * MB)
        self._types = (DEFAULT_TYPES | config.extra_types) - guard.SCRIPT_TYPES
        self._allowed = allowed
        self._notify = notify
        self._saved = saved
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._pool: ThreadPoolExecutor | None = None
        self._active = 0
        self.sources = self._parse(config.allow)

    @staticmethod
    def _parse(entries: tuple[str, ...]) -> list[Source]:
        sources = []
        for entry in entries:
            try:
                sources.append(Source.parse(entry))
            except (ValueError, ToolError) as exc:  # непонятная запись не разрешает ничего
                log.warning("config.json: источник «%s» пропущен: %s", entry, exc)
        return sources

    # ---------- запуск и остановка ----------

    def start(self) -> None:
        self._stop.clear()

    def stop(self) -> None:
        """Прерывает загрузки; недокачанное удаляется. Блокирует до их завершения."""
        self._stop.set()
        with self._lock:
            pool, self._pool = self._pool, None
        if pool:
            pool.shutdown(wait=True, cancel_futures=True)

    def _submit(self, *args: Any) -> Future:
        with self._lock:
            if self._stop.is_set():
                raise ToolError("Ассистент закрывается, загрузка не начата.")
            if self._active >= MAX_AT_ONCE:
                raise ToolError("Уже идут 2 загрузки. Дождитесь их окончания.")
            if self._pool is None:
                self._pool = ThreadPoolExecutor(MAX_AT_ONCE, thread_name_prefix="download")
            self._active += 1
            # С контекстом: saved() знает чат загрузки (загрузка автоматизации не запускает автоматизации).
            future = self._pool.submit(contextvars.copy_context().run, self._fetch, *args)
        future.add_done_callback(self._finished)
        return future

    def _finished(self, _: Future) -> None:
        with self._lock:
            self._active -= 1

    # ---------- инструмент ----------

    def download_file(self, url: str, folder: str = "") -> dict[str, Any]:
        url, chat = url.strip(), current_chat.get()
        self.check_source(url)  # до любых других действий: чужой адрес не создаст даже папку
        place = self._place(folder)
        with self._client() as client, self._readable():
            remote = self._probe(client, url)
        self._check_space(place, remote.size)
        future = self._submit(remote, place)
        try:
            # Без чата сообщить позже некуда: ждём до конца.
            return self._done(*future.result(WAIT_SECONDS if chat else MAX_SECONDS), remote.kind)
        except NotReady:
            future.add_done_callback(lambda f: self._report(chat, remote, f))
            return {"message": f"Проверка пройдена: {remote.name}, {human(remote.size)}. Файл скачивается, "
                               "о результате сообщу отдельно в этом чате."}

    def save_bytes(self, name: str, data: bytes, kind: str, folder: str = "") -> dict[str, Any]:
        """Файл из подключённого сервиса (Google Диск, вложение письма): те же папка, типы, размер, проверка начала
        файла, имя без затирания и метка «из интернета», что и у скачивания по ссылке. Белый список адресов не нужен:
        источник — сервис, который пользователь подключил сам."""
        if not self._allowed():
            raise ToolError("Сохранение файлов выключено (разрешения «Файлы» и «Браузер»).")
        name = _clean_name(name)
        self._check_type(name, kind)
        self._check_size(len(data))
        _check_start(Path(name).suffix.lower(), data[:START_BYTES])
        place = self._place(folder)
        self._check_space(place, len(data))
        handle, part = tempfile.mkstemp(dir=place, prefix="~jarvis-", suffix=".part")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(data)
            file = self._publish(part, place, name)
        except OSError as exc:
            raise ToolError(f"Не удалось сохранить файл: {exc.strerror or exc}") from exc
        finally:
            if os.path.exists(part):
                os.unlink(part)
        self._saved(file)
        return self._done(file, len(data), kind)

    @staticmethod
    def _done(file: Path, size: int, kind: str) -> dict[str, Any]:
        return {"message": f"Скачано: {file} ({human(size)})", "path": str(file), "type": kind}

    def _report(self, chat: str, remote: Remote, future: Future) -> None:
        try:
            text = self._done(*future.result(), remote.kind)["message"]
        except ToolError as exc:
            text = f"Не удалось скачать {remote.name}: {exc}"
        except BaseException as exc:  # отмена при остановке и всё неожиданное: пользователь должен узнать
            log.warning("Загрузка %s: %r", remote.name, exc)
            text = f"Не удалось скачать {remote.name}: загрузка прервана."
        self._notify(chat, text)

    def _place(self, folder: str) -> Path:
        chosen = folder.strip() or self._default_folder or str(self._folders.roots[0] if self._folders.roots else "")
        if not chosen:
            raise ToolError("В config.json не указаны папки (folders).")
        try:
            wanted = self._folders.absolute(chosen)
            guard.check(wanted)  # первым: про системную папку человек должен узнать прямо
            place, _ = self._folders.locate(wanted)
            guard.check_change(place / "файл")
        except ToolError as exc:
            hint = "" if folder.strip() else " Папка downloads.folder в config.json должна лежать внутри folders."
            raise ToolError(f"{exc}{hint}") from exc
        if not place.is_dir():
            if folder.strip():
                raise ToolError(f"Папки нет: {place}")
            place.mkdir(parents=True, exist_ok=True)  # папку загрузок из config.json создаём сами
        return place

    @staticmethod
    def _check_space(place: Path, size: int | None) -> None:
        if shutil.disk_usage(place).free < (size or 0) + FREE_SPACE_MARGIN:
            raise ToolError("На диске не хватит места для этого файла.")

    # ---------- сеть ----------

    @staticmethod
    def _client() -> httpx2.Client:
        # identity: иначе Content-Length относился бы к сжатому телу и размер не проверить.
        return httpx2.Client(timeout=TIMEOUT, follow_redirects=False, trust_env=False,
                             headers={"User-Agent": web.USER_AGENT, "Accept-Encoding": "identity"})

    @staticmethod
    @contextmanager
    def _readable() -> Iterator[None]:
        try:
            yield
        except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
            raise ToolError(f"Сайт не отвечает: {exc}") from exc

    def check_source(self, url: str, redirected: bool = False) -> None:
        """Адрес https из белого списка или отказ. К сети не обращается."""
        try:
            parts, real = urlsplit(url), httpx2.URL(url)
            host, port = _host(parts.hostname or ""), parts.port
            same = host == _host(real.host) and parts.scheme == real.scheme and real.port in (None, 443)
        except (ValueError, TypeError, httpx2.InvalidURL) as exc:  # сюда же относятся ошибки punycode
            raise ToolError("Неверный адрес файла.") from exc
        if parts.scheme != "https" or not host:
            raise ToolError("Скачивать можно только по адресам https://")
        # same: проверяющий и скачивающий код обязаны одинаково понимать, какой это сайт.
        if not same or "@" in parts.netloc or port not in (None, 443) \
                or any(c.isspace() or not c.isprintable() or c == "\\" for c in url):
            raise ToolError("Адрес выглядит подозрительно: скачивание заблокировано.")
        paths = (_plain_path(parts.path), _plain_path(real.path))
        if any(all(source.covers(host, path) for path in paths) for source in self.sources):
            return
        listed = ", ".join(map(str, self.sources)) or "пусто"
        what = f"Сайт перенаправляет на {host}, а этого адреса" if redirected else f"Адреса {host}"
        raise ToolError(f"Заблокировано: {what} нет в белом списке. Разрешены: {listed}. "
                        "Добавить источник может только пользователь: downloads.allow в config.json.")

    @contextmanager
    def _open(self, client: httpx2.Client, method: str, url: str,
              headers: dict[str, str] | None = None) -> Iterator[tuple[str, httpx2.Response]]:
        for hop in range(MAX_REDIRECTS + 1):
            self.check_source(url, redirected=hop > 0)
            web.check_public(url)
            with client.stream(method, url, headers=headers) as response:
                web.check_peer(response)
                if not response.is_redirect:
                    yield url, response
                    return
                url = urljoin(url, response.headers.get("location", ""))
        raise ToolError("Слишком много перенаправлений.")

    def _probe(self, client: httpx2.Client, url: str) -> Remote:
        """Лёгкий запрос до загрузки: тело файла не скачивается."""
        with self._open(client, "HEAD", url) as (final, response):
            if response.status_code == 200 and _size(response) != 0 and _kind(response) not in PAGES:
                return self._inspect(url, final, response)
        # На HEAD отвечают не все и не всегда правду: просим один первый байт.
        with self._open(client, "GET", url, {"Range": "bytes=0-0"}) as (final, response):
            if response.status_code not in (200, 206):
                raise ToolError(f"Файл недоступен: сервер ответил {response.status_code}.")
            return self._inspect(url, final, response)

    def _inspect(self, asked: str, final: str, response: httpx2.Response) -> Remote:
        names = _names(response.headers.get("content-disposition", ""), final, asked)
        name = next((n for n in names if Path(n).suffix.lower() in self._types), names[0] if names else "файл")
        remote = Remote(final, name, _size(response), _kind(response))
        self._check_type(remote.name, remote.kind)
        self._check_size(remote.size)
        return remote

    def _check_size(self, size: int | None) -> None:
        if size == 0:
            raise ToolError("Файл пустой.")
        if size is not None and size > self._max_bytes:
            raise ToolError(f"Файл слишком большой: {human(size)} при лимите {human(self._max_bytes)} "
                            "(downloads.max_mb в config.json).")

    def _check_type(self, name: str, kind: str) -> None:
        suffix = Path(name).suffix.lower()
        if kind in PAGES:
            raise ToolError("По ссылке веб-страница, а не файл.")
        if suffix in guard.SCRIPT_TYPES:
            raise ToolError(f"Запрещено: файлы {suffix} не скачиваются ни при каких настройках.")
        if suffix not in self._types:
            raise ToolError(f"Тип «{suffix or 'без расширения'}» не разрешён. Пользователь может добавить его в "
                            "downloads.extra_types в config.json.")
        if not _fits(suffix, kind):
            raise ToolError(f"По ссылке не {suffix}: сервер отдаёт {kind}. Похоже на страницу ошибки.")
        guard.check_name(name)

    def _fetch(self, remote: Remote, place: Path) -> tuple[Path, int]:
        with self._client() as client, self._readable(), self._open(client, "GET", remote.url) as (_, response):
            if response.status_code != 200:
                raise ToolError(f"Файл недоступен: сервер ответил {response.status_code}.")
            # На сам запрос сервер мог ответить иначе, чем на предварительный.
            self._check_type(remote.name, _kind(response))
            self._check_size(_size(response))
            try:
                file, size = self._store(response, place, remote.name)
                self._saved(file)
                return file, size
            except OSError as exc:
                raise ToolError(f"Не удалось сохранить файл: {exc.strerror or exc}") from exc
            except httpx2.TransportError as exc:
                raise ToolError("Соединение оборвалось, файл скачан не полностью. Повторите позже.") from exc

    def _store(self, response: httpx2.Response, place: Path, name: str) -> tuple[Path, int]:
        """Под настоящим именем файл появляется только целым; что бы ни случилось, недокачанное удаляется."""
        handle, part = tempfile.mkstemp(dir=place, prefix="~jarvis-", suffix=".part")
        try:
            with os.fdopen(handle, "wb") as out:
                size = self._save(response, Path(name).suffix.lower(), out)
            return self._publish(part, place, name), size
        finally:
            if os.path.exists(part):
                os.unlink(part)

    def _save(self, response: httpx2.Response, suffix: str, out) -> int:
        total, start, known = 0, b"", False
        began = checked = time.monotonic()
        for chunk in response.iter_bytes():  # порциями сети: остановка срабатывает сразу
            total += len(chunk)
            if total > self._max_bytes:
                raise ToolError(f"Файл оказался больше лимита {human(self._max_bytes)}. Загрузка прервана.")
            now = time.monotonic()
            if self._stop.is_set() or now - began > MAX_SECONDS:
                raise ToolError("Загрузка прервана.")
            if now - checked > 1:  # право могли выключить уже во время загрузки
                checked = now
                if not self._allowed():
                    raise ToolError("Загрузка прервана: разрешение выключено в настройках.")
            if not known:
                start += chunk
                if len(start) < START_BYTES:
                    continue
                _check_start(suffix, start)
                chunk, known = start, True
            out.write(chunk)
        if not total:
            raise ToolError("Файл пустой.")
        if not known:  # файл короче START_BYTES
            _check_start(suffix, start)
            out.write(start)
        # Размер в заголовке относится к телу в том виде, в каком оно шло по сети.
        packed = response.headers.get("content-encoding", "identity") != "identity"
        expected = _size(response)
        if expected is not None and expected != (response.num_bytes_downloaded if packed else total):
            raise ToolError("Файл скачан не полностью. Повторите позже.")
        return total

    @staticmethod
    def _publish(part: str, place: Path, name: str) -> Path:
        """Готовый файл под свободным именем: существующие не затираются."""
        stem, suffix = os.path.splitext(name)
        for number in range(1, 1000):
            file = place / (name if number == 1 else f"{stem} ({number}){suffix}")
            guard.check_change(file)
            try:
                os.rename(part, file)
            except FileExistsError:
                continue
            try:  # метка «из интернета»: Windows и Office открывают такой файл с осторожностью
                with open(f"{file}:Zone.Identifier", "w", encoding="ascii") as mark:
                    mark.write("[ZoneTransfer]\r\nZoneId=3\r\n")
            except OSError as exc:  # диск без NTFS
                log.debug("Метка происхождения не поставлена: %s", exc)
            return file
        raise ToolError("В папке слишком много файлов с таким именем.")
