"""Проводник вкладки «Файлы»: содержимое папок из folders и ссылка на выбранный файл.

Это не инструмент модели: сюда ведут только действия пользователя (api/browse.py). Наружу уходят названия и
свойства, а сам файл — лишь по ссылке на выбранный. Клиент не присылает полных путей: только номер папки из
folders и путь внутри неё. Видно то, что можно получить на телефон: папки и файлы типов SEND_TYPES. Скрытых
(точка или атрибут Windows), секретных, системных и ведущих за пределы folders не видно, и по пути в них не зайти."""

import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from assistant.config import PROJECT_DIR
from assistant.errors import ToolError
from assistant.tools import guard
from assistant.tools.files import MAX_SEND_BYTES, SEND_TYPES, SKIPPED_DIRS, Folders, FileTools, check_secret

PAGE = 100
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

    def __init__(self, folders: Folders, files: FileTools, short: Callable[[Path], str]) -> None:
        self._folders = folders
        self._files = files
        self._short = short

    def roots(self) -> list[dict[str, Any]]:
        found = []
        for number, root in enumerate(self._folders.roots):
            try:
                if self._locate(number, []).is_dir():
                    found.append({"root": number, "name": root.name or str(root), "folder": self._short(root)})
            except (ToolError, OSError, ValueError):
                continue
        return found

    def entries(self, number: int, path: str = "", query: str = "", offset: int = 0) -> dict[str, Any]:
        """Сначала папки, потом файлы, по PAGE штук. query — часть названия в этой папке, без вложенных."""
        parts = _split(path)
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
                        entry = self._entry(number, parts, folder, item)
                    except (ToolError, OSError, ValueError):
                        continue  # закрытое или недоступное просто не показывается
                    if entry:
                        found.append(entry)
        except OSError as exc:
            raise ToolError("Не удалось прочитать папку: нет доступа или она пропала.") from exc
        found.sort(key=lambda e: (not e["folder"], e["name"].casefold(), e["name"]))
        offset = max(0, offset)
        return {"root": number, "path": "/".join(parts), "entries": found[offset:offset + PAGE],
                "total": len(found), "next": offset + PAGE if offset + PAGE < len(found) else None}

    def link(self, number: int, path: str) -> dict[str, Any]:
        """Одноразовая ссылка на выбранный файл."""
        parts = _split(path)
        if not parts:
            raise ToolError(CLOSED)
        file = self._locate(number, parts)
        return self._files.link(self._files.safe_file(str(file), SEND_TYPES))

    def _entry(self, number: int, parts: list[str], folder: Path, item: os.DirEntry) -> dict[str, Any] | None:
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
        if not is_folder and not (stat.S_ISREG(info.st_mode) and target.suffix.lower() in SEND_TYPES
                                  and Path(item.name).suffix.lower() in SEND_TYPES):
            return None
        return {"name": item.name, "folder": is_folder, "size": 0 if is_folder else info.st_size,
                "modified": int(info.st_mtime), "sendable": not is_folder and info.st_size <= MAX_SEND_BYTES}

    def _locate(self, number: int, parts: list[str]) -> Path:
        """Настоящий путь: внутри folders, не системный, и на всём пути нет ничего скрытого и секретного."""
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
