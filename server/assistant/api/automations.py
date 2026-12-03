"""Автоматизации, их запуски, уведомления и общие настройки проактивности. Один API для ПК и телефона.

Клиент присылает только поля конфигурации (те же, что у инструмента модели) и выбор действия. Статусы, бюджеты,
отметки Trust, ключи срабатываний и согласие решает сервер. Создание и изменение — в два шага: без confirm сервер
возвращает предпросмотр (что, когда, расход, права) и ничего не сохраняет; с confirm=true и той же конфигурацией —
сохраняет: пользователь видел и подтвердил всё существенное."""

import asyncio
import re
import time
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from assistant.api.deps import Services
from assistant.core.proactive import Proactive, quiet, run_view
from assistant.errors import ApiError, ToolError
from assistant.storage.automations import DEFAULT_SETTINGS
from assistant.storage.notifications import CATEGORIES
from assistant.tools import automations as config_module

router = APIRouter()

CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


class AutomationBody(BaseModel):
    """Плоские поля конфигурации — как у create_automation. Лишние поля — отказ (опечатка не должна молча пропасть)."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field("", max_length=200)
    request: str = Field("", max_length=1000)
    kind: Literal["task", "monitor", "digest"] = "task"
    goal: str = Field("", max_length=1000)
    when: str = Field("", max_length=40)
    in_minutes: float | None = None
    every: str = Field("", max_length=20)
    at: str = Field("", max_length=10)
    days: list[str] = Field(default_factory=list, max_length=7)
    hours: float | None = None
    day: int | None = None
    event: str = Field("", max_length=20)
    target: str = Field("", max_length=40)
    source: Literal["page", "search", "gmail", "github", "drive", "calendar"] = "page"
    url: str = Field("", max_length=600)
    query: str = Field("", max_length=300)
    news: bool = True
    mode: str = Field("change", max_length=10)
    anchor: str = Field("", max_length=100)
    value: float | None = None
    unit: str = Field("", max_length=10)
    initial: bool = True
    repo: str = Field("", max_length=200)
    watch: str = Field("", max_length=10)
    ref: str = Field("", max_length=200)
    file: str = Field("", max_length=300)
    span: str = Field("", max_length=10)
    parts: list[str] = Field(default_factory=list, max_length=5)
    city: str = Field("", max_length=100)
    until: str = Field("", max_length=20)
    tz: str = Field("local", max_length=40)
    misfire: Literal["skip", "grace", "latest"] = "grace"
    only_changes: bool = False
    confirm: bool = False                          # false — только предпросмотр
    request_id: str = Field("", max_length=80)     # повтор после сетевой ошибки не создаст вторую
    version: int | None = None                     # для изменения: защита от потерянного обновления

    def raw(self) -> dict[str, Any]:
        return self.model_dump(exclude={"confirm", "request_id", "version"}, exclude_none=True)


class RunBody(BaseModel):
    request_id: str = Field("", max_length=80)


class ReadAll(BaseModel):
    upto: int = 0


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    quiet_from: str | None = None
    quiet_to: str | None = None
    sound: Literal["off", "beep", "voice"] | None = None
    suggestions: bool | None = None
    muted: list[str] | None = None


def _proactive(services: Services) -> Proactive:
    if not services.proactive.available:
        raise ApiError(400, "Автоматизации выключены в настройках сервера (PROACTIVE=0).")
    return services.proactive


async def _call(function, *args, **kwargs):
    try:
        return await asyncio.to_thread(function, *args, **kwargs)
    except ToolError as exc:
        raise ApiError(409, str(exc)) from exc


async def _found(proactive: Proactive, automation_id: str) -> dict[str, Any]:
    automation = await asyncio.to_thread(proactive.store.get, automation_id)
    if automation is None:
        raise ApiError(404, "Автоматизация не найдена.")
    return automation


def _preview(proactive: Proactive, body: AutomationBody) -> dict[str, Any]:
    try:
        config = config_module.normalize(body.raw(), proactive.clock())
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    return {"preview": {"title": config["title"], "items": config_module.preview(config, proactive.limits()),
                        "first_at": config_module.first_run(config, proactive.clock())}}


@router.get("/api/automations")
async def automations(services: Services):
    proactive = _proactive(services)
    found = await asyncio.to_thread(proactive.store.all)
    views = await asyncio.to_thread(lambda: [proactive.view(a) for a in found])
    return {"automations": views, "enabled": await asyncio.to_thread(proactive.enabled),
            "usage": await asyncio.to_thread(proactive.usage)}


@router.post("/api/automations")
async def create(body: AutomationBody, services: Services):
    proactive = _proactive(services)
    if not body.confirm:
        return _preview(proactive, body)
    try:
        automation, fresh = await asyncio.to_thread(proactive.create, body.raw(), "form", body.request_id)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    return {"automation": await asyncio.to_thread(proactive.view, automation), "created": fresh}


@router.get("/api/automations/{automation_id}")
async def automation(automation_id: str, services: Services):
    proactive = _proactive(services)
    found = await _found(proactive, automation_id)
    return await asyncio.to_thread(proactive.view, found, 10)


@router.patch("/api/automations/{automation_id}")
async def change(automation_id: str, body: AutomationBody, services: Services):
    """Новая версия = новое согласие: сначала предпросмотр, потом confirm с той же version."""
    proactive = _proactive(services)
    await _found(proactive, automation_id)
    if body.version is None:
        raise ApiError(400, "Нужна version — номер версии, которую видел клиент.")
    if not body.confirm:
        return _preview(proactive, body)
    changed = await _call(proactive.edit, automation_id, body.version, body.raw(), "form")
    return {"automation": await asyncio.to_thread(proactive.view, changed)}


@router.delete("/api/automations/{automation_id}")
async def delete(automation_id: str, services: Services, version: int | None = None):
    proactive = _proactive(services)
    await _found(proactive, automation_id)
    try:
        await proactive.delete(automation_id, version)
    except ToolError as exc:
        raise ApiError(409, str(exc)) from exc
    return {"ok": True}


@router.post("/api/automations/{automation_id}/{action}")
async def control(automation_id: str, action: Literal["pause", "resume", "run"], services: Services,
                  body: RunBody | None = None):
    proactive = _proactive(services)
    await _found(proactive, automation_id)
    if action == "run":
        try:
            run = await proactive.run_now(automation_id, body.request_id if body else "")
        except ToolError as exc:
            raise ApiError(409, str(exc)) from exc
        found = await _found(proactive, automation_id)
        return {"run": run, "automation": await asyncio.to_thread(proactive.view, found)}
    changed = await _call(proactive.pause if action == "pause" else proactive.resume, automation_id)
    return {"automation": await asyncio.to_thread(proactive.view, changed)}


@router.get("/api/automations/{automation_id}/runs")
async def runs(automation_id: str, services: Services, before: float = 0, limit: int = 20):
    proactive = _proactive(services)
    await _found(proactive, automation_id)
    found = await asyncio.to_thread(proactive.store.runs, automation_id, max(0.0, before), limit)
    return {"runs": [run_view(run) for run in found]}


@router.post("/api/automation-runs/{run_id}/cancel")
async def cancel_run(run_id: str, services: Services):
    proactive = _proactive(services)
    try:
        return {"run": await proactive.cancel_run(run_id)}
    except ToolError as exc:
        raise ApiError(409, str(exc)) from exc


# ---------- уведомления ----------

@router.get("/api/notifications")
async def notifications(services: Services, after: int = 0, before: int = 0, limit: int = 50):
    """after — догнать пропущенное после курсора (по возрастанию); before — листать старые; без них — последние."""
    store = services.proactive.notifications
    items = await asyncio.to_thread(store.page, max(0, after), max(0, before), limit)
    items = await asyncio.to_thread(services.proactive.mark_stale, items)
    unread, latest = await asyncio.to_thread(store.counts)
    settings = await asyncio.to_thread(services.proactive.store.settings)
    # quiet — сейчас тихие часы (по часам ПК): телефон показывает новое без звука.
    return {"items": items, "unread": unread, "latest": latest, "categories": CATEGORIES,
            "quiet": quiet(settings, time.time())}


@router.post("/api/notifications/read-all")
async def read_all(services: Services, body: ReadAll | None = None):
    changed = await asyncio.to_thread(services.proactive.notifications.read_all, body.upto if body else 0)
    unread, latest = await asyncio.to_thread(services.proactive.notifications.counts)
    return {"ok": True, "changed": changed, "unread": unread, "latest": latest}


@router.post("/api/notifications/{number}/read")
async def read(number: int, services: Services):
    if not await asyncio.to_thread(services.proactive.notifications.read, number):
        raise ApiError(404, "Уведомление не найдено.")
    unread, latest = await asyncio.to_thread(services.proactive.notifications.counts)
    return {"ok": True, "unread": unread, "latest": latest}


@router.post("/api/notifications/{number}/{choice}")
async def decide(number: int, choice: Literal["accept", "dismiss"], services: Services):
    """Предложение: принять (только безопасное — пауза) или отклонить; второй раз оно не появится на этой неделе."""
    proactive = _proactive(services)
    if choice == "dismiss":
        await asyncio.to_thread(proactive.notifications.close_action, number)
        return {"ok": True}
    try:
        return await proactive.accept(number)
    except ToolError as exc:
        raise ApiError(409, str(exc)) from exc


# ---------- общий режим ----------

@router.get("/api/proactive")
async def settings(services: Services):
    proactive = services.proactive
    return {"available": proactive.available, "settings": await asyncio.to_thread(proactive.store.settings),
            "usage": await asyncio.to_thread(proactive.usage), "categories": CATEGORIES}


@router.patch("/api/proactive")
async def change_settings(body: SettingsBody, services: Services):
    """Пользователь сам (из окна или телефона): в том числе включить автоматизации снова — модели это недоступно."""
    proactive = _proactive(services)
    changes = body.model_dump(exclude_none=True)
    for key in ("quiet_from", "quiet_to"):
        if key in changes and changes[key] and not CLOCK.fullmatch(changes[key]):
            raise ApiError(400, "Тихие часы — в виде ЧЧ:ММ (или пусто — выключены).")
    if "muted" in changes:
        changes["muted"] = sorted({item for item in changes["muted"] if item in CATEGORIES})
    saved = await asyncio.to_thread(proactive.store.save_settings,
                                    {k: v for k, v in changes.items() if k in DEFAULT_SETTINGS})
    return {"settings": saved, "usage": await asyncio.to_thread(proactive.usage)}
