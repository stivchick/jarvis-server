"""Поиск, чтение и отправка файлов. Только внутри folders из config.json и среди файлов, лежащих прямо на рабочем
столе (без вложенных папок: их содержимое — по folders)."""

import difflib
import os
import re
import secrets
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from assistant.config import PROJECT_DIR
from assistant.errors import ToolError
from assistant.tools import guard

TEXT_TYPES = {".txt", ".md", ".csv", ".log", ".pdf", ".docx"}
# Читаются как текст: ещё таблицы, презентации, данные и исходный код. Только чтение, ничего не запускается.
READ_TYPES = TEXT_TYPES | {".xlsx", ".pptx", ".json", ".xml", ".yaml", ".yml", ".ini", ".html", ".htm", ".css",
                           ".py", ".js", ".ts", ".java", ".kt", ".cs", ".cpp", ".c", ".h", ".go", ".rs", ".sql", ".tex",
                           ".srt"}
SEND_TYPES = TEXT_TYPES | {".xlsx", ".pptx", ".jpg", ".jpeg", ".png", ".mp3", ".mp4", ".zip"}
# Передача на свой телефон: любой обычный файл как есть (без скрытых и секретных), содержимое не разбирается.
ANY_TYPE = None
DEFAULT_SEND_BYTES = 1024 * 1024 * 1024
KINDS = {  # для поиска «PDF», «презентацию», «фото» и значков в списках
    "pdf": {".pdf"}, "document": {".doc", ".docx", ".odt", ".rtf", ".txt", ".md"},
    "table": {".xls", ".xlsx", ".ods", ".csv"}, "presentation": {".ppt", ".pptx", ".odp"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".heif", ".tif", ".tiff"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".3gp"}, "audio": {".mp3", ".wav", ".flac", ".ogg", ".m4a",
                                                                         ".aac", ".opus"},
    "archive": {".zip", ".7z", ".rar", ".tar", ".gz", ".bz2", ".xz"},
}
# Открываются программой по умолчанию. Ничего исполняемого и никаких документов с макросами.
OPEN_TYPES = SEND_TYPES | {".rtf", ".odt", ".ods", ".odp", ".epub", ".fb2", ".djvu", ".gif", ".webp", ".bmp", ".wav",
                           ".flac", ".ogg", ".m4a", ".mkv", ".avi", ".mov", ".webm", ".7z", ".rar"}
SECRET_WORDS = ("password", "passwd", "парол", "secret", "token", "id_rsa", "wallet", "config.json", "credential",
                "mcp.json")
# Ключи и хранилища паролей по типу файла: не видны, не читаются и не передаются, как и SECRET_WORDS.
SECRET_TYPES = (".pem", ".key", ".pfx", ".p12", ".ppk", ".kdbx", ".kdb", ".keystore", ".jks", ".gpg", ".pgp", ".asc",
                ".ovpn", ".env", ".netrc", ".npmrc", ".pypirc")
SKIPPED_DIRS = ("appdata", "node_modules")
HIDDEN_OR_SYSTEM = 0x2 | 0x4  # атрибуты Windows «скрытый» и «системный»
MAX_READ_CHARS = 15000
MAX_READ_BYTES = 10 * 1024 * 1024
MAX_SEND_BYTES = DEFAULT_SEND_BYTES  # предел передачи; сервер берёт его из TRANSFER_MAX_MB
MAX_TEXT_MEMBER = 20 * 1024 * 1024  # XML внутри xlsx/pptx: больше не распаковывается
MAX_PDF_PAGES = 30
MAX_FOUND = 20
SEARCH_SECONDS = 8
LINK_SECONDS = 600


