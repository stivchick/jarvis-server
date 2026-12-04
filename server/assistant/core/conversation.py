"""Диалог: общая история и один набор инструментов для голоса и текста."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from google.genai import types

from assistant.core import journal, share
from assistant.core.agent import Agent
from assistant.core.context import ContextBuilder, Window
from assistant.core.policy import Trust
from assistant.core.tasks import TaskRuntime
from assistant.core.tool import current_images, current_mode
from assistant.errors import ToolError
from assistant.services.gemini import GeminiClient
from assistant.storage.chats import FOREIGN, ChatStore
from assistant.storage.permissions import Permissions
from assistant.vision import context as visual
from assistant.vision.store import VisionStore

log = logging.getLogger(__name__)

Visual = tuple[list[types.Part], str, list[str], list[dict[str, Any]]]  # части, подпись, отправленные id, прикреплённые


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
                 tasks: TaskRuntime | None = None, vision: VisionStore | None = None,
                 permissions: Permissions | None = None) -> None:
        self.agent = agent
        self.vision = vision
        # Итог кнопки — в идущий разговор Live (LiveManager.confirmed); задаёт container.
        self.after_confirm: Callable[[str, bool, str], Awaitable[None]] | None = None
        self._permissions = permissions
        self.tasks = tasks
        self.computer: Any = None  # JARVIS Control (core/computer.py): «Остановись» во время действий в окнах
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

    async def answer(self, text: str, session_id: str, images: list[str] | None = None) -> dict[str, Any]:
        """Без session_id ничего не сохраняется. images — id загруженных черновиков вложений этого чата (по порядку)."""
        info: dict[str, Any] = {"images_in": list(images or [])}
        if images and not session_id:
            raise ToolError("Изображения отправляются только в чат.")
        if not session_id:  # память читается, но ничего не сохраняется; задачи живут только в чате
            trust = Trust()
            reply, waiting = await self._run(await self._context.build(None, text, trust), trust, "", info=info)
        else:
            async with self._locks.hold(session_id):
                reply, waiting = await self._answer_in_chat(text, session_id, info)
        result: dict[str, Any] = {"transcript": text, "reply_text": reply, "reply_audio_base64": None}
        if waiting:
            result["confirm"] = waiting
        if info.get("attached"):
            result["images"] = info["attached"]
        if info.get("images"):
            result["reply_images"] = info["images"]
        if info.get("search"):  # карточки результатов поиска (server/AUTONOMY.md)
            result["search"] = info["search"]
        if info.get("files"):  # карточки файлов на телефон (server/FILES.md), как после кнопки
            result["files"] = info["files"]
        if info.get("studio"):  # карточки созданных материалов (server/STUDIO.md)
            result["studio"] = info["studio"]
        if info.get("open_on_phone"):  # «открой на телефоне»: клиент телефона открывает адрес сам
            result["open_on_phone"] = info["open_on_phone"]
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
        try:
            return await self._answer_inner(text, chat_id, info)
        finally:  # и при CancelledError: отмена запроса не оставляет файлов
            await asyncio.shield(asyncio.to_thread(self._cleanup, info))

    async def _answer_inner(self, text: str, chat_id: str,
                            info: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
        if self.computer is not None:  # «Остановись», пока Джарвис действует в окнах, — сразу, без Gemini
            stopped = await asyncio.to_thread(self.computer.route, text)
            if stopped:
                await asyncio.to_thread(self._direct, chat_id, text, stopped)
                return stopped, []
        if self.tasks and not info["images_in"]:  # «Задача: …», «отмени задачу», ответ на вопрос задачи — без Gemini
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
                visual_parts = await self._visual(chat_id, text, info, trust)
                contents = await self._context.build(window, text, trust, images=visual_parts[0],
                                                     image_note=visual_parts[1])
                reply, waiting = await self._run(contents, trust, chat_id, actions, shown, results, info)
            finally:  # отметки о чужом тексте переживают перезапуск вместе с историей
                await asyncio.to_thread(self._chats.set_trust, chat_id, trust.dump())
            # Чат, удалённый за время ответа, не воскресает: add() в него ничего не пишет.
            await asyncio.to_thread(self._save, chat_id, text, reply, waiting, actions, shown, results, info)
            return reply, waiting
        # Новый чат появляется только с первым ответом: после ошибки пустышки не остаётся.
        with self._chats.pending(chat_id):
            answered = False
            try:
                visual_parts = await self._visual(chat_id, text, info, trust)
                contents = await self._context.build(window, text, trust, images=visual_parts[0],
                                                     image_note=visual_parts[1])
                reply, waiting = await self._run(contents, trust, chat_id, actions, shown, results, info)
                answered = True
            finally:
                if not answered:
                    await asyncio.to_thread(self._keep_marks, chat_id, trust)
            await asyncio.to_thread(self._create, chat_id, trust, text, reply, waiting, actions, shown, results, info)
        return reply, waiting

    async def _run(self, contents: list[types.Content], trust: Trust, chat_id: str,
                   actions: list[journal.Entry] | None = None, shown: list[str] | None = None,
                   results: list[dict[str, Any]] | None = None, info: dict[str, Any] | None = None):
        token = current_images.set(tuple((info or {}).get("visual_ids", ())))  # задача, заведённая этим сообщением
        try:
            return await self.agent.run(self._gemini.generate, contents, self._system_prompt, trust, chat_id, actions,
                                        shown, results=results, info=info)
        finally:
            current_images.reset(token)

    def _allowed(self, name: str) -> bool:
        return bool(self._permissions and self._permissions.allowed(name))

    async def _visual(self, chat_id: str, text: str, info: dict[str, Any], trust: Trust) -> Visual:
        """Изображения для этого ответа (vision/context.py). Отметки Trust — ДО того, как их увидит модель:
        изображение — недоверенные данные и, возможно, личные."""
        if self.vision is None:
            return [], "", [], []
        wanted = info["images_in"]
        if wanted and not self._allowed("vision"):
            raise ToolError("Анализ изображений выключен в разрешениях («Анализ изображений»). Включите его, чтобы "
                            "отправлять фото и снимки в Gemini.")
        attached = await asyncio.to_thread(self.vision.attach, chat_id, wanted, self._allowed("vision_keep")) \
            if wanted else []
        info["attached"] = attached
        items = await asyncio.to_thread(self.vision.for_chat, chat_id)
        if not items:
            return [], "", [], attached
        chosen = visual.select(items, wanted, text, await asyncio.to_thread(self._recent, chat_id)) \
            if self._allowed("vision") else []
        if chosen:
            trust.tainted = True
            trust.private = True
        parts, ids = await asyncio.to_thread(visual.load_parts, self.vision, chat_id, chosen)
        if wanted and len(ids) != len(wanted):
            raise ToolError("Изображение пропало до отправки: прикрепите его снова.")
        info["visual_ids"] = ids
        return parts, visual.note(items, [c for c in chosen if c["id"] in ids]), ids, attached

    def _recent(self, chat_id: str) -> set[int]:
        """Номера изображений из последних сообщений с изображениями (своих и снимков по просьбе)."""
        numbers: set[int] = set()
        users = 0
        for message in reversed(self._chats.messages(chat_id, 30)):
            users += message.get("role") == "user"
            if users > visual.RECENT_TURNS:
                break
            numbers |= {int(i.get("number", 0)) for i in message.get("images", [])}
        return numbers

    def _read(self, chat_id: str) -> tuple[bool, Window, Trust]:
        """Есть ли чат, его история, сводка и результаты, отметки. Ничего не создаёт."""
        window = self._context.read(chat_id, self._history_limit, self._history_chars)
        return self._chats.exists(chat_id), window, Trust.load(self._chats.get_trust(chat_id))

    def _open(self, chat_id: str) -> Trust:
        self._chats.ensure(chat_id)
        return Trust.load(self._chats.get_trust(chat_id))

    def _create(self, chat_id: str, trust: Trust, text: str, reply: str, waiting: list[dict[str, str]],
                actions: list[journal.Entry], shown: list[str], results: list[dict[str, Any]],
                info: dict[str, Any] | None = None) -> None:
        self._chats.ensure(chat_id)
        self._chats.set_trust(chat_id, trust.dump())
        self._save(chat_id, text, reply, waiting, actions, shown, results, info)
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
              actions: list[journal.Entry], shown: list[str], results: list[dict[str, Any]],
              info: dict[str, Any] | None = None) -> None:
        info = info or {}
        extra: dict[str, Any] = {"confirm": waiting} if waiting else {}
        if actions:
            extra["actions"] = actions
        attached, captured = info.get("attached") or [], info.get("images") or []
        if captured:  # снимок экрана или файл, который модель посмотрела по просьбе: пользователь видит тот же кадр
            extra["images"] = [_brief(item) for item in captured]
        if info.get("search"):  # карточки поиска остаются в истории чата
            extra["search"] = info["search"]
        if info.get("files"):  # карточка файла: в истории, пока ссылка действует (api/sync.py)
            extra["files"] = info["files"]
        if info.get("studio"):  # карточка материала Studio: в истории чата (кнопки открывают его по номеру)
            extra["studio"] = info["studio"]
        said = self._chats.add(chat_id, "user", text, {"images": [_brief(i) for i in attached]} if attached else None)
        self._chats.add(chat_id, "assistant", reply, extra)
        for note in shown:  # обычный note: в контекст модели его текст не попадает никогда
            self._chats.add(chat_id, "note", note)
        self._context.save_results(chat_id, results)
        if self.vision is not None:
            if attached and said:
                self.vision.link_message(chat_id, [i["id"] for i in attached], said)
            self.vision.sent(info.get("visual_ids") or [])

    def _cleanup(self, info: dict[str, Any]) -> None:
        """Хранение выключено: оригиналы не переживают ответ — и при ошибке Gemini, отмене, исключении."""
        if self.vision is None or self._allowed("vision_keep"):
            return
        ids = [i["id"] for i in info.get("attached") or []] + [i["id"] for i in info.get("images") or []]
        if ids:
            try:
                self.vision.discard(ids)
            except Exception:
                log.exception("Временные изображения не удалены")

    async def voice_command(self, wav: bytes) -> str:  # noqa: D401
        """Команда с микрофона ПК попадает в последний активный чат."""
        heard = await self._gemini.transcribe(wav, "audio/wav")
        if not heard:
            return "Не расслышал команду."
        chat_id = await asyncio.to_thread(self._chats.latest) or uuid.uuid4().hex
        current_mode.set("standard")
        result = await self.answer(heard, chat_id)
        return result["reply_text"] + (" Нужно подтверждение на экране." if result.get("confirm") else "")

    async def confirm(self, key: str, approve: bool) -> dict[str, Any]:
        actions: list[journal.Entry] = []
        outcome: dict[str, Any] = {}
        reply, files, chat = await self.agent.confirm(key, approve, actions, outcome)
        if chat:
            extra: dict[str, Any] = {"files": files} if files else {}
            if outcome.get("search"):
                extra["search"] = outcome["search"]
            if outcome.get("studio"):
                extra["studio"] = outcome["studio"]
            if actions:
                extra["actions"] = actions
            if outcome.get("task"):
                extra["task"] = outcome["task"]
            await asyncio.to_thread(self._chats.add, chat, "note", reply, extra)
        result: dict[str, Any] = {"reply_text": reply, "files": files}
        for field in ("search", "open_on_phone", "studio"):  # карточки и «открой на телефоне» — как в ответе
            if outcome.get(field):
                result[field] = outcome[field]
        if self.after_confirm is not None:  # кнопку показал разговор Live: он продолжается с итогом
            try:
                await self.after_confirm(key, approve, reply)
            except Exception:
                log.exception("Итог кнопки не передан в Live")
        if outcome.get("task") and self.tasks:  # итог кнопки — результат действия задачи, и задача идёт дальше
            await self.tasks.confirmed({**outcome, "key_id": key}, reply)
            result["task_id"] = outcome["task"]
        return result


def _brief(item: dict[str, Any]) -> dict[str, Any]:
    """Для сообщения чата и клиентов: без пикселей и путей; статус клиент уточняет по /api/state."""
    return {"id": item["id"], "number": item["number"], "width": item["width"], "height": item["height"],
            "source": item["source"]}
