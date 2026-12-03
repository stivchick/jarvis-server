"""Запросы к ассистенту: текст и голос."""

import asyncio
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from pydantic import BaseModel

from assistant.api.deps import Services
from assistant.core.tool import current_mode
from assistant.errors import ApiError
from assistant.services.endpoint import MAX_BYTES

router = APIRouter()

MAX_MESSAGE_CHARS = 4000
MAX_SESSION_CHARS = 128
# Тип из запроса -> тип, который передаётся в Gemini.
MIME_TYPES = {
    "audio/webm": "audio/webm",
    "video/webm": "audio/webm",
    "audio/ogg": "audio/ogg",
    "audio/wav": "audio/wav",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/mp4": "audio/m4a",
    "audio/m4a": "audio/m4a",
    "audio/x-m4a": "audio/m4a",
    "video/mp4": "audio/m4a",
}
EXTENSIONS = {
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".mp4": "audio/m4a",
    ".m4a": "audio/m4a",
}


class ChatRequest(BaseModel):
    message: str
    session_id: str = ""


def check_session(session_id: str) -> str:
    session_id = session_id.strip()
    if len(session_id) > MAX_SESSION_CHARS:
        raise ApiError(400, "session_id длиннее 128 символов.")
    return session_id


def _mime_type(audio: UploadFile) -> str:
    declared = (audio.content_type or "").split(";")[0].strip().lower()
    if declared in ("", "application/octet-stream"):
        mime_type = EXTENSIONS.get(Path(audio.filename or "").suffix.lower())
    else:
        mime_type = MIME_TYPES.get(declared)
    if not mime_type:
        raise ApiError(400, f"Формат '{declared or 'неизвестен'}' не поддерживается. "
                            "Нужен audio/webm, audio/ogg, audio/wav или audio/mp4.")
    return mime_type


@router.post("/api/chat")
async def chat(body: ChatRequest, services: Services):
    message = body.message.strip()
    if not message or len(message) > MAX_MESSAGE_CHARS:
        raise ApiError(400, "Сообщение должно быть от 1 до 4000 символов.")
    return await services.conversation.answer(message, check_session(body.session_id))


@router.post("/api/voice")
async def voice(services: Services, audio: UploadFile = File(...), session_id: str = Form("")):
    settings = services.settings
    try:
        mime_type = _mime_type(audio)
        data = await audio.read(settings.max_audio_bytes + 1)
        if not data:
            raise ApiError(400, "Аудиофайл пустой.")
        if len(data) > settings.max_audio_bytes:
            raise ApiError(400, f"Файл слишком большой. Максимум {settings.max_audio_mb:g} МБ.")
        session_id = check_session(session_id)
        heard = await services.gemini.transcribe(data, mime_type)
        if not heard:
            return {"transcript": "", "reply_text": "Не расслышал. Повторите, пожалуйста.",
                    "reply_audio_base64": None}
        current_mode.set("standard")  # для журнала разработчика о кнопках
        return await services.conversation.answer(heard, session_id)
    finally:
        await audio.close()  # удаляет временный файл загрузки, если он создавался


@router.post("/api/voice/pause")
async def voice_pause(request: Request, services: Services):
    """Конец ли это фразы. Ни Gemini, ни чата, ни инструментов: ответ меняет только длину паузы у клиента."""
    data = b""
    async for part in request.stream():
        data += part
        if len(data) > MAX_BYTES:
            raise ApiError(400, "Отрывок слишком длинный.")
    return {"state": await asyncio.to_thread(services.endpoint.check, data)}
