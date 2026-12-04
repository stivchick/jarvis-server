"""Явные действия пользователя: кнопки подтверждения, файлы, права, питание."""

import logging
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from assistant.api.deps import Services
from assistant.api.local import is_local
from assistant.errors import ApiError, ToolError
from assistant.services import power

log = logging.getLogger(__name__)
router = APIRouter()

LOCAL_ONLY = ("screen", "mic", "vision_screen", "live_screen", "computer", "remote_control")  # включаются только с ПК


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
    vision: bool | None = None
    vision_screen: bool | None = None
    vision_keep: bool | None = None
    live_audio: bool | None = None
    live_camera: bool | None = None
    live_screen: bool | None = None
    computer: bool | None = None
    remote_control: bool | None = None


class PowerAction(BaseModel):
    action: Literal["shutdown", "cancel"]


@router.post("/api/confirm")
async def confirm(body: Confirmation, services: Services):
    return await services.conversation.confirm(body.id, body.approve)


@router.get("/api/files/{token}")
async def download(token: str, services: Services):
    if not services.permissions.allowed("files"):
        raise ApiError(400, "Отправка файлов выключена в настройках разрешений.")
    transfer = services.downloads.transfer_of(token)
    file = services.downloads.take(token)
    if not file:
        raise ApiError(400, "Ссылка устарела. Попросите отправить файл ещё раз.")
    if transfer and services.pc is not None and services.pc.hub is not None:
        # Телефон начал скачивать; «готово» — только когда он сам сообщит (POST /api/files/transfers/{id}/status).
        services.pc.hub.store.mark(transfer, "downloading")
    # Оригинал как есть: имя, тип и байты не меняются; Content-Length — для прогресса на телефоне.
    return FileResponse(file, filename=file.name)


@router.put("/api/permissions")
def set_permissions(change: PermissionChange, request: Request, services: Services):
    wanted = change.model_dump(exclude_none=True)
    # Показ экрана и микрофон ПК включает только тот, кто сидит за компьютером: ключа доступа для этого мало.
    # Выключить их можно откуда угодно.
    if any(wanted.get(name) for name in LOCAL_ONLY) and not is_local(request):
        raise ApiError(400, "Показ экрана, микрофон ПК, анализ экрана, Computer Use и управление с телефона включаются "
                            "только в окне на самом компьютере.")
    values = services.permissions.update(wanted)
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
