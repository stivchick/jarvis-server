"""Открытие и изменение файлов в папках пользователя.

Каждое действие проходит две независимые проверки: путь внутри folders (Folders.locate) и не системный
(guard). Ничего не перезаписывается молча: копия и перенос не заменяют существующее, а удалённый или
заменённый файл уходит в корзину."""

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from assistant.errors import ToolError
from assistant.tools import guard, recycle, win32
from assistant.tools.files import MAX_READ_BYTES, OPEN_TYPES, Folders, check_secret, decode

WRITE_TYPES = {".txt", ".md", ".csv", ".log"}
MAX_WRITE_CHARS = 200_000
HIDDEN_OR_SYSTEM = 0x2 | 0x4
NOT_SAME_DEVICE = 17
UNREADABLE = chr(0xFFFD)  # на место нечитаемого байта Python ставит этот знак


@contextmanager
def _reported(action: str) -> Iterator[None]:
    """Отказ Windows (файл занят, нет прав, диск полон) — понятным текстом."""
    try:
        yield
    except OSError as exc:
        raise ToolError(f"{action}: {exc.strerror or exc}. Возможно, файл открыт в другой программе.") from exc


class FileOps:
    def __init__(self, folders: Folders) -> None:
        self._folders = folders

    # ---------- проверка путей ----------

    def check_paths(self, args: dict[str, Any]) -> None:
        """Отказ ещё до показа кнопки: запрещённое место нельзя даже предложить."""
        for path in (args.get("path", ""), *([args["target"]] if "target" in args else [])):
            self._locate(path)

    def _locate(self, path: str) -> Path:
        """Настоящий путь внутри папок пользователя. Про системную папку человек узнаёт прямо, поэтому guard первый."""
        wanted = self._folders.absolute(path)
        guard.check(wanted)
        place, _ = self._folders.locate(wanted)
        return place

    def _existing(self, path: str) -> Path:
        """Настоящий путь существующего файла, который можно менять."""
        file = guard.check_change(self._locate(path))
        check_secret(file.name)
        if not file.is_file():
            raise ToolError(f"Файл не найден: {file}")
        if file.stat().st_file_attributes & HIDDEN_OR_SYSTEM:
            raise ToolError("Скрытые и системные файлы закрыты.")
        return file

    def _new(self, path: str) -> Path:
        """Место для нового файла или папки: папка разрешена и существует, имя свободно."""
        wanted = Path(self._folders.absolute(path))
        guard.check(wanted)
        guard.check_name(wanted.name)
        check_secret(wanted.name)
        parent, _ = self._folders.locate(str(wanted.parent))
        place = parent / wanted.name
        guard.check_change(place)
        if place.suffix.lower() in guard.SCRIPT_TYPES:
            raise ToolError("Запрещено: сценарии и команды ассистент не создаёт.")
        if not parent.is_dir():
            raise ToolError(f"Папки нет: {parent}")
        if os.path.lexists(place):
            raise ToolError(f"Уже существует: {place}")
        return place

    def _destination(self, source: Path, target: str) -> Path:
        """Куда скопировать или перенести: папка либо новое имя. Расширение не меняется."""
        wanted = self._folders.absolute(target)
        self._locate(target)  # до обращения к диску: \\сервер\папка вышла бы в сеть
        if os.path.isdir(wanted):
            return self._new(os.path.join(wanted, source.name))
        old, new = source.suffix.lower(), Path(wanted).suffix.lower()
        if not new:
            wanted += source.suffix
        elif new != old and not {old, new} <= WRITE_TYPES:
            raise ToolError(f"Расширение файла менять нельзя: было {old or '(нет)'}, стало бы {new}.")
        return self._new(wanted)

    # ---------- инструменты ----------

    def open_file(self, path: str) -> str:
        place = guard.check(self._locate(path))
        with _reported("Не удалось открыть"):
            if place.is_dir():
                if guard.SHELL_FOLDER.search(place.name):
                    raise ToolError("Запрещено: это не обычная папка.")
                os.startfile(f"{place}\\")  # со слешем: иначе рядом лежащий «имя.exe» запустился бы вместо папки
                return f"Открыта папка: {place}"
            check_secret(place.name)
            if place.suffix.lower() not in OPEN_TYPES or not place.is_file():
                raise ToolError("Файл не найден или такой тип открывать нельзя.")
            os.startfile(str(place))
        return f"Открыт файл: {place}"

    def show_in_folder(self, path: str) -> None:
        """Не инструмент: кнопка «Показать в папке» в окне на ПК. Сам файл не открывается."""
        place = guard.check(self._locate(path))
        check_secret(place.name)
        if guard.SHELL_FOLDER.search(place.name) or not (
                place.is_dir() or place.is_file() and place.suffix.lower() in OPEN_TYPES):
            raise ToolError("Файл не найден или такой тип показывать нельзя.")
        win32.reveal(str(place))

    def write_file(self, path: str, text: str, mode: str = "create") -> str:
        text = str(text).replace("\r\n", "\n")
        if len(text) > MAX_WRITE_CHARS or any(ord(c) < 32 and c not in "\n\t" for c in text):
            raise ToolError("Текст слишком длинный или содержит служебные знаки.")
        if mode not in ("create", "append", "replace"):
            raise ToolError("Режим: create, append или replace.")
        file = self._new(path) if mode == "create" else self._existing(path)
        if file.suffix.lower() not in WRITE_TYPES:
            raise ToolError(f"Записывать можно только текст: {', '.join(sorted(WRITE_TYPES))}.")
        with _reported("Не удалось записать"):
            # Excel узнаёт кириллицу в CSV только по метке в начале файла.
            usual = "utf-8-sig" if file.suffix.lower() == ".csv" else "utf-8"
            if mode == "create":
                self._save(file, text.replace("\n", "\r\n"), usual, os.rename)
                return f"Создан файл: {file}"
            if mode == "replace":
                self._save(file, text.replace("\n", "\r\n"), usual, self._replace_through_bin)
                return f"Файл перезаписан, прежняя версия в корзине: {file}"
            self._append(file, text)
        return f"Дописано в файл: {file}"

    def _append(self, file: Path, text: str) -> None:
        if file.stat().st_size > MAX_READ_BYTES:
            raise ToolError("Файл слишком большой для изменения.")
        old, encoding = decode(file.read_bytes())
        if any(c == UNREADABLE or (ord(c) < 32 and c not in "\t\n\r\f\x1a") for c in old):  # например, UTF-16
            raise ToolError("Файл в незнакомой кодировке: дописывать в него нельзя, он бы испортился.")
        newline = "\n" if "\n" in old and "\r\n" not in old else "\r\n"
        glue = newline if old and not old.endswith("\n") else ""
        self._save(file, old + glue + text.replace("\n", newline), encoding, os.replace)

    @staticmethod
    def _replace_through_bin(temp: str, file: Path) -> None:
        recycle.to_bin(file)
        os.rename(temp, file)

    @staticmethod
    def _save(file: Path, text: str, encoding: str, put) -> None:
        """Файл появляется сразу целиком: сбой посередине не оставит половину."""
        try:
            data = text.encode(encoding)
        except UnicodeEncodeError as exc:
            raise ToolError("В кодировке этого файла нет некоторых знаков из текста.") from exc
        handle, temp = tempfile.mkstemp(dir=file.parent, prefix="~jarvis-", suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(data)
            put(temp, file)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def make_folder(self, path: str) -> str:
        place = self._new(path)
        with _reported("Не удалось создать папку"):
            place.mkdir()
        return f"Создана папка: {place}"

    def copy_file(self, path: str, target: str) -> str:
        source = self._existing(path)
        place = self._destination(source, target)
        with _reported("Не удалось скопировать"):
            self._copy(source, place)
        return f"Скопировано: {place}"

    @staticmethod
    def _copy(source: Path, place: Path) -> None:
        handle, temp = tempfile.mkstemp(dir=place.parent, prefix="~jarvis-", suffix=".tmp")
        os.close(handle)
        try:
            shutil.copy2(source, temp)
            os.rename(temp, place)  # в отличие от replace, не затирает появившийся тем временем файл
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def move_file(self, path: str, target: str) -> str:
        source = self._existing(path)
        place = self._destination(source, target)
        with _reported("Не удалось переместить"):
            try:
                os.rename(source, place)
            except OSError as exc:
                if getattr(exc, "winerror", 0) != NOT_SAME_DEVICE:
                    raise
                self._copy(source, place)  # другой диск: исходный файл убирается, только когда копия готова
                recycle.to_bin(source)
        return f"Перемещено: {place}"

    def delete_file(self, path: str) -> str:
        file = self._existing(path)
        recycle.to_bin(file)
        return f"Удалено в корзину: {file}"
