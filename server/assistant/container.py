"""Сборка приложения: единственное место, где создаются и связываются части."""

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from assistant.config import PcConfig, Settings, check_access_key, load_pc_config
from assistant.core.agent import Agent
from assistant.core.context import ContextBuilder
from assistant.core.conversation import Conversation
from assistant.core.pending import PendingActions
from assistant.core.policy import Policy
from assistant.core.proactive import Proactive
from assistant.core.research import Research
from assistant.core.tasks import TaskRuntime, _run as current_run
from assistant.core.tool import current_chat
from assistant.integrations.credentials import SecretStore, WindowsCredentials
from assistant.integrations.github import GitHub
from assistant.integrations.google.calendar import Calendar
from assistant.integrations.google.client import GoogleApi
from assistant.integrations.google.docs import Docs
from assistant.integrations.google.drive import Drive
from assistant.integrations.google.gmail import Gmail
from assistant.integrations.http import Http
from assistant.integrations.mcp_servers import McpHub
from assistant.integrations.oauth import GoogleAuth
from assistant.integrations.registry import IntegrationRegistry
from assistant.services import scheduler
from assistant.services import screen as screen_service
from assistant.services.endpoint import Endpoint
from assistant.services.gemini import GeminiClient
from assistant.services.ollama import OllamaEmbedder
from assistant.services.speech import Speaker, alert
from assistant.services.triggers import Triggers
from assistant.services.tunnel import Tunnel
from assistant.services.wake import WakeListener
from assistant.storage.chats import ChatStore
from assistant.storage.context import ContextStore
from assistant.storage.db import Database
from assistant.storage.automations import AutomationStore
from assistant.storage.memory import MemoryStore
from assistant.storage.notes import NoteStore, ReminderStore
from assistant.storage.notifications import Notifications
from assistant.core.live import LiveManager
from assistant.errors import ApiError, ToolError
from assistant.services.live import GeminiLive
from assistant.storage.permissions import Permissions
from assistant.storage.rules import RuleStore
from assistant.storage.scenarios import ScenarioStore
from assistant.storage.shelf import ShelfStore
from assistant.storage.studio import StudioStore
from assistant.studio.artifacts import Studio
from assistant.storage.tasks import TaskStore
from assistant.storage.vectors import VectorStore
from assistant.tools.apps import AppCatalog, AppTools
from assistant.tools.browse import FolderBrowser
from assistant.storage.searches import SearchStore
from assistant.tools.search import SearchTools
from assistant.core.computer import RULES as COMPUTER_RULES, ComputerUse
from assistant.tools.computer import ComputerTools
from assistant.tools.catalog import (automation_tools, base_tools, computer_tools, hub_tools, memory_tools, pc_tools,
                                     profile_tools,
                                     research_start_tool, research_tools, scenario_tools, search_tools, studio_tools,
                                     task_tools, trigger_tools, vision_tools)
from assistant.tools.youtube import youtube_transcript
from assistant.tools.download import DownloadTool
from assistant.tools.fileops import FileOps
from assistant.tools.files import Downloads, FileTools, Folders
from assistant.tools.hub import FileHub
from assistant.tools.profile import ProfileTools
from assistant.tools.win32 import desktop_folder
from assistant.storage.profile import ProfileStore
from assistant.storage.transfers import TransferStore
from assistant.tools.hardware import HardwareTool
from assistant.tools.integrations import Integrations
from assistant.tools.info import WeatherTool
from assistant.tools.memory import Memory, SavedResults
from assistant.tools.scenarios import ScenarioTools
from assistant.tools.semantic import SemanticSearch
from assistant.tools.shelf import FileShelf
from assistant.tools.triggers import TriggerTools
from assistant.tools.vision import VisionTools
from assistant.tools.windows import KeyboardTools, WindowTools
from assistant.vision import context as visual
from assistant.vision.store import VisionStore

log = logging.getLogger(__name__)

VOICE_COMMAND_TIMEOUT = 180
WAKE_WORD_ENABLED = False  # слово «Джарвис» на ПК временно отключено: микрофон не слушается, модель не грузится
BRIEFING = ("get_weather", "list_reminders")


@dataclass
class PcControl:
    """Управление компьютером: есть только при наличии config.json."""

    catalog: AppCatalog
    apps: AppTools
    windows: WindowTools
    keyboard: KeyboardTools
    files: FileTools
    fileops: FileOps
    downloader: DownloadTool
    shelf: FileShelf
    browser: FolderBrowser
    semantic: SemanticSearch
    hub: FileHub | None = None


