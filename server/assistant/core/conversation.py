"""Диалог: общая история и один набор инструментов для голоса и текста."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from google.genai import types

from assistant.core.agent import Agent
from assistant.core.policy import Trust
from assistant.services.gemini import GeminiClient
from assistant.storage.chats import ChatStore


class _ChatLocks:
    """Запросы к одному чату идут по очереди: иначе параллельный стёр бы отметку о чужом тексте."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}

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


def _content(role: str, text: str) -> types.Content:
    return types.Content(role="user" if role == "user" else "model", parts=[types.Part.from_text(text=text)])


class Conversation:
    def __init__(self, agent: Agent, gemini: GeminiClient, chats: ChatStore, system_prompt: str,
                 history_limit: int) -> None:
        self.agent = agent
        self._gemini = gemini
        self._chats = chats
        self._system_prompt = system_prompt
        self._history_limit = history_limit
        self._locks = _ChatLocks()

    async def answer(self, text: str, session_id: str) -> dict[str, Any]:
        """Без session_id ничего не сохраняется."""
        if not session_id:
            reply, waiting = await self._run([_content("user", text)], Trust(), "")
        else:
            async with self._locks.hold(session_id):
                reply, waiting = await self._answer_in_chat(text, session_id)
        result: dict[str, Any] = {"transcript": text, "reply_text": reply, "reply_audio_base64": None}
        if waiting:
            result["confirm"] = waiting
        return result

    async def _answer_in_chat(self, text: str, chat_id: str) -> tuple[str, list[dict[str, str]]]:
        history, trust = await asyncio.to_thread(self._open, chat_id)
        contents = [*(_content(role, t) for role, t in history), _content("user", text)]
        try:
            reply, waiting = await self._run(contents, trust, chat_id)
        finally:  # отметки о чужом тексте переживают перезапуск вместе с историей
            await asyncio.to_thread(self._chats.set_trust, chat_id, trust.dump())
        await asyncio.to_thread(self._save, chat_id, text, reply, waiting)
        return reply, waiting

    async def _run(self, contents: list[types.Content], trust: Trust, chat_id: str):
        return await self.agent.run(self._gemini.generate, contents, self._system_prompt, trust, chat_id)

    def _open(self, chat_id: str) -> tuple[list[tuple[str, str]], Trust]:
        self._chats.ensure(chat_id)
        return self._chats.history(chat_id, self._history_limit), Trust.load(self._chats.get_trust(chat_id))

    def _save(self, chat_id: str, text: str, reply: str, waiting: list[dict[str, str]]) -> None:
        self._chats.add(chat_id, "user", text)
        self._chats.add(chat_id, "assistant", reply, {"confirm": waiting} if waiting else None)

    async def voice_command(self, wav: bytes) -> str:
        """Команда с микрофона ПК попадает в последний активный чат."""
        heard = await self._gemini.transcribe(wav, "audio/wav")
        if not heard:
            return "Не расслышал команду."
        chat_id = await asyncio.to_thread(lambda: self._chats.latest() or self._chats.ensure())
        result = await self.answer(heard, chat_id)
        return result["reply_text"] + (" Нужно подтверждение на экране." if result.get("confirm") else "")

    async def confirm(self, key: str, approve: bool) -> dict[str, Any]:
        reply, files, chat = await self.agent.confirm(key, approve)
        if chat:
            await asyncio.to_thread(self._chats.add, chat, "note", reply, {"files": files} if files else None)
        return {"reply_text": reply, "files": files}
