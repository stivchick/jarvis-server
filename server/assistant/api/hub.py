"""File Hub (server/FILES.md): рабочий стол, недавние файлы, приём файлов с телефона частями и история передач.

Только действия пользователя в клиенте, без Gemini и без модели. Передача — по тому же ключу X-API-Key, что и всё API;
байты идут телом запроса (application/octet-stream), не JSON и не base64. Открыть полученный файл на ПК — только из
окна на самом компьютере (require_open), как в проводнике «Файлов»."""

import asyncio
import logging
import time
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from assistant.api.browse import require_open
from assistant.api.deps import Services
from assistant.api.local import is_local
from assistant.container import Container
from assistant.errors import ApiError, ToolError
from assistant.tools.browse import DESKTOP
from assistant.tools.files import size_text
from assistant.tools.hub import CHUNK_BYTES, MAX_CHUNK_BYTES, FileHub

log = logging.getLogger(__name__)
router = APIRouter()

RECENT_NOTICE_SECONDS = 15 * 60  # столько окно на ПК показывает уведомление о полученном файле


class UploadStart(BaseModel):
    name: str = Field(max_length=500)
    size: int = Field(ge=0)
    root: int | None = None  # место проводника (-1 — рабочий стол); без него — папка из настроек
    path: str = Field(default="", max_length=1000)


class UploadFinish(BaseModel):
    sha256: str = Field(default="", max_length=64)


class TransferStatus(BaseModel):
    status: Literal["downloading", "done", "error"]


class HubSettings(BaseModel):
    receive_folder: str = Field(max_length=1000)  # desktop или путь разрешённой папки


def _hub(services: Container) -> FileHub:
    if services.pc is None or services.pc.hub is None:
        raise ApiError(400, "Файлы работают только с управлением ПК: нужен config.json на компьютере.")
    if not services.permissions.allowed("files"):
        raise ApiError(400, "Разрешение «Файлы» выключено в настройках.")
    return services.pc.hub


def _refused(exc: ToolError) -> ApiError:
    return ApiError(400, str(exc))


@router.get("/api/files/desktop")
def desktop(request: Request, services: Services, sort: str = "name", query: str = "", offset: int = 0):
    """То же, что /api/browse?root=-1: файлы и папки прямо на рабочем столе."""
    _hub(services)
    try:
        return services.pc.browser.entries(DESKTOP, "", query, offset, is_local(request), sort)
    except ToolError as exc:
        raise _refused(exc) from exc


@router.get("/api/files/recent")
async def recent(services: Services, days: int = 14, kind: str = "", query: str = "", limit: int = 30):
    """Недавно изменённые файлы рабочего стола и разрешённых папок; root и path — для скачивания и открытия."""
    _hub(services)
    pc = services.pc
    found = await asyncio.to_thread(pc.files.find, query[:200], kind, max(1, min(days, 365)), False,
                                    max(1, min(limit, 100)))
    items = []
    for item in found:
        where = pc.browser.address(item["path"])
        if where is None:
            continue
        items.append({"name": item["name"], "size": item["size"], "modified": int(item["modified"]),
                      "root": where[0], "path": where[1], "desktop": item["desktop"],
                      "sendable": pc.files.sendable(item["path"], item["size"])})
    return {"items": items}


# ---------- телефон -> ПК ----------

@router.post("/api/files/upload")
def upload_start(body: UploadStart, services: Services):
    try:
        return _hub(services).start(body.name, body.size, body.root, body.path)
    except ToolError as exc:
        raise _refused(exc) from exc
    except OSError as exc:
        log.warning("Приём файла не начат: %r", exc)
        raise ApiError(400, "Не удалось создать файл в папке назначения.") from exc


@router.get("/api/files/upload/{upload}")
def upload_status(upload: str, services: Services):
    try:
        return _hub(services).status(upload[:64])
    except ToolError as exc:
        raise _refused(exc) from exc


