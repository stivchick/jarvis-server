"""Доступ обработчиков к частям приложения."""

from typing import Annotated

from fastapi import Depends, Request

from assistant.container import Container


async def _container(request: Request) -> Container:
    return request.app.state.container


Services = Annotated[Container, Depends(_container)]
