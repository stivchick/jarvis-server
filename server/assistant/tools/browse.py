"""Проводник вкладки «Файлы»: содержимое папок из folders и ссылка на выбранный файл.

Это не инструмент модели: сюда ведут только действия пользователя (api/browse.py). Наружу уходят названия и
свойства, а сам файл — лишь по ссылке на выбранный. Клиент не присылает полных путей: только номер папки из
folders и путь внутри неё (номер -1 — рабочий стол: только то, что лежит прямо на нём; вложенная папка открывается,
лишь если она есть в folders, иначе видна с отметкой locked). Видно всё, что можно получить на телефон: папки и
обычные файлы любых типов; открыть в окне на самом ПК (local) можно типы OPEN_TYPES. Скрытых
(точка или атрибут Windows), секретных, системных и ведущих за пределы folders не видно, и по пути в них не зайти."""

import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from assistant.config import PROJECT_DIR
from assistant.errors import ToolError
from assistant.tools import guard
from assistant.tools.fileops import FileOps
from assistant.tools.files import ANY_TYPE, OPEN_TYPES, SKIPPED_DIRS, Folders, FileTools, check_secret, kind_of

PAGE = 100
DESKTOP = -1  # номер «Рабочего стола» среди мест проводника
SORTS = ("name", "date", "size", "type")
MAX_PATH_CHARS = 1000
MAX_QUERY_CHARS = 200
HIDDEN = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2) | getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 0x4)
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
CLOSED = "Этой папки или файла нет, либо они закрыты."


def _visible(name: str, info: os.stat_result) -> bool:
    if name.startswith(".") or name.casefold() in SKIPPED_DIRS or getattr(info, "st_file_attributes", 0) & HIDDEN:
        return False
    try:
        check_secret(name)
    except ToolError:
        return False
    return True


def _split(path: str) -> list[str]:
    """Имена внутри папки. Ни выхода наверх, ни полного пути, ни потоков файла."""
    if len(path) > MAX_PATH_CHARS:
        raise ToolError(CLOSED)
    parts = path.replace("\\", "/").split("/") if path else []
    for part in parts:
        # Хвостовые точки и пробелы Windows отбрасывает: «.. » и «secret.» значили бы не то, что написано.
        if not part or part != part.rstrip(". ") or ":" in part or any(ord(c) < 32 for c in part):
            raise ToolError(CLOSED)
    return parts