@router.put("/api/files/upload/{upload}")
async def upload_chunk(upload: str, request: Request, services: Services, offset: int = 0):
    """Часть файла телом запроса. Больше MAX_CHUNK_BYTES не читается."""
    hub = _hub(services)
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_CHUNK_BYTES:
            raise ApiError(413, f"Часть больше {MAX_CHUNK_BYTES // 1024 // 1024} МБ.")
        chunks.append(chunk)
    try:
        received = await asyncio.to_thread(hub.write, upload[:64], offset, chunks)
    except ToolError as exc:
        raise _refused(exc) from exc
    except OSError as exc:
        log.warning("Часть файла не записана: %r", exc)
        raise ApiError(400, "Не удалось записать файл на ПК (диск, права).") from exc
    return {"received": received}


@router.post("/api/files/upload/{upload}/finish")
async def upload_finish(upload: str, body: UploadFinish, services: Services):
    hub = _hub(services)
    try:
        return await asyncio.to_thread(hub.finish, upload[:64], body.sha256)
    except ToolError as exc:
        raise _refused(exc) from exc
    except OSError as exc:
        log.warning("Файл не сохранён: %r", exc)
        raise ApiError(400, "Не удалось сохранить файл на ПК.") from exc


@router.delete("/api/files/upload/{upload}")
def upload_cancel(upload: str, services: Services):
    _hub(services).cancel(upload[:64])
    return {"ok": True}


# ---------- история и уведомления ----------

@router.get("/api/files/transfers")
def transfers(services: Services, limit: int = 50):
    hub = _hub(services)
    return {"items": hub.history(max(1, min(limit, 200))), "chunk": CHUNK_BYTES,
            "max_bytes": services.pc.files.max_send, "max_text": size_text(services.pc.files.max_send),
            "receive_folder": services.profile.store.pref("receive_folder") if services.profile else ""}


@router.get("/api/files/received")
def received(services: Services, since: int = 0):
    """Полученные с телефона за последние минуты: окно на ПК показывает уведомление «Получен файл»."""
    hub = _hub(services)
    border = max(since, time.time() - RECENT_NOTICE_SECONDS)
    items = [item for item in hub.history(20) if item["direction"] == "to_pc" and item["status"] == "done"
             and item["updated"] >= border]
    return {"items": items}


@router.post("/api/files/transfers/{transfer}/status")
def transfer_status(transfer: int, body: TransferStatus, services: Services):
    """Телефон сообщает, что скачал файл (или не смог): только тогда передача «завершена»."""
    hub = _hub(services)
    hub.store.mark(transfer, body.status)
    return {"ok": True}


@router.post("/api/files/transfers/{transfer}/{action}")
async def transfer_open(transfer: int, action: Literal["open", "reveal"], request: Request, services: Services):
    """Открыть полученный файл или показать его в папке — только в окне на этом ПК, по нажатию."""
    require_open(request, services)
    hub = _hub(services)
    try:
        file = hub.received_file(transfer)
        if action == "open":
            text = await services.agent.execute("open_file", {"path": str(file)})
            return {"ok": True, "text": text if isinstance(text, str) else ""}
        await asyncio.to_thread(services.pc.fileops.show_in_folder, str(file))
    except ToolError as exc:
        raise _refused(exc) from exc
    except OSError as exc:
        raise ApiError(400, "Не удалось открыть файл.") from exc
    return {"ok": True}


@router.put("/api/files/settings")
def hub_settings(body: HubSettings, services: Services):
    """Куда сохранять файлы с телефона: desktop или разрешённая папка (проверяется сразу)."""
    hub = _hub(services)
    wanted = body.receive_folder.strip()
    try:
        if wanted and wanted.casefold() not in ("desktop", "рабочий стол"):
            folder, _ = services.pc.files.folders.locate(services.pc.files.folders.absolute(wanted))
            if not folder.is_dir():
                raise ToolError("Это не папка.")
            wanted = str(folder)
        services.profile.store.set_pref("receive_folder", wanted)
    except ToolError as exc:
        raise _refused(exc) from exc
    return {"receive_folder": wanted, "folder": hub.folder_title(hub.destination())}
