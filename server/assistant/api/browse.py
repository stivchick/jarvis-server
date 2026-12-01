"""Проводник вкладки «Файлы». Только явные действия пользователя."""

from fastapi import APIRouter
from pydantic import BaseModel

from assistant.api.deps import Services
from assistant.errors import ApiError, ToolError
from assistant.tools.browse import FolderBrowser

router = APIRouter()


class LinkRequest(BaseModel):
    root: int
    path: str


def _browser(services: Services) -> FolderBrowser:
    if services.pc is None:
        raise ApiError(400, "Файлы работают только с управлением ПК: нужен config.json на компьютере.")
    if not services.permissions.allowed("files"):
        raise ApiError(400, "Разрешение «Файлы» выключено в настройках.")
    return services.pc.browser


@router.get("/api/browse")
def browse(services: Services, root: int | None = None, path: str = "", query: str = "", offset: int = 0):
    browser = _browser(services)
    if root is None:
        return {"roots": browser.roots()}
    try:
        return browser.entries(root, path, query, offset)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc


@router.post("/api/browse/link")
def link(body: LinkRequest, services: Services):
    browser = _browser(services)
    try:
        return browser.link(body.root, body.path)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    except OSError as exc:  # файл пропал между проверкой и чтением
        raise ApiError(400, "Не удалось прочитать файл.") from exc
