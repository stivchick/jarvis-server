"""Проводник вкладки «Файлы». Только явные действия пользователя."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from assistant.api.deps import Services
from assistant.api.local import is_local, require_local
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
def browse(request: Request, services: Services, root: int | None = None, path: str = "", query: str = "",
           offset: int = 0):
    browser = _browser(services)
    if root is None:
        return {"roots": browser.roots()}
    try:
        return browser.entries(root, path, query, offset, is_local(request))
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


def require_open(request: Request, services: Services) -> None:
    """Открытие файла запускает программу, поэтому нужны оба права, как у инструмента open_file, и этот ПК."""
    require_local(request)
    if not services.permissions.allowed("apps"):
        raise ApiError(400, "Разрешение «Программы» выключено в настройках.")


@router.post("/api/browse/open")
def open_file(body: LinkRequest, request: Request, services: Services):
    require_open(request, services)
    return _done(_browser(services).open, body)


@router.post("/api/browse/reveal")
def reveal(body: LinkRequest, request: Request, services: Services):
    require_open(request, services)
    return _done(_browser(services).reveal, body)


def _done(action, body: LinkRequest) -> dict[str, bool]:
    try:
        action(body.root, body.path)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    except OSError as exc:
        raise ApiError(400, "Не удалось открыть файл.") from exc
    return {"ok": True}
