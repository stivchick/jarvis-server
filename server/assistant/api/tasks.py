"""Сложные задачи: запуск, ход, пауза, продолжение, отмена, ответ на вопрос. Клиент не передаёт ни инструментов,
ни статусов, ни разрешений: только слова пользователя и выбор действия."""

import asyncio
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from assistant.api.chat import MAX_MESSAGE_CHARS, check_session
from assistant.api.deps import Services
from assistant.core.tasks import INPUT_CHARS, TaskRuntime
from assistant.errors import ApiError
from assistant.storage.tasks import TaskError

router = APIRouter()

MAX_LIST = 30
MAX_EVENTS_PAGE = 50


class TaskRequest(BaseModel):
    message: str
    session_id: str = ""


class TaskInput(BaseModel):
    text: str
    question: int | None = None  # номер вопроса из карточки (question_id): ответ на прежний не примется


def _runtime(services: Services) -> TaskRuntime:
    if not services.tasks.enabled:
        raise ApiError(400, "Сложные задачи выключены в настройках сервера (TASKS=0).")
    return services.tasks


async def _task(runtime: TaskRuntime, task_id: str) -> dict:
    task = await asyncio.to_thread(runtime.store.get, task_id)
    if task is None:
        raise ApiError(404, "Задача не найдена.")
    return task


@router.post("/api/tasks")
async def start(body: TaskRequest, services: Services):
    """Явный запуск: то же, что сообщение «Задача: …» в чате. Без session_id — в новом чате."""
    runtime = _runtime(services)
    message = body.message.strip()
    if not message or len(message) > MAX_MESSAGE_CHARS:
        raise ApiError(400, "Сообщение должно быть от 1 до 4000 символов.")
    chat = check_session(body.session_id) or services.conversation.new_chat()
    answer = await services.conversation.answer(f"Задача: {message}", chat)
    if not answer.get("task_id"):
        raise ApiError(409, answer["reply_text"])
    task = await _task(runtime, answer["task_id"])
    return {"chat": chat, "reply_text": answer["reply_text"], "task": runtime.view(task, 0)}


@router.get("/api/tasks")
async def tasks(services: Services, chat: str = "", limit: int = 20):
    runtime = _runtime(services)
    found = await asyncio.to_thread(runtime.store.tasks, check_session(chat), max(1, min(limit, MAX_LIST)))
    return {"tasks": [runtime.view(task) for task in found]}


@router.get("/api/tasks/{task_id}")
async def task(task_id: str, services: Services, after: int = 0):
    """after — номер последнего полученного события: приходят только новые, не больше 50 за раз."""
    runtime = _runtime(services)
    found = await _task(runtime, task_id)
    return await asyncio.to_thread(runtime.view, found, max(0, after))


@router.post("/api/tasks/{task_id}/input")
async def answer(task_id: str, body: TaskInput, services: Services):
    runtime = _runtime(services)
    await _task(runtime, task_id)
    if len(body.text) > INPUT_CHARS:
        raise ApiError(400, f"Ответ длиннее {INPUT_CHARS} символов.")
    try:
        changed = await runtime.answer(task_id, body.text, body.question)
    except TaskError as exc:
        raise ApiError(409, str(exc)) from exc
    return runtime.view(changed)


# После /input: иначе этот маршрут перехватил бы его и отказал по action.
@router.post("/api/tasks/{task_id}/{action}")
async def control(task_id: str, action: Literal["pause", "resume", "cancel"], services: Services):
    runtime = _runtime(services)
    await _task(runtime, task_id)
    try:
        changed = await runtime.control(task_id, action)
    except TaskError as exc:
        raise ApiError(409, str(exc)) from exc
    return runtime.view(changed)
