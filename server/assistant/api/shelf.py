"""Вкладка «Файлы»: добавить файл или получить ссылку на него. Только явные действия пользователя."""

import logging
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from assistant.api.browse import require_open
from assistant.api.chat import MAX_MESSAGE_CHARS, check_session
from assistant.api.deps import Services
from assistant.container import Container
from assistant.errors import ApiError, ToolError
from assistant.tools.shelf import FileShelf

log = logging.getLogger(__name__)
router = APIRouter()


class ShelfRequest(BaseModel):
    source: str = ""
    session_id: str = ""
    root: int | None = None  # из проводника: номер папки (-1 — рабочий стол) и путь внутри, как у /api/browse/link
    path: str = ""


def _shelf(services: Container, *needed: str) -> FileShelf:
    if services.pc is None:
        raise ApiError(400, "Файлы работают только с управлением ПК: нужен config.json на компьютере.")
    for name, title in (("files", "Файлы"), ("browser", "Браузер и сайты")):
        if name in needed and not services.permissions.allowed(name):
            raise ApiError(400, f"Разрешение «{title}» выключено в настройках.")
    return services.pc.shelf


@router.post("/api/shelf")
def add(body: ShelfRequest, services: Services):
    source = body.source.strip()
    if body.root is not None:  # «Отправить на телефон» из проводника окна на ПК
        shelf = _shelf(services, "files")
        try:
            return shelf.add(services.pc.browser.chosen(body.root, body.path[:MAX_MESSAGE_CHARS]))
        except ToolError as exc:
            raise ApiError(400, str(exc)) from exc
    if not source or len(source) > MAX_MESSAGE_CHARS:
        raise ApiError(400, "Укажите имя, путь или ссылку на файл (до 4000 символов).")
    link = "://" in source
    shelf = _shelf(services, "files", *(["browser"] if link else []))  # скачиванию нужны оба, как у инструмента
    try:
        if link:
            chat = check_session(body.session_id)
            if not services.chats.exists(chat):  # у клиента ещё пустой чат: пустышку ради загрузки не заводим
                chat = services.chats.latest() or services.chats.ensure()
            return shelf.download(source, chat)
        return shelf.add(source)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    except (OSError, ValueError) as exc:  # путь, который Windows не может даже разобрать
        log.warning("Файл не добавлен: %r", exc)
        raise ApiError(400, "Не удалось прочитать этот путь.") from exc


@router.post("/api/shelf/{number}/link")
def link(number: int, services: Services):
    shelf = _shelf(services, "files")
    try:
        return shelf.link(number)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc


@router.post("/api/shelf/{number}/{action}")
def use(number: int, action: Literal["open", "reveal"], request: Request, services: Services):
    require_open(request, services)
    shelf = _shelf(services, "files")
    try:
        (shelf.open if action == "open" else shelf.reveal)(number)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    except OSError as exc:
        raise ApiError(400, "Не удалось открыть файл.") from exc
    return {"ok": True}
