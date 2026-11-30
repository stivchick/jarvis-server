"""«Показать экран ПК»: только явный запрос клиента, под своим разрешением."""

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel

from assistant.api.deps import Services
from assistant.container import Container
from assistant.errors import ApiError, ToolError
from assistant.services import screen

router = APIRouter()


class ScreenRequest(BaseModel):
    monitor: int


def _check(services: Container) -> None:
    # Без управления ПК сервер принимает и короткий ключ доступа (check_access_key): экран за ним не отдаём.
    if services.pc is None:
        raise ApiError(400, "Показ экрана работает только с управлением ПК: нужен config.json на компьютере.")
    if not services.permissions.allowed("screen"):
        raise ApiError(400, "Показ экрана выключен в настройках разрешений.")


@router.get("/api/screen/monitors")
def list_monitors(services: Services):
    _check(services)
    try:
        found = screen.monitors()
    except ToolError as exc:
        raise ApiError(500, str(exc)) from exc
    return {"monitors": [{"id": number, "width": m.right - m.left, "height": m.bottom - m.top,
                          "primary": m.primary} for number, m in enumerate(found, 1)]}


@router.post("/api/screen")
def take_screenshot(body: ScreenRequest, services: Services):
    _check(services)
    try:
        picture = screen.capture(body.monitor)
    except ToolError as exc:
        raise ApiError(500, str(exc)) from exc
    # no-store: ни браузер, ни туннель не должны сохранять снимок.
    return Response(picture, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