class Downloads:
    """Одноразовые ссылки на подтверждённые к отправке файлы."""

    def __init__(self) -> None:
        self._links: dict[str, tuple[float, Path]] = {}
        self._transfers: dict[str, int] = {}  # ссылка -> запись истории передач

    def add(self, file: Path, transfer: int = 0) -> str:
        now = time.time()
        for token, (expires, _) in list(self._links.items()):
            if expires <= now:
                self._links.pop(token, None)
                self._transfers.pop(token, None)
        token = secrets.token_urlsafe(24)
        self._links[token] = (now + LINK_SECONDS, file)
        if transfer:
            self._transfers[token] = transfer
        return token

    def transfer_of(self, token: str) -> int:
        return self._transfers.get(token, 0)

    def active(self, token: str) -> bool:
        link = self._links.get(token)
        return link is not None and link[0] > time.time()

    def take(self, token: str) -> Path | None:
        expires, file = self._links.pop(token, (0.0, None))
        self._transfers.pop(token, None)
        return file if file and expires > time.time() and file.is_file() else None

    def clear(self) -> None:
        self._links.clear()
        self._transfers.clear()

    def __len__(self) -> int:
        return len(self._links)


DESKTOP_WORDS = ("desktop", "рабочий стол", "рабочем столе", "рабочий_стол")


class Folders:
    """Папки пользователя из config.json и рабочий стол. Вне их ассистент с файлами не работает.

    desktop — настоящий рабочий стол (win32.desktop_folder): открыты только файлы и папки, лежащие прямо на нём.
    Внутрь вложенных папок рабочего стола — только если они сами (или их родитель) есть в folders."""

    def __init__(self, roots: list[Path], desktop: Path | None = None) -> None:
        self.roots = roots
        self.desktop = desktop

    def on_desktop(self, place: Path) -> bool:
        return self.desktop is not None and place.parent == self.desktop and place != self.desktop

    def absolute(self, path: str) -> str:
        """Имя без папки ищется в папках пользователя, новое попадёт в первую. Проверок здесь нет: их делает locate."""
        raw = os.path.expanduser(str(path).strip().strip('"'))
        if not raw:
            raise ToolError("Не указан путь.")
        if not self.roots and self.desktop is None:
            raise ToolError("В config.json не указаны папки (folders).")
        if os.path.splitdrive(raw)[0] or raw.startswith(("\\", "/")):
            return raw
        # «Рабочий стол/Отчёт.pdf», «Desktop/Отчёт.pdf»: модель не знает, куда Windows перенесла рабочий стол.
        head, _, rest = raw.replace("/", os.sep).partition(os.sep)
        if self.desktop is not None and head.strip().casefold() in DESKTOP_WORDS:
            return str(self.desktop / rest) if rest else str(self.desktop)
        places = [os.path.join(root, raw) for root in self.roots]
        if self.desktop is not None:
            places.append(str(self.desktop / raw))
        return next((place for place in places if os.path.lexists(place)), places[0])

    def locate(self, path: str) -> tuple[Path, Path]:
        """Настоящий путь и разрешённая папка, в которой он лежит."""
        raw = os.path.expanduser(str(path))
        # Сначала проверка по тексту пути: обращение к \\\\сервер\\папка уже само выходит в сеть.
        lexical = Path(os.path.normpath(raw))
        if raw.replace("/", "\\").startswith("\\\\") or not lexical.is_absolute():
            raise ToolError("Файл вне разрешённых папок.")
        if not any(lexical.is_relative_to(r) for r in self.roots):
            return self._on_desktop(lexical)
        file = lexical.resolve()  # раскрывает ссылки
        root = next((r for r in self.roots if file.is_relative_to(r)), None)
        if root is None or file.is_relative_to(PROJECT_DIR):
            raise ToolError("Файл вне разрешённых папок.")
        # И написанный путь, и настоящий: ссылка с обычным именем не откроет закрытую папку, и наоборот.
        check_parts(next(r for r in self.roots if lexical.is_relative_to(r)), lexical)
        check_parts(root, file)
        return file, root

    def _on_desktop(self, lexical: Path) -> tuple[Path, Path]:
        """Прямо на рабочем столе: и написанный путь, и настоящий (ссылка не уведёт ни вглубь, ни наружу)."""
        if self.desktop is None or not self.on_desktop(lexical):
            raise ToolError("Файл вне разрешённых папок.")
        file = lexical.resolve()
        if not self.on_desktop(file) or file.is_relative_to(PROJECT_DIR):
            raise ToolError("Файл вне разрешённых папок.")
        check_parts(self.desktop, lexical)
        check_parts(self.desktop, file)
        return file, self.desktop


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
    lower = name.lower()
    if any(word in lower for word in SECRET_WORDS) or lower.endswith(SECRET_TYPES):
        raise ToolError("Файл похож на секретный, доступ закрыт.")


