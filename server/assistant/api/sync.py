"""Состояние для клиентов: синхронизация, чаты, напоминания."""

import asyncio
import time

from fastapi import APIRouter, Request

from assistant.api.deps import Services
from assistant.api.local import is_local
from assistant.errors import ToolError
from assistant.storage.chats import AUTO_CHAT, MAX_CHATS
from assistant.storage.permissions import AUTONOMY, INTEGRATION_PERMISSIONS, TITLES
from assistant.tools import hardware

router = APIRouter()

MAX_UPCOMING = 20  # разных напоминаний
MAX_ALARMS = 60    # вместе с повторами, заведёнными вперёд
MAX_STATE_TASKS = 3


def _upcoming(items: list[dict]) -> list[dict]:
    """Сначала ближайший раз каждого напоминания, оставшееся место — следующим повторам: частая серия не
    должна вытеснить остальные. items идут по времени, номера у всех разные."""
    nearest, repeats, seen = [], [], set()
    for item in items:
        (repeats if item["series"] in seen else nearest).append(item)
        if item["series"]:
            seen.add(item["series"])
    nearest = nearest[:MAX_UPCOMING]
    shown = {item["series"] for item in nearest} - {0}
    repeats = [item for item in repeats if item["series"] in shown][:MAX_ALARMS - len(nearest)]
    return sorted(nearest + repeats, key=lambda item: (item["at"], item["id"]))


@router.get("/health")
async def health(services: Services):
    return {"status": "ok", "model": services.gemini.model, "pc_control": services.pc is not None}


@router.get("/api/state")
def state(request: Request, services: Services, chat: str = ""):
    """Всё, что нужно клиентам для синхронизации, одним запросом."""
    chats = services.chats.all_chats()
    # Служебный чат автоматизации в списке чатов не стоит, но открывается по id из её карточки.
    if chat not in [c["id"] for c in chats] and not (chat.startswith(AUTO_CHAT) and services.chats.exists(chat)):
        chat = services.chats.latest()
    messages = services.chats.messages(chat)
    for message in messages:  # кнопки только для ещё действующих подтверждений и ссылок
        if "confirm" in message:
            message["confirm"] = [c for c in message["confirm"] if services.agent.pending.active(c["id"])]
        if "files" in message:
            message["files"] = [f for f in message["files"] if services.downloads.active(f["id"])]
    # Изображения: только метаданные и статус (доступно, срок истёк, удалено); сами байты — по запросу клиента.
    shown = [i["id"] for m in messages for i in m.get("images", [])]
    if shown and services.vision:
        statuses = services.vision.statuses(shown)
        for message in messages:
            for image in message.get("images", []):
                image["status"] = statuses.get(image["id"], "deleted")
    # Без управления ПК или разрешения «Файлы» имена файлов не отдаются.
    listed = services.pc.shelf.items() if services.pc and services.permissions.allowed("files") else []
    now = time.time()
    reminders = services.reminders.occurrences()
    return {
        "chats": chats, "chat": chat, "max_chats": MAX_CHATS, "messages": messages, "shelf": listed,
        "reminders": {"due": [r for r in reminders if r["at"] <= now],
                      "upcoming": _upcoming([r for r in reminders if r["at"] > now])},
        # Переключатели сервисов — в разделе «Интеграции» (/api/integrations): старые клиенты их не показывают.
        "permissions": {k: v for k, v in services.permissions.get_all().items() if k not in INTEGRATION_PERMISSIONS},
        "permission_titles": {k: v for k, v in TITLES.items() if k not in INTEGRATION_PERMISSIONS},
        # Уровень автономности и подписи уровней (server/AUTONOMY.md); меняется через PUT /api/autonomy.
        "autonomy": services.permissions.autonomy(), "autonomy_levels": AUTONOMY,
        "local": is_local(request), "pc_control": services.pc is not None, "jarvis": services.wake.status,
        "tunnel": services.tunnel.state(), "speech": services.speaker.state(),
        "voice": {"follow_up": services.settings.follow_up_seconds},
        "alerts": services.triggers.alerts(), "system": hardware.quick_status(), "wake": hardware.wake_targets(),
        # Последние задачи этого чата: карточку клиент рисует из того же опроса, без отдельного.
        "tasks": [services.tasks.view(task) for task in services.tasks.store.tasks(chat, MAX_STATE_TASKS)]
        if services.tasks.enabled and chat else [],
        # Автоматизации и уведомления — только счётчики; сами списки — /api/automations и /api/notifications.
        "proactive": services.proactive.summary(),
        # Внешние сервисы — только счётчики (подключено, нужен вход); сами карточки — /api/integrations.
        "integrations": services.integrations.summary() if services.integrations else None,
        # Быстрые кнопки главного экрана (server/INTELLIGENCE.md) — одни на ПК и Android.
        "quick": services.profile.store.quick() if services.profile else [],
        # File Hub (server/FILES.md): есть ли рабочий стол и предел одного файла; старые клиенты поле не читают.
        "file_hub": {"desktop": services.pc.files.desktop is not None, "max_bytes": services.pc.files.max_send}
        if services.pc and services.pc.hub and services.permissions.allowed("files") else None,
        # JARVIS Research & Studio (server/STUDIO.md, server/RESEARCH.md): что доступно; списки — /api/studio.
        "studio": {"enabled": services.studio is not None and services.permissions.allowed("files"),
                   "research": services.tasks.enabled},
        # JARVIS Control (server/COMPUTER.md): что Джарвис делает в окнах, остановка и перехват; кадры — /api/control.
        "computer": services.computer.view() if services.computer else None,
    }


@router.post("/api/chats")
def new_chat(services: Services):
    return {"id": services.conversation.new_chat()}


@router.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: str, services: Services):
    services.chats.delete(chat_id)
    if services.searches:
        services.searches.delete_chat(chat_id)  # результаты поиска удалённого чата не остаются
    if services.vision:
        services.vision.sweep()  # файлы изображений удалённого чата — сразу, не дожидаясь очистки по таймеру
    return {"ok": True}


@router.get("/api/reminders")
async def reminders(services: Services):
    return {"due": await asyncio.to_thread(services.reminders.due_reminders)}


@router.post("/api/reminders/{reminder_id}/done")
async def reminder_done(reminder_id: int, services: Services):
    await asyncio.to_thread(services.reminders.complete, reminder_id)  # уже закрытое — не ошибка
    return {"ok": True}


@router.post("/api/reminders/{reminder_id}/cancel")
async def reminder_cancel(reminder_id: int, services: Services):
    try:
        await asyncio.to_thread(services.reminders.cancel_reminder, reminder_id)
    except ToolError:
        pass  # уже снято с другого устройства
    return {"ok": True}
