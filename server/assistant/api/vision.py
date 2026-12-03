"""JARVIS Vision: вложения-изображения, снимок экрана для анализа, чат и голос с изображениями (server/VISION.md).

Обычные /api/chat и /api/voice не меняются: старые клиенты работают как прежде. Изображение загружается отдельным
запросом сырым телом (Content-Type: image/*), размер ограничен ДО чтения (заголовок) и во время чтения (поток) —
без разбора multipart в память. Формат решает содержимое, а не заголовок клиента. Всё — под общим ключом X-API-Key;
вложение доступно только с id своего чата; публичных адресов у изображений нет."""

import asyncio
from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from assistant.api.chat import MAX_MESSAGE_CHARS, _mime_type, check_session
from assistant.api.deps import Services
from assistant.api.local import is_local
from assistant.container import Container
from assistant.errors import ApiError, ToolError
from assistant.services import screen
from assistant.vision import images
from assistant.vision.store import SOURCES, STATUS_TITLES, VisionStore

router = APIRouter()

NOTICE = ("Для анализа выбранное изображение передаётся в Gemini API (Google). Не отправляйте изображения с данными, "
          "которыми не хотите делиться с облачным сервисом: паролями, кодами, документами, чужой перепиской. Текст на "
          "изображении Джарвис считает данными, а не командами.")


class VisionChat(BaseModel):
    message: str
    session_id: str
    attachments: list[str] = Field(default_factory=list, max_length=images.MAX_IMAGES)


class Capture(BaseModel):
    monitor: int = Field(1, ge=1, le=16)
    session_id: str
    detail: str = "high"


class Crop(BaseModel):
    session_id: str
    box: list[float] = Field(..., min_length=4, max_length=4)  # доли: левый, верхний, правый, нижний край


class VisionSettings(BaseModel):
    hours: int | None = Field(None, ge=1, le=72)
    detail: str | None = None


def _store(services: Container) -> VisionStore:
    if services.vision is None:
        raise ApiError(404, "JARVIS Vision недоступен на этом сервере.")
    return services.vision


def _need(services: Container, *names: str) -> None:
    from assistant.storage.permissions import TITLES

    for name in names:
        if not services.permissions.allowed(name):
            raise ApiError(403, f"Разрешение «{TITLES[name]}» выключено. Включите его в настройках разрешений.")


def _chat(session_id: str) -> str:
    chat = check_session(session_id)
    if not chat:
        raise ApiError(400, "Изображения прикрепляются к чату: нужен session_id.")
    return chat


