"""Карточки результатов поиска и уровень автономности (server/AUTONOMY.md). Действия пользователя, не модели."""

import asyncio
import logging

from fastapi import APIRouter
from pydantic import BaseModel, Field

from assistant.api.deps import Services
from assistant.errors import ApiError, ToolError
from assistant.storage.permissions import AUTONOMY

log = logging.getLogger(__name__)
router = APIRouter()


class OpenResult(BaseModel):
    chat_id: str = Field(max_length=64)
    search_id: str = Field(max_length=16)
    number: int = Field(ge=1, le=50)


class Autonomy(BaseModel):
    level: str


@router.post("/api/search/open")
async def open_result(body: OpenResult, services: Services):
    """Кнопка «Открыть на ПК» у карточки: тот же инструмент open_result через Agent.execute (права, общий ресурс
    рабочего стола), без Gemini. Выбирается только из сохранённых результатов этого чата."""
    if services.pc is None:
        raise ApiError(400, "Управление компьютером выключено: открыть можно только на телефоне.")
    try:
        output = await services.agent.execute("open_result", {"number": body.number, "search_id": body.search_id},
                                              body.chat_id)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    return {"text": output["result"] if isinstance(output, dict) else str(output)}


@router.get("/api/autonomy")
def get_autonomy(services: Services):
    return {"level": services.permissions.autonomy(), "levels": AUTONOMY}


@router.put("/api/autonomy")
async def set_autonomy(body: Autonomy, services: Services):
    if body.level not in AUTONOMY:
        raise ApiError(400, "Уровни: " + ", ".join(AUTONOMY))
    level = await asyncio.to_thread(services.permissions.set_autonomy, body.level)
    log.info("Уровень автономности: %s", level)
    return {"level": level, "levels": AUTONOMY}
