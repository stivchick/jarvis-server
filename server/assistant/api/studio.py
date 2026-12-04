"""JARVIS Studio (server/STUDIO.md): список материалов, карточка, версии, скачивание, открытие на ПК, экспорт.
Только действия пользователя; путь на диске клиентам не отдаётся."""

import asyncio
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel

from assistant.api.browse import require_open
from assistant.api.deps import Services
from assistant.container import Container
from assistant.errors import ApiError, ToolError
from assistant.studio.artifacts import Studio
from assistant.studio.spec import KINDS
from assistant.tools.files import ANY_TYPE

router = APIRouter()

PREVIEW_TYPES = {"png": "image/png", "svg": "image/svg+xml"}
MAX_PREVIEW = 8 * 1024 * 1024


class ExportRequest(BaseModel):
    format: Literal["docx", "pdf", "pptx", "md", "txt"]


class StudioSettings(BaseModel):
    folder: str | None = None    # desktop, default или путь разрешённой папки
    style: str | None = None     # стиль презентаций по умолчанию
    language: str | None = None  # язык документов


def _studio(services: Container) -> Studio:
    if services.studio is None or services.pc is None:
        raise ApiError(400, "Studio работает только с управлением ПК: нужен config.json на компьютере.")
    if not services.permissions.allowed("files"):
        raise ApiError(400, "Разрешение «Файлы» выключено в настройках.")
    return services.studio


async def _call(function, *args):
    try:
        return await asyncio.to_thread(function, *args)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    except OSError as exc:
        raise ApiError(400, "Файл материала недоступен.") from exc


def _active_research(services: Container) -> list[dict]:
    if not services.tasks.enabled:
        return []
    runtime = services.tasks
    found = runtime.store.tasks("", 20)
    return [runtime.view(task) for task in found
            if task["state"].get("research") and task["status"] not in ("completed", "partial", "failed",
                                                                          "cancelled")][:5]


@router.get("/api/studio")
async def materials(services: Services, kind: str = "", limit: int = 30):
    """Последние материалы (карточки) и идущие исследования — для раздела «Материалы»."""
    studio = _studio(services)
    if kind and kind not in set(KINDS.values()) | {"image"}:
        raise ApiError(400, "Такого вида материалов нет.")
    items = await asyncio.to_thread(studio.store.recent, kind, max(1, min(100, limit)))
    cards = await asyncio.to_thread(lambda: [studio.card(item) for item in items])
    research = await asyncio.to_thread(_active_research, services)
    return {"materials": cards, "research": research, "folder": await asyncio.to_thread(_folder_name, studio)}


def _folder_name(studio: Studio) -> str:
    try:
        return studio.folder().name
    except ToolError:
        return ""


@router.get("/api/studio/templates")
async def templates(services: Services):
    _studio(services)
    return Studio.templates()


@router.get("/api/studio/settings")
async def settings(services: Services):
    _studio(services)
    pref = services.profile.store.pref if services.profile else (lambda key: "")
    return {"folder": pref("studio_folder") or "default", "style": pref("presentation_style") or "",
            "language": pref("document_language") or "ru"}


@router.put("/api/studio/settings")
async def update_settings(body: StudioSettings, request: Request, services: Services):
    """Папку меняет только окно на этом ПК (путь — локальный); стиль и язык — любой клиент."""
    _studio(services)
    if services.profile is None:
        raise ApiError(400, "Профиль недоступен.")
    store = services.profile.store
    try:
        if body.folder is not None:
            from assistant.api.local import require_local

            require_local(request)
            await asyncio.to_thread(store.set_pref, "studio_folder", "" if body.folder == "default" else body.folder)
        if body.style is not None:
            await asyncio.to_thread(store.set_pref, "presentation_style", body.style)
        if body.language is not None:
            await asyncio.to_thread(store.set_pref, "document_language", body.language)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    return await settings(services)


@router.get("/api/studio/{number}")
async def material(number: int, services: Services):
    return await _call(_studio(services).view, number)


@router.post("/api/studio/{number}/link")
async def link(number: int, services: Services, version: int = 0):
    """Одноразовая ссылка «Скачать» (как у «Файлов»); version — прежняя версия."""
    studio = _studio(services)
    if not version:
        return await _call(studio.link, number)

    def old() -> dict:
        item = studio._item(number)
        found = studio.store.version(item["id"], version)
        if not found:
            raise ToolError("Такой версии нет.")
        files = services.pc.files
        return files.link(files.safe_file(found["path"], ANY_TYPE))

    return await _call(old)


@router.post("/api/studio/{number}/export")
async def export(number: int, body: ExportRequest, services: Services):
    result = await _call(_studio(services).export, number, body.format)
    return {"material": result["_studio"][0]}


@router.post("/api/studio/{number}/shelf")
async def to_shelf(number: int, services: Services):
    """Во вкладку «Файлы» (оттуда телефон скачивает когда угодно)."""
    studio = _studio(services)
    await _call(lambda: studio._remember(services.pc.files.safe_file(str(studio.file(number)), ANY_TYPE)))
    return {"ok": True}


@router.get("/api/studio/{number}/preview")
async def preview(number: int, services: Services):
    """Только настоящие картинки (PNG и SVG, созданные Studio). Для документов превью нет."""
    studio = _studio(services)

    def read() -> tuple[bytes, str]:
        item = studio._item(number)
        if item["format"] not in PREVIEW_TYPES:
            raise ToolError("Для этого формата превью нет.")
        file = services.pc.files.safe_file(str(Path(item["path"])), ANY_TYPE)
        if file.stat().st_size > MAX_PREVIEW:
            raise ToolError("Файл слишком большой для превью.")
        return file.read_bytes(), PREVIEW_TYPES[item["format"]]

    data, mime = await _call(read)
    return Response(data, media_type=mime, headers={"Content-Security-Policy": "default-src 'none'; "
                                                    "style-src 'unsafe-inline'; img-src data:",
                                                    "X-Content-Type-Options": "nosniff"})


@router.delete("/api/studio/{number}")
async def hide(number: int, services: Services):
    """Убрать из списка. Файл на диске остаётся (удаление — только через корзину и кнопку)."""
    studio = _studio(services)
    await _call(studio._item, number)
    await asyncio.to_thread(studio.store.hide, number)
    return {"ok": True}


# Последним: иначе «export» и «shelf» попали бы сюда.
@router.post("/api/studio/{number}/{action}")
async def use(number: int, action: Literal["open", "reveal"], request: Request, services: Services):
    """Открыть или показать в папке — только окно на этом ПК и с правом «Программы»."""
    require_open(request, services)
    studio = _studio(services)
    if action == "open":
        await _call(studio.open_tool, number)
    else:
        await _call(lambda: services.pc.fileops.show_in_folder(str(studio.file(number))))
    return {"ok": True}
