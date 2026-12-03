"""Поиск, чтение и отправка файлов. Только внутри folders из config.json."""

import os
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from assistant.config import PROJECT_DIR
from assistant.errors import ToolError

TEXT_TYPES = {".txt", ".md", ".csv", ".log", ".pdf", ".docx"}
SEND_TYPES = TEXT_TYPES | {".xlsx", ".pptx", ".jpg", ".jpeg", ".png", ".mp3", ".mp4", ".zip"}
# Открываются программой по умолчанию. Ничего исполняемого и никаких документов с макросами.
OPEN_TYPES = SEND_TYPES | {".rtf", ".odt", ".ods", ".odp", ".epub", ".fb2", ".djvu", ".gif", ".webp", ".bmp", ".wav",
                           ".flac", ".ogg", ".m4a", ".mkv", ".avi", ".mov", ".webm", ".7z", ".rar"}
SECRET_WORDS = ("password", "passwd", "парол", "secret", "token", "id_rsa", "wallet", "config.json", "credential",
                "mcp.json")
SKIPPED_DIRS = ("appdata", "node_modules")
HIDDEN_OR_SYSTEM = 0x2 | 0x4  # атрибуты Windows «скрытый» и «системный»
MAX_READ_CHARS = 15000
MAX_READ_BYTES = 10 * 1024 * 1024
MAX_SEND_BYTES = 50 * 1024 * 1024
MAX_PDF_PAGES = 30
MAX_FOUND = 20
SEARCH_SECONDS = 8
LINK_SECONDS = 600


class Downloads:
    """Одноразовые ссылки на подтверждённые к отправке файлы."""

    def __init__(self) -> None:
        self._links: dict[str, tuple[float, Path]] = {}

    def add(self, file: Path) -> str:
        now = time.time()
        for token, (expires, _) in list(self._links.items()):
            if expires <= now:
                self._links.pop(token, None)
        token = secrets.token_urlsafe(24)
        self._links[token] = (now + LINK_SECONDS, file)
        return token

    def active(self, token: str) -> bool:
        link = self._links.get(token)
        return link is not None and link[0] > time.time()

    def take(self, token: str) -> Path | None:
        expires, file = self._links.pop(token, (0.0, None))
        return file if file and expires > time.time() and file.is_file() else None

    def clear(self) -> None:
        self._links.clear()

    def __len__(self) -> int:
        return len(self._links)


class Folders:
    """Папки пользователя из config.json. Вне их ассистент с файлами не работает."""

    def __init__(self, roots: list[Path]) -> None:
        self.roots = roots

    def absolute(self, path: str) -> str:
        """Имя без папки ищется в папках пользователя, новое попадёт в первую. Проверок здесь нет: их делает locate."""
        raw = os.path.expanduser(str(path).strip().strip('"'))
        if not raw:
            raise ToolError("Не указан путь.")
        if not self.roots:
            raise ToolError("В config.json не указаны папки (folders).")
        if os.path.splitdrive(raw)[0] or raw.startswith(("\\", "/")):
            return raw
        places = [os.path.join(root, raw) for root in self.roots]
        return next((place for place in places if os.path.lexists(place)), places[0])

    def locate(self, path: str) -> tuple[Path, Path]:
        """Настоящий путь и разрешённая папка, в которой он лежит."""
        raw = os.path.expanduser(str(path))
        # Сначала проверка по тексту пути: обращение к \\\\сервер\\папка уже само выходит в сеть.
        lexical = Path(os.path.normpath(raw))
        if raw.replace("/", "\\").startswith("\\\\") or not lexical.is_absolute() \
                or not any(lexical.is_relative_to(r) for r in self.roots):
            raise ToolError("Файл вне разрешённых папок.")
        file = lexical.resolve()  # раскрывает ссылки
        root = next((r for r in self.roots if file.is_relative_to(r)), None)
        if root is None or file.is_relative_to(PROJECT_DIR):
            raise ToolError("Файл вне разрешённых папок.")
        # И написанный путь, и настоящий: ссылка с обычным именем не откроет закрытую папку, и наоборот.
        check_parts(next(r for r in self.roots if lexical.is_relative_to(r)), lexical)
        check_parts(root, file)
        return file, root