class FolderBrowser:
    """short(папка) — как показать папку без имени пользователя Windows."""

    def __init__(self, folders: Folders, files: FileTools, ops: FileOps,
                 short: Callable[[Path], str]) -> None:
        self._folders = folders
        self._ops = ops
        self._files = files
        self._short = short

    def roots(self) -> list[dict[str, Any]]:
        found = []
        if self._folders.desktop is not None:
            found.append({"root": DESKTOP, "name": "Рабочий стол", "folder": "Рабочий стол", "desktop": True})
        for number, root in enumerate(self._folders.roots):
            try:
                if self._locate(number, []).is_dir():
                    found.append({"root": number, "name": root.name or str(root), "folder": self._short(root)})
            except (ToolError, OSError, ValueError):
                continue
        return found

    def address(self, file: Path) -> tuple[int, str] | None:
        """Где файл в проводнике: номер места и путь внутри — чтобы клиент мог скачать или открыть его."""
        for number, root in enumerate(self._folders.roots):
            if file.is_relative_to(root):
                return number, file.relative_to(root).as_posix()
        if self._folders.on_desktop(file):
            return DESKTOP, file.name
        return None

    def entries(self, number: int, path: str = "", query: str = "", offset: int = 0,
                local: bool = False, sort: str = "name") -> dict[str, Any]:
        """Сначала папки, потом файлы, по PAGE штук. query — часть названия в этой папке, без вложенных.
        sort: name, date (новые первыми), size (большие первыми), type."""
        parts = _split(path)
        if number == DESKTOP and parts:
            raise ToolError("Вложенные папки рабочего стола открываются, только если они добавлены в folders.")
        folder = self._locate(number, parts)
        if not folder.is_dir():
            raise ToolError(CLOSED)
        wanted = query.strip().casefold()[:MAX_QUERY_CHARS]
        found: list[dict[str, Any]] = []
        try:
            with os.scandir(folder) as items:
                for item in items:
                    if wanted and wanted not in item.name.casefold():
                        continue
                    try:
                        entry = self._entry(number, parts, folder, item, local)
                    except (ToolError, OSError, ValueError):
                        continue  # закрытое или недоступное просто не показывается
                    if entry:
                        found.append(entry)
        except OSError as exc:
            raise ToolError("Не удалось прочитать папку: нет доступа или она пропала.") from exc
        keys = {"date": lambda e: -e["modified"], "size": lambda e: -e["size"],
                "type": lambda e: (e.get("kind", ""), e["name"].casefold())}
        found.sort(key=lambda e: (not e["folder"], keys.get(sort, lambda x: ())(e), e["name"].casefold(), e["name"]))
        offset = max(0, offset)
        return {"root": number, "path": "/".join(parts), "entries": found[offset:offset + PAGE],
                "total": len(found), "next": offset + PAGE if offset + PAGE < len(found) else None}

    def reachable(self, number: int, parts: list[str]) -> Path:
        """Настоящий путь, если до него можно дойти в проводнике; иначе отказ."""
        return self._locate(number, parts)

    def link(self, number: int, path: str) -> dict[str, Any]:
        """Одноразовая ссылка на выбранный файл."""
        parts = _split(path)
        if not parts:
            raise ToolError(CLOSED)
        file = self._locate(number, parts)
        return self._files.link(self._files.safe_file(str(file), ANY_TYPE))

    def chosen(self, number: int, path: str) -> str:
        """Настоящий путь выбранного в проводнике файла: «Отправить на телефон» из окна на ПК."""
        parts = _split(path)
        if not parts:
            raise ToolError(CLOSED)
        return str(self._files.safe_file(str(self._locate(number, parts)), ANY_TYPE))

    def open(self, number: int, path: str) -> None:
        """Открыть файл программой по умолчанию. Только из окна на ПК."""
        self._ops.open_file(str(self._chosen_file(number, path)))

    def reveal(self, number: int, path: str) -> None:
        """Показать файл или папку в Проводнике. Только из окна на ПК."""
        parts = _split(path)
        if not parts:
            raise ToolError(CLOSED)
        self._ops.show_in_folder(str(self._locate(number, parts)))

    def _chosen_file(self, number: int, path: str) -> Path:
        parts = _split(path)
        if not parts or Path(parts[-1]).suffix.lower() not in OPEN_TYPES:
            raise ToolError(CLOSED)
        return self._files.safe_file(str(self._locate(number, parts)), OPEN_TYPES)

    def _entry(self, number: int, parts: list[str], folder: Path, item: os.DirEntry,
               local: bool) -> dict[str, Any] | None:
        info = item.stat(follow_symlinks=False)
        if not _visible(item.name, info):
            return None
        target = folder / item.name
        if getattr(info, "st_file_attributes", 0) & REPARSE or item.is_symlink():
            # Ссылка или точка соединения: проверяется то, куда она ведёт на самом деле.
            target = self._locate(number, [*parts, item.name])
            info = target.stat()
        elif guard.system_place(str(target)) or target.is_relative_to(PROJECT_DIR):
            return None
        is_folder = stat.S_ISDIR(info.st_mode)
        kinds = {target.suffix.lower(), Path(item.name).suffix.lower()}  # и настоящее имя, и имя ссылки
        if not is_folder and (not stat.S_ISREG(info.st_mode) or kinds & guard.SCRIPT_TYPES):
            return None  # команды и сценарии (.bat, .lnk…) в проводнике не показываются
        entry = {"name": item.name, "folder": is_folder, "size": 0 if is_folder else info.st_size,
                 "modified": int(info.st_mtime), "kind": "folder" if is_folder else kind_of(item.name),
                 "sendable": not is_folder and self._files.sendable(target, info.st_size)}
        if is_folder and number == DESKTOP:
            # Вложенная папка рабочего стола: внутрь — только по folders (там её номер и путь), иначе закрыта.
            inside = self.address(target) if any(target.is_relative_to(r) for r in self._folders.roots) else None
            entry.update({"root": inside[0], "path": inside[1]} if inside else {"locked": True})
        return {**entry, "openable": not is_folder and kinds <= OPEN_TYPES} if local else entry

    def _locate(self, number: int, parts: list[str]) -> Path:
        """Настоящий путь: внутри folders, не системный, и на всём пути нет ничего скрытого и секретного."""
        if number == DESKTOP and self._folders.desktop is not None and len(parts) <= 1:
            return self._desktop_entry(parts)
        if not 0 <= number < len(self._folders.roots):
            raise ToolError("Такой папки нет. Обновите список.")
        written = self._folders.roots[number]
        try:
            for part in parts:
                written = written / part
                if not _visible(part, os.lstat(written)):
                    raise ToolError(CLOSED)
            real, root = self._folders.locate(str(written))
            real = guard.check(real)
            # По настоящему пути ещё раз: ссылка или короткое имя вида PASSWO~1 не откроют закрытое.
            current = root
            for part in real.relative_to(root).parts:
                current = current / part
                if not _visible(part, os.lstat(current)):
                    raise ToolError(CLOSED)
        except (OSError, ValueError) as exc:
            raise ToolError(CLOSED) from exc
        return real

    def _desktop_entry(self, parts: list[str]) -> Path:
        """Сам рабочий стол или то, что лежит прямо на нём: те же проверки, что у Folders.locate."""
        desktop = self._folders.desktop
        if not parts:
            return desktop
        try:
            if not _visible(parts[0], os.lstat(desktop / parts[0])):
                raise ToolError(CLOSED)
            real, _ = self._folders.locate(str(desktop / parts[0]))
            real = guard.check(real)
            if not _visible(real.name, os.lstat(real)):
                raise ToolError(CLOSED)
        except (OSError, ValueError) as exc:
            raise ToolError(CLOSED) from exc
        return real