def decode(raw: bytes) -> tuple[str, str]:
    """Текст и кодировка: UTF-8 или привычная для русской Windows cp1251."""
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="replace"), "cp1251"


def _xml_text(archive: zipfile.ZipFile, name: str) -> list[str]:
    """Текстовые узлы одного XML внутри xlsx/pptx; огромные части не распаковываются."""
    if archive.getinfo(name).file_size > MAX_TEXT_MEMBER:
        return []
    root = ElementTree.fromstring(archive.read(name))
    return [node.text for node in root.iter() if node.tag.rsplit("}", 1)[-1] in ("t", "v") and node.text]


def _office_text(file: Path) -> str:
    """Текст таблицы или презентации без сторонних библиотек: только строки и значения, без формул и макросов."""
    with zipfile.ZipFile(file) as archive:
        names = archive.namelist()
        if file.suffix.lower() == ".pptx":
            slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                            key=lambda n: int(re.sub(r"\D", "", n.rsplit("/", 1)[-1]) or 0))
            return "\n".join(f"Слайд {number}: " + " ".join(_xml_text(archive, name))
                             for number, name in enumerate(slides, 1))
        shared = _xml_text(archive, "xl/sharedStrings.xml") if "xl/sharedStrings.xml" in names else []
        sheets = sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        lines = []
        for number, name in enumerate(sheets, 1):
            if archive.getinfo(name).file_size > MAX_TEXT_MEMBER:
                continue
            root = ElementTree.fromstring(archive.read(name))
            for row in (r for r in root.iter() if r.tag.endswith("}row")):
                cells = []
                for cell in (c for c in row if c.tag.endswith("}c")):
                    value = next((v.text for v in cell if v.tag.endswith("}v") and v.text), None)
                    inline = [t.text for t in cell.iter() if t.tag.endswith("}t") and t.text]
                    if cell.get("t") == "s" and value is not None and value.isdigit() and int(value) < len(shared):
                        cells.append(shared[int(value)])
                    elif inline:
                        cells.append("".join(inline))
                    elif value is not None:
                        cells.append(value)
                if cells:
                    lines.append(f"[{number}] " + " | ".join(cells))
        return "\n".join(lines)


def _extract_text(file: Path) -> str:
    suffix = file.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(file).pages[:MAX_PDF_PAGES])
    if suffix == ".docx":
        from docx import Document

        return "\n".join(p.text for p in Document(str(file)).paragraphs)
    if suffix in (".xlsx", ".pptx"):
        return _office_text(file)
    return decode(file.read_bytes())[0]


def kind_of(name: str) -> str:
    """Вид файла для значка и поиска: pdf, document, table, presentation, image, video, audio, archive, other."""
    suffix = Path(name).suffix.lower()
    return next((kind for kind, types in KINDS.items() if suffix in types), "other")


def _plain(text: str) -> str:
    return text.casefold().replace("ё", "е")


def _matches(words: list[str], name: str) -> int:
    """Насколько имя подходит: 3 — точно, 2 — все слова, 1 — приблизительно (опечатка, другое окончание), 0 — нет."""
    plain = _plain(name)
    if not words:
        return 2
    if " ".join(words) in (plain, _plain(Path(name).stem)):
        return 3
    if all(word in plain for word in words):
        return 2
    tokens = [t for t in re.split(r"[\W_]+", plain) if t]
    for word in words:
        if word in plain or len(word) >= 5 and word[:-2] in plain:
            continue
        if not difflib.get_close_matches(word, tokens, n=1, cutoff=0.75):
            return 0
    return 1