def check_parts(root: Path, place: Path) -> None:
    """Каждая часть пути внутри папки пользователя открыта: не скрытая (точка или атрибут Windows), не системная,
    не секретная по названию, не AppData и не node_modules. Ещё не созданные части проверяются только по названию."""
    current = root
    for part in place.relative_to(root).parts:
        current = current / part
        if part.startswith(".") or part.casefold() in SKIPPED_DIRS:
            raise ToolError("Скрытые и системные папки закрыты.")
        check_secret(part)
        try:
            attributes = getattr(os.lstat(current), "st_file_attributes", 0)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ToolError("Скрытые и системные папки закрыты.") from exc
        if attributes & HIDDEN_OR_SYSTEM:
            raise ToolError("Скрытые и системные папки закрыты.")


def check_secret(name: str) -> None:
    if any(word in name.lower() for word in SECRET_WORDS):
        raise ToolError("Файл похож на секретный, доступ закрыт.")


def decode(raw: bytes) -> tuple[str, str]:
    """Текст и кодировка: UTF-8 или привычная для русской Windows cp1251."""
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="replace"), "cp1251"


def _extract_text(file: Path) -> str:
    suffix = file.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(file).pages[:MAX_PDF_PAGES])
    if suffix == ".docx":
        from docx import Document

        return "\n".join(p.text for p in Document(str(file)).paragraphs)
    return decode(file.read_bytes())[0]


class FileTools:
    """on_sent получает файл, отправленный пользователю: так он попадает во вкладку «Файлы»."""

    def __init__(self, folders: Folders, downloads: Downloads,
                 on_sent: Callable[[Path], None] = lambda file: None) -> None:
        self._folders = folders
        self._downloads = downloads
        self._on_sent = on_sent

    def safe_file(self, path: str, types: set[str]) -> Path:
        """Возвращает путь, только если файл лежит в разрешённой папке и не похож на секрет."""
        file, _ = self._folders.locate(path)
        check_secret(file.name)
        if file.suffix.lower() not in types or not file.is_file():
            raise ToolError("Файл не найден или такой тип не разрешён.")
        return file

    def find_files(self, query: str) -> list[str]:
        return self.search(query, OPEN_TYPES)

    def search(self, query: str, types: set[str]) -> list[str]:
        """Файлы этих типов, в имени которых есть все слова запроса."""
        words = query.lower().split()
        found: list[str] = []
        deadline = time.monotonic() + SEARCH_SECONDS
        for root in self._folders.roots:
            for folder, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in SKIPPED_DIRS]
                for name in files:
                    if all(w in name.lower() for w in words):
                        try:
                            found.append(str(self.safe_file(os.path.join(folder, name), types)))
                        except (ToolError, OSError):
                            continue
                    if len(found) >= MAX_FOUND:
                        return found
                if time.monotonic() > deadline:
                    return found
        return found

    def read_file(self, path: str) -> str:
        file = self.safe_file(path, TEXT_TYPES)
        if file.stat().st_size > MAX_READ_BYTES:
            raise ToolError("Файл слишком большой для чтения.")
        return self.text(file)[:MAX_READ_CHARS] or "(текста в файле нет)"

    @staticmethod
    def text(file: Path) -> str:
        """Весь текст файла, уже прошедшего safe_file."""
        try:
            return _extract_text(file)
        except Exception as exc:  # библиотеки форматов бросают разные типы
            raise ToolError(f"Не удалось прочитать файл: {exc}") from exc

    def send_file(self, path: str) -> dict[str, Any]:
        file = self.safe_file(path, SEND_TYPES)
        link = self.link(file)
        self._on_sent(file)
        return link

    def link(self, file: Path) -> dict[str, Any]:
        """Одноразовая ссылка на файл, уже прошедший safe_file."""
        size = file.stat().st_size
        if size > MAX_SEND_BYTES:
            raise ToolError("Файл больше 50 МБ.")
        return {"id": self._downloads.add(file), "name": file.name, "size": size}
