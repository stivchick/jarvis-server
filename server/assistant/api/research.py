"""JARVIS Research (server/RESEARCH.md): запуск по кнопке «Глубокое исследование», ход, продолжение. Исследование —
обычная задача (core/tasks.py): пауза, продолжение и отмена — те же /api/tasks/{id}/…."""

import asyncio
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from assistant.api.chat import check_session
from assistant.api.deps import Services
from assistant.api.tasks import _runtime, _task
from assistant.core.tasks import GOAL_CHARS
from assistant.errors import ApiError
from assistant.storage.tasks import TaskError

router = APIRouter()

Depth = Literal["quick", "detailed", "deep"]
Output = Literal["", "pptx", "docx", "pdf", "xlsx", "md"]
Style = Literal["", "light", "dark", "academic", "business", "tech", "jarvis"]


class ResearchRequest(BaseModel):
    topic: str
    depth: Depth = "detailed"
    output: Output = ""
    style: Style = ""
    session_id: str = ""


class ContinueRequest(BaseModel):
    question: str
    depth: Depth = "quick"
    output: Output = ""


def _topic(text: str) -> str:
    text = " ".join(text.split())
    if not text or len(text) > GOAL_CHARS:
        raise ApiError(400, f"Тема — от 1 до {GOAL_CHARS} символов.")
    return text


@router.post("/api/research")
async def start(body: ResearchRequest, services: Services):
    """Кнопка «Глубокое исследование»: слова пользователя — тема; задача идёт в фоне, отчёт придёт в чат."""
    runtime = _runtime(services)
    topic = _topic(body.topic)
    chat = check_session(body.session_id) or services.conversation.new_chat()
    try:
        task = await asyncio.to_thread(runtime.create_research, chat, topic, body.depth, body.output, body.style)
    except TaskError as exc:
        raise ApiError(409, str(exc)) from exc
    return {"chat": chat, "task": runtime.view(task, 0)}


@router.get("/api/research/{task_id}")
async def research(task_id: str, services: Services, after: int = 0):
    runtime = _runtime(services)
    task = await _task(runtime, task_id)
    if not task["state"].get("research"):
        raise ApiError(404, "Это не исследование.")
    return await asyncio.to_thread(runtime.view, task, max(0, after))


@router.post("/api/research/{task_id}/continue")
async def more(task_id: str, body: ContinueRequest, services: Services):
    """Продолжить исследование новым вопросом: изученные источники и заметки переходят, бюджет — новый."""
    runtime = _runtime(services)
    task = await _task(runtime, task_id)
    previous = task["state"].get("research")
    if not previous:
        raise ApiError(404, "Это не исследование.")
    if task["status"] not in ("completed", "partial", "failed", "cancelled"):
        raise ApiError(409, "Исследование ещё идёт: дождитесь итога или остановите его.")
    question = _topic(body.question)
    request = f"Продолжи исследование «{task['state']['title']}»: {question}"
    try:
        found = await asyncio.to_thread(runtime.create_research, task["chat_id"], question, body.depth, body.output,
                                        "", request, previous)
    except TaskError as exc:
        raise ApiError(409, str(exc)) from exc
    return {"chat": task["chat_id"], "task": runtime.view(found, 0)}
