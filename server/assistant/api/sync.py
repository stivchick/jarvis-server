"""Состояние для клиентов: синхронизация, чаты, напоминания."""

import asyncio
import time

from fastapi import APIRouter

from assistant.api.deps import Services
from assistant.errors import ToolError
from assistant.storage.permissions import TITLES
from assistant.tools import hardware

router = APIRouter()

MAX_UPCOMING = 20


@router.get("/health")
async def health(services: Services):
    return {"status": "ok", "model": services.gemini.model, "pc_control": services.pc is not None}


@router.get("/api/state")
def state(services: Services, chat: str = ""):
    """Всё, что нужно клиентам для синхронизации, одним запросом."""
    chats = services.chats.all_chats()
    if chat not in [c["id"] for c in chats]:
        chat = services.chats.latest()
    messages = services.chats.messages(chat)
    for message in messages:  # кнопки только для ещё действующих подтверждений и ссылок
        if "confirm" in message:
            message["confirm"] = [c for c in message["confirm"] if services.agent.pending.active(c["id"])]
        if "files" in message:
            message["files"] = [f for f in message["files"] if services.downloads.active(f["id"])]
    now = time.time()
    reminders = services.reminders.list_reminders()
    return {
        "chats": chats, "chat": chat, "messages": messages,
        "reminders": {"due": [r for r in reminders if r["at"] <= now],
                      "upcoming": [r for r in reminders if r["at"] > now][:MAX_UPCOMING]},
        "permissions": services.permissions.get_all(), "permission_titles": TITLES,
        "pc_control": services.pc is not None, "jarvis": services.wake.status,
        "tunnel": services.tunnel.state(), "speech": services.speaker.state(),
        "system": hardware.quick_status(), "wake": hardware.wake_targets(),
    }


@router.post("/api/chats")
def new_chat(services: Services):
    return {"id": services.chats.ensure()}


@router.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: str, services: Services):
    services.chats.delete(chat_id)
    return {"ok": True}


@router.get("/api/reminders")
async def reminders(services: Services):
    return {"due": await asyncio.to_thread(services.reminders.due_reminders)}


@router.post("/api/reminders/{reminder_id}/done")
async def reminder_done(reminder_id: int, services: Services):
    try:
        await asyncio.to_thread(services.reminders.cancel_reminder, reminder_id)
    except ToolError:
        pass  # уже закрыто с другого устройства
    return {"ok": True}
