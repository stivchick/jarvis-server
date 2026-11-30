"""Точка входа сервера: uvicorn main:app. Код — в пакете assistant, карта — в ../CLAUDE.md."""

from assistant import logs
from assistant.api.app import create_app
from assistant.config import get_settings
from assistant.container import build

logs.setup()

settings = get_settings()
container = build(settings)
app = create_app(container)
PORT = settings.port