"""Раздел «Интеграции»: состояние сервисов, переключатели возможностей, подключение и отключение, MCP-серверы.

Токены, секрет OAuth-клиента и учётные данные MCP не возвращаются никогда. Подключение Google, ввод токена GitHub, список
репозиториев и отметка MCP-инструмента «чтение» (без кнопки) — только из окна на самом ПК (require_local): с телефона и
через туннель этого не сделать. Универсального «вызвать что угодно у сервиса» здесь нет — только перечисленные действия."""

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from assistant.api.deps import Services
from assistant.api.local import is_local, require_local
from assistant.errors import ApiError, ToolError
from assistant.integrations.models import CAPABILITIES, PROVIDERS, has_scopes

router = APIRouter()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectGoogle(Strict):
    permissions: list[str] = Field(default_factory=list, max_length=20)


class ConnectGitHub(Strict):
    token: str = Field(..., min_length=20, max_length=300, repr=False)
    repos: list[str] = Field(default_factory=list, max_length=30)
    allow_classic: bool = False   # классический токен (ghp_…) — только с отдельной отметкой пользователя


class Repos(Strict):
    repos: list[str] = Field(default_factory=list, max_length=30)


class Disconnect(Strict):
    purge_cache: bool = False


class McpTool(Strict):
    name: str = Field(..., max_length=64)
    enabled: bool | None = None
    read: bool | None = None


def _hub(services: Services) -> Any:
    hub = getattr(services, "integrations", None)
    if hub is None:
        raise ApiError(404, "Интеграции выключены на сервере (INTEGRATIONS=0).")
    return hub


def _provider(provider: str) -> str:
    if provider not in PROVIDERS:
        raise ApiError(404, "Нет такого сервиса.")
    return provider


async def _state(services: Services, request: Request) -> dict[str, Any]:
    hub = _hub(services)
    google = services.google_auth
    return {"available": True, "items": await asyncio.to_thread(hub.views), "local": is_local(request),
            "google_configured": bool(google and google.configured), "secure_store": services.secrets.available,
            "usage": await asyncio.to_thread(hub.registry.usage, 1),
            "google_flow": google.status() if google else {"state": "idle"}}


@router.get("/api/integrations")
async def integrations(request: Request, services: Services):
    return await _state(services, request)


@router.get("/api/integrations/{provider}")
async def integration(provider: str, services: Services):
    hub = _hub(services)
    _provider(provider)
    return next(item for item in await asyncio.to_thread(hub.views) if item["id"] == provider)


@router.patch("/api/integrations/{provider}/permissions")
async def permissions(provider: str, body: dict[str, bool], request: Request, services: Services):
    """Переключатели Джарвиса. Включить можно только то, на что сервис уже выдал доступ."""
    hub = _hub(services)
    _provider(provider)
    item = await asyncio.to_thread(hub.registry.get, provider)
    changes = {}
    for name, value in body.items():
        owner, cap = CAPABILITIES.get(name, ("", None))
        if owner != provider or cap is None or not isinstance(value, bool):
            raise ApiError(400, f"Неизвестная возможность: {name[:40]}")
        if value and provider != "mcp" and not has_scopes(cap, item["scopes"]):
            raise ApiError(409, f"Сервис не выдал доступ для «{cap.title}»: подключите его заново с этим доступом.")
        changes[name] = value
    await asyncio.to_thread(services.permissions.update, changes)
    return await _state(services, request)


@router.post("/api/integrations/{provider}/disconnect")
async def disconnect(provider: str, request: Request, services: Services, body: Disconnect | None = None):
    """Новые вызовы прекращаются сразу (статус и метка подключения), кнопки старого подключения не выполнятся."""
    hub = _hub(services)
    _provider(provider)
    if provider == "mcp":
        raise ApiError(400, "MCP-серверы выключаются по одному.")
    if provider == "google":
        outcome = await asyncio.to_thread(services.google_auth.disconnect)
    else:
        outcome = await asyncio.to_thread(hub.github.disconnect) if hub.github else {"revoked": False}
    caps = [cap.permission for cap in PROVIDERS[provider].capabilities]
    await asyncio.to_thread(services.permissions.update, {name: False for name in caps})
    purged = await asyncio.to_thread(hub.registry.purge_cache, provider) if body and body.purge_cache else 0
    outcome.update(purged=purged)
    return {**await _state(services, request), "outcome": outcome}


