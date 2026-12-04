"""Сборка FastAPI: запуск и остановка, проверка ключа, ошибки, маршруты, веб-клиент."""

import logging
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from assistant.api import (actions, automations, browse, chat, control, hub, integrations, memory, profile, screen,
                           share, shelf, speech, sync, tasks, vision, wake, live, search, studio, research)
from assistant.tools.hub import MAX_CHUNK_BYTES
from assistant.vision.images import MAX_BYTES as IMAGE_BYTES
from assistant.config import PROJECT_DIR
from assistant.container import Container

log = logging.getLogger(__name__)

CLIENT_FOLDERS = ("fronted", "frontend")
POLLED_PATHS = ("/api/reminders", "/api/state", "/api/tts/wait", "/api/wake/pause",
                "/api/voice/pause", "/api/tasks", "/api/notifications", "/api/files/received", "/api/control",
                "/api/control/frame")  # частый опрос не засоряет журнал
FORM_OVERHEAD = 64 * 1024


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    container: Container = app.state.container
    await container.start()
    try:
        yield
    finally:
        await container.stop()


def _error(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def _client_address(request: Request) -> str:
    return (request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for")
            or (request.client.host if request.client else "?"))


def _reject(request: Request, container: Container) -> JSONResponse | None:
    """Проверяет ключ и размер до чтения тела запроса."""
    if not request.url.path.startswith("/api/") or request.method == "OPTIONS":
        return None
    settings = container.settings
    key = request.headers.get("x-api-key", "")
    if not secrets.compare_digest(key.encode(), settings.api_access_key.encode()):
        return _error(401, "Неверный или отсутствующий заголовок X-API-Key.")
    length = request.headers.get("content-length", "")
    if request.url.path == "/api/vision/attachments":  # изображение: свой предел, проверяется и при чтении
        if length.isdigit() and int(length) > IMAGE_BYTES:
            return _error(413, f"Изображение больше {IMAGE_BYTES // 1024 // 1024} МБ.")
        return None
    if request.url.path.startswith("/api/files/upload/") and request.method == "PUT":  # часть файла File Hub
        if length.isdigit() and int(length) > MAX_CHUNK_BYTES:
            return _error(413, f"Часть файла больше {MAX_CHUNK_BYTES // 1024 // 1024} МБ.")
        return None
    if length.isdigit() and int(length) > settings.max_audio_bytes + FORM_OVERHEAD:
        return _error(400, f"Файл слишком большой. Максимум {settings.max_audio_mb:g} МБ.")
    return None


def create_app(container: Container) -> FastAPI:
    # Без /docs и /openapi.json: через туннель они были бы видны без ключа.
    app = FastAPI(title="Voice Assistant API", lifespan=_lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.container = container

    @app.middleware("http")
    async def guard_and_log(request: Request, call_next):
        started = time.perf_counter()
        response = _reject(request, container)
        if response is None:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("Необработанная ошибка")
                response = _error(500, "Внутренняя ошибка сервера. Подробности в консоли.")
        if request.url.path not in POLLED_PATHS or response.status_code != 200:
            log.info("%s %s -> %s (%.0f мс) от %s", request.method, request.url.path, response.status_code,
                     (time.perf_counter() - started) * 1000, _client_address(request))
        return response

    # Добавляется последним, значит оборачивает всё: CORS-заголовки есть и у ошибок.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        return _error(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        return _error(400, "Неверный запрос: для /api/voice нужен файл audio, для /api/chat — поле message.")

    # hub — раньше actions: его /api/files/desktop и др. не должны попасть в /api/files/{token}.
    for module in (hub, profile, sync, actions, screen, speech, chat, share, shelf, browse, wake, memory, tasks,
                   automations, integrations, vision, live, search, studio, research, control):
        app.include_router(module.router)
    _mount_client(app)
    return app


class _ClientFiles(StaticFiles):
    """Браузер каждый раз сверяет файлы с сервером: иначе после обновления он показывал бы прежние из кэша."""

    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _mount_client(app: FastAPI) -> None:
    """Веб-клиент из соседней папки. Подключается последним, чтобы не перекрыть API."""
    for folder in CLIENT_FOLDERS:
        client_dir = PROJECT_DIR / folder
        if (client_dir / "index.html").is_file():
            app.mount("/", _ClientFiles(directory=client_dir, html=True), name="client")
            return
    log.warning("Веб-клиент не найден: нет папки %s", " или ".join(CLIENT_FOLDERS))