def size_text(size: int) -> str:
    """«2,4 МБ» — для ответов и уведомлений."""
    for unit, scale in (("ГБ", 1 << 30), ("МБ", 1 << 20), ("КБ", 1 << 10)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}".replace(".", ",").replace(",0 ", " ")
    return f"{size} Б"


class FileTools:
    """on_sent получает файл, отправленный пользователю: так он попадает во вкладку «Файлы». transfers — история
    передач (storage/transfers.py): ссылка на телефон заводит запись «ПК → телефон»."""

    def __init__(self, folders: Folders, downloads: Downloads,
                 on_sent: Callable[[Path], None] = lambda file: None, transfers: Any = None,
                 max_send: int | None = None) -> None:
        self._folders = folders
        self._downloads = downloads
        self._on_sent = on_sent
        self._transfers = transfers
        self._max_send = max_send

    @property
    def folders(self) -> Folders:
        return self._folders

    @property
    def desktop(self) -> Path | None:
        return self._folders.desktop

    @property
    def max_send(self) -> int:
        return self._max_send if self._max_send is not None else MAX_SEND_BYTES

    def sendable(self, file: Path, size: int) -> bool:
        """Можно ли получить на телефон: любой обычный файл в пределах лимита передачи, кроме команд и сценариев."""
        return size <= self.max_send and file.suffix.lower() not in guard.SCRIPT_TYPES

    def safe_file(self, path: str, types: set[str] | None) -> Path:
        """Возвращает путь, только если файл лежит в разрешённой папке и не похож на секрет. types=ANY_TYPE — любой
        обычный файл (передача как есть). «Рабочий стол/имя» и имя без папки ищутся как в Folders.absolute."""
        file, _ = self._folders.locate(self._folders.absolute(path))
        check_secret(file.name)
        suffix = file.suffix.lower()
        allowed = suffix not in guard.SCRIPT_TYPES if types is None else suffix in types
        if not allowed or not file.is_file():
            raise ToolError("Файл не найден или такой тип не разрешён.")
        return file

    def find_files(self, query: str = "", kind: str = "", days: int = 0, place: str = "") -> list[dict[str, Any]]:
        """Поиск по имени (точно, частично, с опечаткой), виду (pdf, image…), давности (days) и месту (desktop —
        только рабочий стол). Без слов — последние изменённые. Сначала лучшие совпадения, потом свежие."""
        found = self.find(query, kind=kind, days=days, desktop_only=place == "desktop")
        return [{"path": str(f["path"]), "name": f["name"], "size": size_text(f["size"]),
                 "modified": time.strftime("%d.%m.%Y %H:%M", time.localtime(f["modified"])),
                 **({"on_desktop": True} if f["desktop"] else {})} for f in found]

    def desktop_files(self, kind: str = "", sort: str = "date") -> dict[str, Any]:
        """Что лежит прямо на рабочем столе: файлы и папки (папки без содержимого)."""
        if self._folders.desktop is None:
            raise ToolError("Рабочий стол не найден.")
        entries = self.desktop_entries()
        if kind:
            entries = [e for e in entries if not e["folder"] and kind_of(e["name"]) == kind]
        key = {"name": lambda e: _plain(e["name"]), "size": lambda e: -e["size"],
               "type": lambda e: (kind_of(e["name"]), _plain(e["name"]))}.get(sort, lambda e: -e["modified"])
        entries.sort(key=key)
        files = [e for e in entries if not e["folder"]]
        return {"files": [{"name": e["name"], "path": str(self._folders.desktop / e["name"]),
                           "size": size_text(e["size"]), "kind": kind_of(e["name"]),
                           "modified": time.strftime("%d.%m.%Y %H:%M", time.localtime(e["modified"]))}
                          for e in files[:MAX_FOUND * 2]],
                "folders": [e["name"] for e in entries if e["folder"]][:MAX_FOUND], "total_files": len(files)}

    def desktop_entries(self) -> list[dict[str, Any]]:
        """Открытые записи рабочего стола: имя, папка ли, размер, время. Скрытое, системное и секретное не видно."""
        desktop = self._folders.desktop
        found = []
        if desktop is None:
            return found
        try:
            items = list(os.scandir(desktop))
        except OSError:
            return found
        for item in items:
            try:
                place, _ = self._folders.locate(str(desktop / item.name))
                check_secret(place.name)
                info = place.stat()
            except (ToolError, OSError, ValueError):
                continue
            folder = place.is_dir()
            if not folder and not place.is_file():
                continue
            found.append({"name": item.name, "folder": folder, "size": 0 if folder else info.st_size,
                          "modified": info.st_mtime})
        return found

    def find(self, query: str, kind: str = "", days: int = 0, desktop_only: bool = False,
             limit: int = MAX_FOUND) -> list[dict[str, Any]]:
        words = _plain(query).split()
        types = KINDS.get(kind)
        since = time.time() - days * 86400 if days and days > 0 else 0
        scored: list[tuple[int, float, Path, int, bool]] = []
        deadline = time.monotonic() + SEARCH_SECONDS

        def consider(place: Path, name: str, on_desktop: bool) -> None:
            if types is not None and Path(name).suffix.lower() not in types:
                return
            score = _matches(words, name)
            if not score:
                return
            try:
                file = self.safe_file(str(place), ANY_TYPE)
                info = file.stat()
            except (ToolError, OSError):
                return
            if info.st_mtime < since:
                return
            scored.append((score, info.st_mtime, file, info.st_size, on_desktop))

        for entry in self.desktop_entries():
            if not entry["folder"]:
                consider(self._folders.desktop / entry["name"], entry["name"], True)
        if not desktop_only:
            for root in self._folders.roots:
                for folder, dirs, files in os.walk(root):
                    dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in SKIPPED_DIRS]
                    for name in files:
                        consider(Path(folder) / name, name, False)
                    if time.monotonic() > deadline or len(scored) > limit * 20:
                        break
        best = max((item[0] for item in scored), default=0)
        if best >= 2:  # точные совпадения есть — приблизительные не мешают
            scored = [item for item in scored if item[0] >= 2]
        scored.sort(key=lambda item: (-item[0], -item[1]))
        unique: dict[Path, dict[str, Any]] = {}
        for score, modified, file, size, on_desktop in scored:
            unique.setdefault(file, {"path": file, "name": file.name, "size": size, "modified": modified,
                                     "desktop": on_desktop, "exact": score >= 2})
        return list(unique.values())[:limit]

    def search(self, query: str, types: set[str] | None) -> list[str]:
        """Файлы этих типов, в имени которых есть все слова запроса."""
        words = query.lower().split()
        found: list[str] = []
        deadline = time.monotonic() + SEARCH_SECONDS
        places = [(Path(e["name"]), self._folders.desktop) for e in self.desktop_entries() if not e["folder"]]
        for name, desktop in places:
            if all(w in name.name.lower() for w in words):
                try:
                    found.append(str(self.safe_file(str(desktop / name), types)))
                except (ToolError, OSError):
                    continue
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
        return found[:MAX_FOUND]

    def read_file(self, path: str) -> str:
        file = self.safe_file(path, READ_TYPES)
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
        """Оригинал файла на телефон пользователя: карточка со ссылкой, ничего не конвертируется."""
        file = self.safe_file(path, ANY_TYPE)
        link = self.link(file)
        self._on_sent(file)
        return link

    def link(self, file: Path) -> dict[str, Any]:
        """Одноразовая ссылка на файл, уже прошедший safe_file."""
        size = file.stat().st_size
        if size > self.max_send:
            raise ToolError(f"Файл больше предела передачи ({size_text(self.max_send)}).")
        transfer = 0
        if self._transfers is not None:
            transfer = self._transfers.outgoing(file.name, size, str(file))
        return {"id": self._downloads.add(file, transfer), "name": file.name, "size": size, "kind": kind_of(file.name),
                "source": "pc", **({"transfer": transfer} if transfer else {})}