@router.post("/api/integrations/{provider}/cache/clear")
async def clear_cache(provider: str, request: Request, services: Services):
    hub = _hub(services)
    _provider(provider)
    purged = await asyncio.to_thread(hub.registry.purge_cache, provider)
    return {**await _state(services, request), "outcome": {"purged": purged}}


# ---------- Google ----------

@router.post("/api/integrations/google/connect")
async def connect_google(body: ConnectGoogle, request: Request, services: Services):
    require_local(request)
    _hub(services)
    try:
        started = await asyncio.to_thread(services.google_auth.start, body.permissions)
    except ToolError as exc:
        raise ApiError(409, str(exc)) from exc
    return {"url": started["url"], "expires": started["expires"]}


@router.get("/api/integrations/google/status")
async def google_status(services: Services):
    _hub(services)
    return {"flow": services.google_auth.status(), "item": await asyncio.to_thread(services.integrations.registry.view,
                                                                                   "google")}


@router.post("/api/integrations/google/cancel")
async def google_cancel(request: Request, services: Services):
    require_local(request)
    _hub(services)
    await asyncio.to_thread(services.google_auth.cancel)
    return {"ok": True}


# ---------- GitHub ----------

@router.post("/api/integrations/github/connect")
async def connect_github(body: ConnectGitHub, request: Request, services: Services):
    require_local(request)
    hub = _hub(services)
    try:
        outcome = await asyncio.to_thread(hub.github.connect, body.token, body.repos,
                                          body.allow_classic)
    except ToolError as exc:
        raise ApiError(409, str(exc)) from exc
    return {**await _state(services, request), "outcome": outcome}


@router.patch("/api/integrations/github/repos")
async def github_repos(body: Repos, request: Request, services: Services):
    require_local(request)
    hub = _hub(services)
    try:
        await asyncio.to_thread(hub.github.set_repos, body.repos)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    return await _state(services, request)


# ---------- MCP ----------

def _mcp(services: Services) -> Any:
    hub = _hub(services)
    if hub.mcp is None:
        raise ApiError(404, "MCP выключен.")
    return hub.mcp


@router.get("/api/integrations/mcp/servers")
async def mcp_servers(services: Services):
    return {"servers": await asyncio.to_thread(_mcp(services).views)}


@router.post("/api/integrations/mcp/{server}/{action}")
async def mcp_server(server: str, action: str, services: Services):
    mcp = _mcp(services)
    try:
        if action in ("enable", "disable"):
            await mcp.set_server(server, action == "enable")
            return mcp.view(server)
        if action == "refresh":
            return await mcp.refresh(server)
    except ToolError as exc:
        raise ApiError(409, str(exc)) from exc
    except KeyError as exc:
        raise ApiError(404, "Такого MCP-сервера нет.") from exc
    raise ApiError(404, "Неизвестное действие.")


@router.get("/api/integrations/mcp/{server}/tools")
async def mcp_tools(server: str, services: Services):
    mcp = _mcp(services)
    if server not in mcp.configs:
        raise ApiError(404, "Такого MCP-сервера нет.")
    return await asyncio.to_thread(mcp.view, server)


@router.patch("/api/integrations/mcp/{server}/tools")
async def mcp_tool(server: str, body: McpTool, request: Request, services: Services):
    """Включить инструмент — согласие на его текущую версию. «Чтение» (без кнопки) — только с этого ПК."""
    mcp = _mcp(services)
    if body.read is not None:
        require_local(request)
    try:
        return await asyncio.to_thread(mcp.set_tool, server, body.name, body.enabled, body.read)
    except ToolError as exc:
        raise ApiError(409, str(exc)) from exc
