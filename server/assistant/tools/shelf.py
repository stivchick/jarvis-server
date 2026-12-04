"""Вкладка «Файлы»: список, добавление по имени, пути или ссылке и ссылки на получение.

Это не инструмент модели: сюда ведут только действия пользователя (api/shelf.py). Правила те же, что у
инструментов: файлы только через safe_file (folders, без секретных и скрытых), скачивание только через
download.py (белый список). Каждый файл списка проверяется заново при показе и при получении."""

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from assistant.core.tool import current_chat
from assistant.errors import ToolError
from assistant.storage.shelf import ShelfStore
from assistant.tools.download import DownloadTool
from assistant.tools.fileops import FileOps
from assistant.tools.files import ANY_TYPE, OPEN_TYPES, Folders, FileTools, check_secret, kind_of, size_text


class FileShelf:
    """short(папка) — как показать папку без имени пользователя Windows."""

    def __init__(self, store: ShelfStore, folders: Folders, files: FileTools, ops: FileOps,
                 downloader: DownloadTool, short: Callable[[Path], str]) -> None:
        self._ops = ops
        self._store = store
        self._folders = folders
        self._files = files
        self._downloader = downloader
        self._short = short

    def items(self) -> list[dict[str, Any]]:
        """Пропавшие и ставшие недоступными файлы не показываются. sendable — можно ли получить на телефон."""
        found = []
        for number, path in self._store.all():
            try:
                file, _ = self._folders.locate(path)
                check_secret(file.name)
                if not file.is_file():
                    continue
                size = file.stat().st_size
            except (ToolError, OSError):
                continue
            found.append({"id": number, "name": file.name, "size": size, "folder": self._short(file.parent),
                          "kind": kind_of(file.name), "sendable": self._files.sendable(file, size),
                          "openable": file.suffix.lower() in OPEN_TYPES})
        return found

    def link(self, number: int) -> dict[str, Any]:
        """Новая одноразовая ссылка на файл из списка."""
        return self._files.link(self._files.safe_file(self._path(number), ANY_TYPE))

    def open(self, number: int) -> None:
        """Открыть файл программой по умолчанию. Только из окна на ПК."""
        self._ops.open_file(str(self._files.safe_file(self._path(number), OPEN_TYPES)))

    def reveal(self, number: int) -> None:
        """Показать файл в Проводнике. Только из окна на ПК."""
        self._ops.show_in_folder(str(self._files.safe_file(self._path(number), OPEN_TYPES)))

    def _path(self, number: int) -> str:
        path = next((path for found, path in self._store.all() if found == number), None)
        if path is None:
            raise ToolError("Этого файла уже нет в списке.")
        return path

    def download(self, url: str, chat: str) -> dict[str, Any]:
        """В список файл попадёт сам, когда скачается. Долгая загрузка сообщит о результате в чат chat."""
        current_chat.set(chat)
        return {"message": self._downloader.download_file(url)["message"]}

    def add(self, source: str) -> dict[str, Any]:
        """source — имя или путь. Точный файл добавляется сразу, по словам из имени предлагаются совпадения."""
        source = source.strip().strip('"')
        exact = self._folders.absolute(source)
        is_path = os.path.basename(source) != source or bool(os.path.splitdrive(source)[0])
        if not is_path and not os.path.isfile(exact):
            matches = self._files.search(source, ANY_TYPE)
            if not matches:
                raise ToolError("Таких файлов в ваших папках нет.")
            return {"message": "Выберите файл.", "matches": matches}
        file = self._files.safe_file(exact, ANY_TYPE)
        if file.stat().st_size > self._files.max_send:
            raise ToolError(f"Файл больше предела передачи ({size_text(self._files.max_send)}).")
        self._store.add(file)
        return {"message": f"Добавлено: {file.name}"}
