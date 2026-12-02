"""Диалог: общая история и один набор инструментов для голоса и текста."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from google.genai import types

from assistant.core import journal, share
from assistant.core.agent import Agent
from assistant.core.context import ContextBuilder, Window
from assistant.core.policy import Trust
from assistant.core.tasks import TaskRuntime
from assistant.services.gemini import GeminiClient
from assistant.storage.chats import FOREIGN, ChatStore


class _ChatLocks:
    """Запросы к одному чату идут по очереди: иначе параллельный стёр бы отметку о чужом тексте."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}

    def active(self) -> list[str]:
        return list(self._locks)

    @asynccontextmanager
    async def hold(self, chat_id: str) -> AsyncIterator[None]:
        lock, users = self._locks.get(chat_id) or (asyncio.Lock(), 0)
        self._locks[chat_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            _, users = self._locks[chat_id]
            if users == 1:
                del self._locks[chat_id]
            else:
                self._locks[chat_id] = (lock, users - 1)


class Conversation:
    def __init__(self, agent: Agent, gemini: GeminiClient, chats: ChatStore, context: ContextBuilder,
                 system_prompt: str, history_limit: int, history_chars: int,
                 tasks: TaskRuntime | None = None) -> None:
        self.agent = agent
        self.tasks = tasks
        self._gemini = gemini
        self._chats = chats
        self._context = context
        self._system_prompt = system_prompt
        self._history_limit = history_limit
        self._history_chars = history_chars
        self._locks = _ChatLocks()

    def hold(self, chat_id: str):
        """Очередь чата: задача ждёт, пока сохранится ответ, который её завёл."""
        return self._locks.hold(chat_id)

    def new_chat(self) -> str:
        """Для клиентов, которые заводят чат заранее: пустой переиспользуется, чтобы пустышки не вытесняли старые."""
        return self._chats.blank(self._locks.active()) or self._chats.ensure()

    async def answer(self, text: str, session_id: str) -> dict[str, Any]:
        """Без session_id ничего не сохраняется."""
        info: dict[str, Any] = {}
        if not session_id:  # память читается, но ничего не сохраняется; задачи живут только в чате
            trust = Trust()
            reply, waiting = await self._run(await self._context.build(None, text, trust), trust, "")
        else:
            async with self._locks.hold(session_id):
                reply, waiting = await self._answer_in_chat(text, session_id, info)
        result: dict[str, Any] = {"transcript": text, "reply_text": reply, "reply_audio_base64": None}
        if waiting:
            result["confirm"] = waiting
        if info.get("task") and self.tasks:  # необязательные поля: старые клиенты их не читают
            task = await asyncio.to_thread(self.tasks.store.get, info["task"])
            if task:
                result.update(task_id=task["id"], task_status=task["status"])
        return result

    async def answer_shared(self, action: str, text: str, session_id: str, may_browse: Callable[[], bool]) -> str:
        """Пересказ или перевод присланного. В чате не появляется ни одной реплики от имени пользователя."""
        if not session_id:
            return await share.process(action, text, self._gemini.generate, may_browse)
        async with self._locks.hold(session_id):
            # Отметка о чужом тексте ставится ДО чтения и сохраняется сразу.
            trust = await asyncio.to_thread(self._open, session_id)
            trust.tainted = True
            await asyncio.to_thread(self._chats.set_trust, session_id, trust.dump())
            reply = await share.process(action, text, self._gemini.generate, may_browse)
            await asyncio.to_thread(self._chats.add, session_id, "note", reply, {FOREIGN: True})
        return reply

    async def _answer_in_chat(self, text: str, chat_id: str,
                              info: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
        if self.tasks:  # «Задача: …», «отмени задачу», ответ на вопрос задачи — без Gemini
            routed = await self.tasks.route(text, chat_id)
            if routed:
                reply, info["task"] = routed
                await asyncio.to_thread(self._direct, chat_id, text, reply)
                return reply, []
        existed, window, trust = await asyncio.to_thread(self._read, chat_id)
        if existed:
            await self._context.compact(chat_id, window, trust)
        actions: list[journal.Entry] = []
        shown: list[str] = []
        results: list[dict[str, Any]] = []
        if existed:
            try:
                contents = await self._context.build(window, text, trust)
                reply, waiting = await self._run(contents, trust, chat_id, actions, shown, results, info)
            finally:  # отметки о чужом тексте переживают перезапуск вместе с историей
                await asyncio.to_thread(self._chats.set_trust, chat_id, trust.dump())
            # Чат, удалённый за время ответа, не воскресает: add() в него ничего не пишет.
            await asyncio.to_thread(self._save, chat_id, text, reply, waiting, actions, shown, results)
            return reply, waiting
        # Новый чат появляется только с первым ответом: после ошибки пустышки не остаётся.
        with self._chats.pending(chat_id):
            answered = False
            try:
                contents = await self._context.build(window, text, trust)
                reply, waiting = await self._run(contents, trust, chat_id, actions, shown, results, info)
                answered = True
            finally:
                if not answered:
                    await asyncio.to_thread(self._keep_marks, chat_id, trust)
            await asyncio.to_thread(self._create, chat_id, trust, text, reply, waiting, actions, shown, results)
        return reply, waiting

    async def _run(self, contents: list[types.Content], trust: Trust, chat_id: str,
                   actions: list[journal.Entry] | None = None, shown: list[str] | None = None,
                   results: list[dict[str, Any]] | None = None, info: dict[str, Any] | None = None):
        return await self.agent.run(self._gemini.generate, contents, self._system_prompt, trust, chat_id, actions,
                                    shown, results=results, info=info)

    def _read(self, chat_id: str) -> tuple[bool, Window, Trust]:
        """Есть ли чат, его история, сводка и результаты, отметки. Ничего не создаёт."""
        window = self._context.read(chat_id, self._history_limit, self._history_chars)
        return self._chats.exists(chat_id), window, Trust.load(self._chats.get_trust(chat_id))

    def _open(self, chat_id: str) -> Trust:
        self._chats.ensure(chat_id)
        return Trust.load(self._chats.get_trust(chat_id))

    def _create(self, chat_id: str, trust: Trust, text: str, reply: str, waiting: list[dict[str, str]],
                actions: list[journal.Entry], shown: list[str], results: list[dict[str, Any]]) -> None:
        self._chats.ensure(chat_id)
        self._chats.set_trust(chat_id, trust.dump())
        self._save(chat_id, text, reply, waiting, actions, shown, results)
        self._chats.release(chat_id)

    def _direct(self, chat_id: str, text: str, reply: str) -> None:
        """Ответ без модели (управление задачей): чат при необходимости создаётся, как с первым ответом."""
        self._chats.ensure(chat_id)
        self._chats.add(chat_id, "user", text)
        self._chats.add(chat_id, "assistant", reply)

    def _keep_marks(self, chat_id: str, trust: Trust) -> None:
        """Ответа нет, но чужой текст или личные данные уже побывали в разговоре: отметки не теряются."""
        if trust.tainted or trust.private or trust.found or trust.personal:
            self._chats.ensure(chat_id)
            self._chats.set_trust(chat_id, trust.dump())

    def _save(self, chat_id: str, text: str, reply: str, waiting: list[dict[str, str]],
              actions: list[journal.Entry], shown: list[str], results: list[dict[str, Any]]) -> None:
        extra: dict[str, Any] = {"confirm": waiting} if waiting else {}
        if actions:
            extra["actions"] = actions
        self._chats.add(chat_id, "user", text)
        self._chats.add(chat_id, "assistant", reply, extra)
        for note in shown:  # обычный note: в контекст модели его текст не попадает никогда
            self._chats.add(chat_id, "note", note)
        self._context.save_results(chat_id, results)

    async def voice_command(self, wav: bytes) -> str:
        """Команда с микрофона ПК попадает в последний активный чат."""
        heard = await self._gemini.transcribe(wav, "audio/wav")
        if not heard:
            return "Не расслышал команду."
        chat_id = await asyncio.to_thread(self._chats.latest) or uuid.uuid4().hex
        result = await self.answer(heard, chat_id)
        return result["reply_text"] + (" Нужно подтверждение на экране." if result.get("confirm") else "")

    async def confirm(self, key: str, approve: bool) -> dict[str, Any]:
        actions: list[journal.Entry] = []
        outcome: dict[str, Any] = {}
        reply, files, chat = await self.agent.confirm(key, approve, actions, outcome)
        if chat:
            extra: dict[str, Any] = {"files": files} if files else {}
            if actions:
                extra["actions"] = actions
            if outcome.get("task"):
                extra["task"] = outcome["task"]
            await asyncio.to_thread(self._chats.add, chat, "note", reply, extra)
        result: dict[str, Any] = {"reply_text": reply, "files": files}
        if outcome.get("task") and self.tasks:  # итог кнопки — результат действия задачи, и задача идёт дальше
            await self.tasks.confirmed({**outcome, "key_id": key}, reply)
            result["task_id"] = outcome["task"]
        return result
