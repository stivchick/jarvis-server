"""Явные действия пользователя: кнопки подтверждения, файлы, права, питание."""

import logging
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import FileResponse
from pydantic import BaseModel

from assistant.api.deps import Services
from assistant.errors import ApiError, ToolError
from assistant.services import power

log = logging.getLogger(__name__)
router = APIRouter()


class Confirmation(BaseModel):
    id: str
    approve: bool


class PermissionChange(BaseModel):
    browser: bool | None = None
    apps: bool | None = None
    files: bool | None = None
    mic: bool | None = None
    power: bool | None = None
    screen: bool | None = None


class PowerAction(BaseModel):
    action: Literal["shutdown", "cancel"]


@router.post("/api/confirm")
async def confirm(body: Confirmation, services: Services):
    return await services.conversation.confirm(body.id, body.approve)


@router.get("/api/files/{token}")
async def download(token: str, services: Services):
    if not services.permissions.allowed("files"):
        raise ApiError(400, "Отправка файлов выключена в настройках разрешений.")
    file = services.downloads.take(token)
    if not file:
        raise ApiError(400, "Ссылка устарела. Попросите отправить файл ещё раз.")
    return FileResponse(file, filename=file.name)


@router.put("/api/permissions")
def set_permissions(change: PermissionChange, services: Services):
    values = services.permissions.update(change.model_dump(exclude_none=True))
    log.info("Права изменены: %s", values)
    return values


@router.post("/api/power")
def set_power(body: PowerAction, services: Services):
    if not services.permissions.allowed("power"):
        raise ApiError(400, "Выключение ПК с телефона запрещено в настройках разрешений.")
    try:
        if body.action == "cancel":
            power.cancel()
            return {"ok": True}
        return {"ok": True, "delay": power.shutdown()}
    except ToolError as exc:
        raise ApiError(500, str(exc)) from exc
