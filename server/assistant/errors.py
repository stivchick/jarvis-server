"""Ошибки, текст которых предназначен пользователю."""

from starlette.exceptions import HTTPException


class ToolError(Exception):
    """Инструмент отказал; текст уходит модели и пользователю."""


class ApiError(HTTPException):
    """Ответ клиенту с кодом и текстом по API_CONTRACT.md."""