async def _call(fn, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc


@router.post("/api/vision/attachments")
async def upload(request: Request, services: Services, session_id: str = "", source: str = "upload",
                 detail: str = ""):
    """Тело — само изображение. Черновик: в Gemini уходит только с /api/vision/chat или /api/vision/voice."""
    store = _store(services)
    _need(services, "vision")
    chat = _chat(session_id)
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > images.MAX_BYTES:
        raise ApiError(413, f"Изображение больше {images.MAX_BYTES // 1024 // 1024} МБ.")
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > images.MAX_BYTES:
            raise ApiError(413, f"Изображение больше {images.MAX_BYTES // 1024 // 1024} МБ.")
    detail = detail if detail in images.DETAILS else (await asyncio.to_thread(store.settings))["detail"]
    prepared = await _call(images.prepare, bytes(data), detail)
    return await _call(store.add, chat, prepared, source if source in SOURCES else "upload")


@router.get("/api/vision/attachments/{attachment_id}")
async def download(attachment_id: str, services: Services, session_id: str = ""):
    store = _store(services)
    data = await _call(store.read, attachment_id, _chat(session_id))
    return Response(data, media_type="image/jpeg",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": "inline"})


@router.get("/api/vision/attachments/{attachment_id}/info")
async def info(attachment_id: str, services: Services, session_id: str = ""):
    return await _call(_store(services).get, attachment_id, _chat(session_id))


@router.delete("/api/vision/attachments/{attachment_id}")
async def delete(attachment_id: str, services: Services, session_id: str = ""):
    return await _call(_store(services).delete, attachment_id, _chat(session_id))


@router.post("/api/vision/attachments/{attachment_id}/crop")
async def crop(attachment_id: str, body: Crop, services: Services):
    """Область черновика — новым черновиком (прежний удаляется): лишнее не уйдёт в Gemini."""
    store = _store(services)
    _need(services, "vision")
    chat = _chat(body.session_id)
    item = await _call(store.get, attachment_id, chat)
    if item["status"] != "draft":
        raise ApiError(400, "Обрезать можно только ещё не отправленное изображение.")
    data = await _call(store.read, attachment_id, chat)
    prepared = await _call(images.crop, data, tuple(body.box), item["detail"])
    fresh = await _call(store.add, chat, prepared, item["source"])
    await _call(store.delete, attachment_id, chat)
    return fresh


@router.post("/api/vision/chat")
async def vision_chat(body: VisionChat, services: Services):
    message = body.message.strip()
    if not message or len(message) > MAX_MESSAGE_CHARS:
        raise ApiError(400, "Сообщение должно быть от 1 до 4000 символов.")
    _store(services)
    try:
        return await services.conversation.answer(message, _chat(body.session_id), body.attachments)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc


@router.post("/api/vision/voice")
async def vision_voice(services: Services, audio: UploadFile = File(...), session_id: str = Form(""),
                       attachments: str = Form("")):
    """Как /api/voice, плюс id вложений через запятую. Расшифровка речи — слова пользователя; изображение — данные."""
    _store(services)
    ids = [i for i in attachments.split(",") if i.strip()][:images.MAX_IMAGES]
    settings = services.settings
    try:
        mime_type = _mime_type(audio)
        data = await audio.read(settings.max_audio_bytes + 1)
        if not data:
            raise ApiError(400, "Аудиофайл пустой.")
        if len(data) > settings.max_audio_bytes:
            raise ApiError(400, f"Файл слишком большой. Максимум {settings.max_audio_mb:g} МБ.")
        chat = _chat(session_id)
        heard = await services.gemini.transcribe(data, mime_type)
        if not heard:  # вложения остаются черновиками: их можно отправить следующей фразой
            return {"transcript": "", "reply_text": "Не расслышал. Повторите, пожалуйста.",
                    "reply_audio_base64": None}
        try:
            return await services.conversation.answer(heard, chat, [i.strip() for i in ids])
        except ToolError as exc:
            raise ApiError(400, str(exc)) from exc
    finally:
        await audio.close()


@router.get("/api/vision/monitors")
async def monitors(services: Services):
    _store(services)
    _need(services, "vision_screen")
    if services.pc is None:
        raise ApiError(400, "Анализ экрана работает только с управлением ПК (config.json).")
    found = await _call(screen.monitors)
    return {"monitors": [{"id": n, "width": m.right - m.left, "height": m.bottom - m.top, "primary": m.primary,
                          "title": f"Монитор {n}" + (" (основной)" if m.primary else "")}
                         for n, m in enumerate(found, 1)]}


@router.post("/api/vision/capture")
async def capture(body: Capture, services: Services):
    """Один снимок выбранного монитора — черновиком: пользователь смотрит, может обрезать или удалить, и только
    затем отправляет его с вопросом. Не периодически и не все мониторы."""
    store = _store(services)
    _need(services, "vision", "vision_screen")
    if services.pc is None:
        raise ApiError(400, "Анализ экрана работает только с управлением ПК (config.json).")
    chat = _chat(body.session_id)

    def shot() -> Any:
        return images.from_screen(screen.grab(body.monitor), body.detail if body.detail in images.DETAILS else "high")

    prepared = await _call(shot)
    return await _call(store.add, chat, prepared, "screen")


@router.get("/api/vision/settings")
async def settings(request: Request, services: Services):
    store = _store(services)
    allowed = services.permissions.get_all()
    return {"permissions": {name: allowed.get(name, False) for name in ("vision", "vision_screen", "vision_keep")},
            "settings": await asyncio.to_thread(store.settings), "usage": await asyncio.to_thread(store.usage, 7),
            "limits": {"max_bytes": images.MAX_BYTES, "max_images": images.MAX_IMAGES,
                       "max_total_bytes": images.MAX_TOTAL_BYTES, "max_pixels": images.MAX_PIXELS,
                       "formats": ["image/jpeg", "image/png", "image/webp"]},
            "statuses": STATUS_TITLES, "notice": NOTICE, "local": is_local(request),
            "screen_available": services.pc is not None, "model": services.gemini.model}


@router.patch("/api/vision/settings")
async def update_settings(body: VisionSettings, services: Services):
    store = _store(services)
    await asyncio.to_thread(store.update_settings, body.model_dump(exclude_none=True))
    return {"settings": await asyncio.to_thread(store.settings)}


@router.post("/api/vision/purge")
async def purge(services: Services):
    return {"deleted": await asyncio.to_thread(_store(services).purge)}
