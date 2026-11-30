"""«Поделиться» с телефона: кнопка, нажатая пользователем, над чужим текстом.

Отдельный адрес, а не /api/chat: присланное не должно стать словами пользователя."""

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from assistant.api.chat import check_session
from assistant.api.deps import Services
from assistant.container import Container
from assistant.core import share
from assistant.errors import ApiError, ToolError
from assistant.tools import web

log = logging.getLogger(__name__)
router = APIRouter()


class ShareRequest(BaseModel):
    action: Literal["summarize", "translate", "note", "open"]
    text: str
    session_id: str = ""


def _open_on_pc(url: str, services: Container) -> str:
    """Только один адрес целиком: открывается ровно то, что клиент показал возле кнопки."""
    if services.pc is None:
        raise ToolError("Управление компьютером выключено.")
    if not services.permissions.allowed("browser"):
        raise ToolError("Разрешение на управление браузером выключено в настройках.")
    if not share.LINK.fullmatch(url) or not url.isprintable():
        raise ToolError("Нужна одна ссылка http или https без другого текста.")
    web.check_public(url)
    return services.pc.apps.open_url(url)


@router.post("/api/share")
async def shared(body: ShareRequest, services: Services):
    text = body.text.strip()
    if not text or len(text) > share.MAX_SHARE_CHARS:
        raise ApiError(400, f"Присланный текст должен быть от 1 до {share.MAX_SHARE_CHARS} символов.")
    session_id = check_session(body.session_id)
    log.info("Поделиться: %s", body.action)
    try:
        if body.action == "note":
            reply = await asyncio.to_thread(services.notes.add_shared_note, text)
        elif body.action == "open":
            reply = await asyncio.to_thread(_open_on_pc, text, services)
        else:
            reply = await services.conversation.answer_shared(
                body.action, text, session_id, lambda: services.permissions.allowed("browser"))
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    return {"reply_text": reply}