@dataclass
class Container:
    settings: Settings
    permissions: Permissions
    chats: ChatStore
    notes: NoteStore
    reminders: ReminderStore
    memory: Memory
    downloads: Downloads
    gemini: GeminiClient
    agent: Agent
    conversation: Conversation
    speaker: Speaker
    wake: WakeListener
    endpoint: Endpoint
    tunnel: Tunnel
    triggers: Triggers
    tasks: TaskRuntime
    proactive: Proactive
    pc: PcControl | None
    integrations: Integrations | None = None
    google_auth: GoogleAuth | None = None
    secrets: SecretStore | None = None
    http: Http | None = None
    vision: VisionStore | None = None
    live: LiveManager | None = None
    searches: SearchStore | None = None
    profile: ProfileTools | None = None
    studio: Studio | None = None
    research: Research | None = None
    computer: ComputerUse | None = None
    _scheduler: asyncio.Task | None = field(default=None, repr=False)
    _vision_sweep: asyncio.Task | None = field(default=None, repr=False)
    _trigger_checks: asyncio.Task | None = field(default=None, repr=False)
    _commands: set = field(default_factory=set, repr=False)

    async def start(self) -> None:
        loop = asyncio.get_running_loop()

        def handle(wav: bytes) -> str:
            command = asyncio.run_coroutine_threadsafe(self.conversation.voice_command(wav), loop)
            self._commands.add(command)
            command.add_done_callback(self._commands.discard)
            return command.result(timeout=VOICE_COMMAND_TIMEOUT)

        if self.computer:
            self.computer.loop = loop  # пауза и отмена задачи Computer Use из потоков инструментов
        if self.pc:
            self.pc.downloader.start()
            self.pc.semantic.start()
        self._scheduler = asyncio.create_task(scheduler.run(self.reminders, self.proactive.reminder_due))
        self.triggers.start()
        self._trigger_checks = asyncio.create_task(scheduler.run_triggers(self.triggers))
        if WAKE_WORD_ENABLED:
            self.wake.start(handle)
        self.tunnel.start()
        await self.tasks.start()
        if self.integrations and self.integrations.mcp:
            await self.integrations.mcp.start()  # серверы подключаются по требованию, не при запуске
        await self.proactive.start()  # после задач: их состояние после перезапуска уже восстановлено
        if self.vision:
            self._vision_sweep = asyncio.create_task(self._sweep_vision())
        log.info("Ассистент запущен: управление ПК %s, туннель %s",
                 "включено" if self.pc else "выключено", "включён" if self.tunnel.enabled else "выключен")

    async def _sweep_vision(self) -> None:
        """Сроки хранения изображений: раз в 10 минут, без сети и без модели."""
        while True:
            await asyncio.sleep(600)
            try:
                await asyncio.to_thread(self.vision.sweep)
            except Exception:
                log.exception("Очистка изображений не выполнена")

    async def stop(self) -> None:
        """Обратный порядок: сначала то, что создаёт новую работу, затем соединения."""
        tasks = [task for task in (self._scheduler, self._trigger_checks, self._vision_sweep) if task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.live:
            await self.live.stop()  # разговор закрывается раньше остального: микрофон и расход — первыми
        await self.proactive.stop()  # раньше задач: новых запусков больше не будет
        await self.tasks.stop()  # выполняемая задача становится «прерванной»: её состояние уже в базе
        if self.integrations and self.integrations.mcp:
            await self.integrations.mcp.stop()  # процессы MCP-серверов завершаются вместе с ассистентом
        if self.google_auth:
            self.google_auth.cancel()  # приёмник входа Google закрывается
        self.wake.request_stop()  # раньше отмены: прерванная команда не должна озвучить ошибку
        for command in list(self._commands):
            command.cancel()
        self.speaker.stop()  # иначе микрофон не освободится, пока не договорит длинный ответ
        services = [self.wake, self.triggers, self.tunnel, *([self.pc.downloader, self.pc.semantic] if self.pc else []),
                    *([self.computer.uia] if self.computer else [])]  # поток UI Automation отпускает COM
        results = await asyncio.gather(*(asyncio.to_thread(service.stop) for service in services),
                                       return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                log.error("Ошибка при остановке", exc_info=result)
        await self.gemini.close()
        if self.http:
            self.http.close()
        log.info("Ассистент остановлен")


def build(settings: Settings, secrets: SecretStore | None = None, http: Http | None = None) -> Container:
    """secrets и http подменяют тесты: поддельное хранилище и ответы сервисов без сети."""
    pc_config = load_pc_config(settings.pc_config_path)
    check_access_key(settings, pc_enabled=pc_config is not None)

    permissions = Permissions(settings.permissions_path)
    db = Database(settings.db_path)
    chats, notes, reminders = ChatStore(db), NoteStore(db), ReminderStore(db)
    context_store, memory_store = ContextStore(db), MemoryStore(db)
    context_store.cleanup()
    memory_store.cleanup()
    # Векторы для поиска по файлам и по памяти — одна локальная Ollama.
    embedder = OllamaEmbedder(settings.ollama_url, settings.semantic_model)
    memory = Memory(memory_store, embedder)
    downloads = Downloads()
    gemini = GeminiClient(settings.gemini_api_key, settings.gemini_model, settings.gemini_timeout_seconds)
    speaker = Speaker(settings.tts_rate)

    wake = WakeListener(settings, permissions, speaker)
    hardware = HardwareTool(settings.lhm_url)

    searches = SearchStore(db)
    profile = ProfileTools(ProfileStore(db))
    search = SearchTools(searches, settings.youtube_api_key)
    search.language = lambda: profile.store.pref("youtube_language") or profile.store.pref("search_language")
    tools = base_tools(notes, reminders, WeatherTool(settings.default_city), hardware, search)
    rules = RuleStore(db)
    # Сводка собирается без модели и только из безопасных инструментов: другие движку недоступны.
    safe = {tool.name: tool.function for tool in tools if tool.safe and tool.name in BRIEFING}
    triggers = Triggers(rules, speaker, wake, safe, hardware.get_pc_status)
    tools += trigger_tools(TriggerTools(rules))
    tools += memory_tools(memory, SavedResults(context_store))
    tools += profile_tools(profile)
    tasks = TaskRuntime(TaskStore(db), chats, settings.tasks_enabled)
    # JARVIS Vision: изображения рядом с базой, вне папок пользователя; при запуске — очистка истёкшего и сирот.
    vision = VisionStore(db, settings.db_path.parent / "vision")
    vision.sweep()
    tasks.vision = vision

    def usage(contents, response) -> None:
        if not visual.has_images(contents):
            return
        meta = response.usage_metadata
        vision.count("requests")
        for kind, field_names in (("prompt_tokens", ("prompt_token_count",)),
                                  ("output_tokens", ("candidates_token_count", "response_token_count")),
                                  ("total_tokens", ("total_token_count",))):
            value = next((getattr(meta, n, None) for n in field_names if getattr(meta, n, None)), 0)
            if value:
                vision.count(kind, int(value))

    def before_send(contents) -> None:
        sending = visual.count_images(contents)
        if not sending:
            return
        if not permissions.allowed("vision"):  # право могли снять посреди ответа или задачи
            raise ApiError(403, "Анализ изображений выключен в разрешениях: изображения в Gemini не отправлены.")
        vision.count("images_sent", sending)  # фактические передачи, включая повторы в цикле агента

    gemini.on_usage = usage
    gemini.before_send = before_send
    if settings.tasks_enabled:
        tools += task_tools(tasks)

    def deliver(text: str, voice: bool) -> None:
        """Сигнал уведомления автоматизации на ПК. Пока идёт разговор (пауза «Джарвиса»), молчит: звук помешал бы, а
        голос микрофон принял бы за слова пользователя."""
        if wake.paused():
            return
        if voice:
            triggers.say(text)
        else:
            alert()

    notifications = Notifications(db)
    proactive = Proactive(AutomationStore(db), notifications, tasks, chats, settings.proactive_enabled, deliver)

    def research_end(task_id: str, chat: str, status: str, state: dict[str, Any]) -> None:
        """Готовое исследование — уведомлением на ПК и телефоне (server/RESEARCH.md). Ожидание ответа — тоже."""
        from assistant.core.tasks import COMPLETED, FAILED, PARTIAL, STATUS_TITLES, WAITING_INPUT

        if status not in (COMPLETED, PARTIAL, FAILED, WAITING_INPUT):
            return
        done = status in (COMPLETED, PARTIAL)
        title = {COMPLETED: "Исследование готово", PARTIAL: "Исследование готово частично",
                 FAILED: "Исследование не удалось", WAITING_INPUT: "Исследованию нужен ваш ответ"}[status]
        notifications.add(f"research:{task_id}:{status}:{len(state.get('research', {}).get('materials', []))}",
                          "result" if done else ("input" if status == WAITING_INPUT else "error"),
                          f"{title}: {state.get('title', '')}", "Отчёт — в чате." if done else
                          STATUS_TITLES[status], "info" if done else "warning", task=task_id, chat=chat)

    tasks.on_research_end = research_end
    if settings.proactive_enabled:
        tools += automation_tools(proactive)
    pc = computer = None
    if pc_config is not None:
        pc = _pc_control(pc_config, permissions, chats, downloads, ShelfStore(db), VectorStore(db), embedder,
                         triggers, proactive, settings, TransferStore(db), profile)
        tools += pc_tools(pc.catalog, pc.apps, pc.windows, pc.keyboard, pc.files, pc.fileops, pc.downloader,
                          pc.semantic)
        tools += hub_tools(pc.hub)
        # JARVIS Control (server/COMPUTER.md): действия в окнах; до сценариев — computer_do бывает их шагом.
        computer = ComputerUse(pc.catalog, permissions)
        tools += computer_tools(ComputerTools(computer))
        computer.scenarios = ScenarioTools(ScenarioStore(db), {tool.name: tool for tool in tools}, pc.apps)
        tools += scenario_tools(computer.scenarios)
    if pc:
        search.opener = pc.apps.open_url  # результат открывается в браузере ПК и выводит его на передний план
    tools += search_tools(search, pc is not None)
    tools += vision_tools(VisionTools(vision, permissions, pc.files.safe_file if pc else None))
    studio, research = _studio(db, pc, profile, vision, tasks)
    if studio is not None:
        tools += studio_tools(studio)
    if settings.tasks_enabled:
        tools += [research_start_tool(tasks), *research_tools(research, studio)]

    integrations = google_auth = None
    secrets = secrets if secrets is not None else WindowsCredentials()
    http = http or Http()
    if settings.integrations_enabled:
        registry = IntegrationRegistry(db, permissions)
        google_auth = GoogleAuth(settings.google_client_id, settings.google_client_secret, http, secrets, registry)
        api = GoogleApi(google_auth, http, registry)
        static = {tool.name for tool in tools}
        mcp = McpHub(db, registry, settings.mcp_config_path, lambda: static | set(integrations._tools if integrations
                                                                                  else ()))
        integrations = Integrations(registry, permissions, Gmail(api), Calendar(api), Drive(api), Docs(api),
                                    GitHub(http, secrets, registry), mcp, pc.downloader if pc else None,
                                    pc.files if pc else None)
    folders = [_short(f) for f in pc_config.folders] if pc_config else None
    if pc and pc.files.desktop is not None:
        folders = [*(folders or []), "рабочий стол (только файлы прямо на нём; путь «Рабочий стол/имя»)"]
    agent = Agent(tools, Policy(permissions, pc.catalog if pc else None), PendingActions(),
                  pc.catalog.names() if pc else None, folders, extra=integrations)
    agent.on_done = profile.counted  # привычки: только поручения самому Джарвису
    if computer is not None:
        agent.rules = COMPUTER_RULES
        computer.tasks = tasks
    context = ContextBuilder(chats, context_store, memory, lambda contents, config: gemini.generate(contents, config),
                             settings.history_summary)
    context.profile = profile
    conversation = Conversation(agent, gemini, chats, context, settings.system_prompt, settings.history_max_messages,
                                settings.history_max_chars, tasks, vision, permissions)
    tasks.attach(agent, context, lambda contents, config: gemini.generate(contents, config), settings.system_prompt,
                 settings.history_max_messages, settings.history_max_chars, conversation.hold)
    proactive.agent = agent
    # JARVIS Live: соединение с Gemini Live открывается только по действию пользователя, не при запуске.
    live = LiveManager(settings, permissions, db, agent, chats, context, settings.system_prompt,
                       (settings.history_max_messages, settings.history_max_chars),
                       lambda: GeminiLive(gemini.client), screen_service.grab)
    conversation.after_confirm = live.confirmed  # итог кнопки продолжает разговор Live
    conversation.computer = computer  # «Остановись» — без Gemini, новая просьба снимает остановку
    return Container(
        settings=settings, permissions=permissions, chats=chats, notes=notes, reminders=reminders, memory=memory,
        downloads=downloads, gemini=gemini, agent=agent, conversation=conversation, speaker=speaker,
        wake=wake, endpoint=Endpoint(settings), triggers=triggers, tasks=tasks, proactive=proactive,
        tunnel=Tunnel(settings), pc=pc, integrations=integrations, google_auth=google_auth, secrets=secrets, http=http,
        vision=vision, live=live, searches=searches, profile=profile, studio=studio, research=research,
        computer=computer)


def _studio(db: Database, pc: PcControl | None, profile: ProfileTools, vision: VisionStore,
            tasks: TaskRuntime) -> tuple[Studio | None, Research]:
    """JARVIS Studio (server/STUDIO.md) — только с управлением ПК: файлы пишутся в папки пользователя. Research
    (server/RESEARCH.md) — инструменты задачи-исследования; файлы пользователя — через safe_file."""
    from assistant.tools.files import ANY_TYPE, READ_TYPES

    def transcript(url: str) -> str:
        found = youtube_transcript(url)
        return found.get("text", "") if isinstance(found, dict) else str(found)

    if pc is None:
        return None, Research(current_run, None, transcript)
    files = pc.files
    studio = Studio(StudioStore(db), files.folders, lambda path: files.link(files.safe_file(str(path), ANY_TYPE)),
                    profile.store.pref,
                    pc.fileops.open_file, lambda path: files.safe_file(path, ANY_TYPE), vision,
                    ShelfStore(db).remember)  # во вкладку «Файлы»: оттуда материал скачивает телефон

    def read_text(path: str) -> tuple[str, str]:
        file = files.safe_file(path, READ_TYPES | {".pdf", ".docx", ".doc", ".txt", ".md", ".csv"})
        if file.stat().st_size > 30 * 1024 * 1024:
            raise ToolError("Файл слишком большой для исследования.")
        return file.name, files.text(file)

    def references(task_id: str) -> list[dict[str, Any]]:
        from assistant.core.research import references as refs

        task = tasks.store.get(task_id)
        return refs(task["state"]["research"]) if task and task["state"].get("research") else []

    studio.research_refs = references
    return studio, Research(current_run, read_text, transcript)


def _short(folder: Path) -> str:
    """Путь для модели: без имени пользователя Windows, его незачем отправлять с каждым запросом."""
    home = Path.home()
    return str(Path("~") / folder.relative_to(home)) if folder.is_relative_to(home) else str(folder)


def _pc_control(config: PcConfig, permissions: Permissions, chats: ChatStore, downloads: Downloads,
                listed: ShelfStore, vectors: VectorStore, embedder: OllamaEmbedder, triggers: Triggers,
                proactive: Proactive, settings: Settings | None = None, transfers: TransferStore | None = None,
                profile: ProfileTools | None = None) -> PcControl:
    # Рабочий стол — настоящий (перенаправленный, OneDrive), только его верхний уровень (server/FILES.md).
    desktop = None
    if settings is None or settings.desktop_files:
        override = settings.desktop_override if settings else ""
        desktop = (None if override == "off" else Path(override).resolve()) if override else desktop_folder()
    catalog, folders = AppCatalog(config), Folders(config.folders, desktop)
    if profile is not None:
        catalog.profile = profile.store
    windows = WindowTools(catalog, permissions)

    def saved(file: Path) -> None:
        listed.remember(file)
        triggers.downloaded(file)
        try:  # чат загрузки: загрузки самих автоматизаций автоматизаций не запускают
            proactive.downloaded(file, current_chat.get())
        except Exception:
            log.exception("Событие загрузки для автоматизаций не обработано")

    downloader = DownloadTool(
        config.downloads, folders,
        allowed=lambda: permissions.allowed("files") and permissions.allowed("browser"),
        notify=lambda chat, text: chats.add(chat, "note", text), saved=saved)
    max_send = settings.transfer_max_mb * 1024 * 1024 if settings else None
    files = FileTools(folders, downloads, on_sent=listed.remember, transfers=transfers, max_send=max_send)
    ops = FileOps(folders)
    browser = FolderBrowser(folders, files, ops, _short)
    semantic = SemanticSearch(folders, browser, files, vectors, embedder, lambda: permissions.allowed("files"))
    hub = None
    if transfers is not None:
        hub = FileHub(transfers, folders, files, browser.reachable,
                      lambda: profile.store.pref("receive_folder") if profile else "", listed.remember, _short)
    return PcControl(catalog, AppTools(catalog), windows, KeyboardTools(catalog, windows),
                     files, ops, downloader, FileShelf(listed, folders, files, ops, downloader, _short),
                     browser, semantic, hub)
