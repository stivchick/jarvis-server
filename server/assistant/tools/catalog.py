"""Список инструментов: что видит модель и какие правила действуют.
Новый инструмент = функция в модуле tools/ и одна запись Tool здесь."""

import os
from collections.abc import Callable
from typing import Any

from assistant.core import command
from assistant.core.resources import DESKTOP, FILES
from assistant.core.tool import FLAG, ID, NUMBER, TEXT, Args, Tool, always, choice
from assistant.storage.memory import CATEGORIES
from assistant.storage.notes import REPEATS, NoteStore, ReminderStore
from assistant.tools import triggers, web
from assistant.tools.apps import SEARCH_ENGINES, AppCatalog, AppTools
from assistant.tools.download import DownloadTool
from assistant.tools.fileops import FileOps
from assistant.tools.files import FileTools
from assistant.tools.hardware import HardwareTool
from assistant.tools.info import WeatherTool, get_time
from assistant.tools.memory import Memory, SavedResults
from assistant.tools.scenarios import STEP_TOOLS, ScenarioTools
from assistant.tools.search import SearchTools
from assistant.tools.semantic import SemanticSearch
from assistant.tools.volume import set_volume
from assistant.tools.windows import ALLOWED_KEYS, APP_ACTIONS, BROWSER_KEYS, MEDIA_ACTIONS, KeyboardTools, WindowTools
from assistant.tools.youtube import video_id, youtube_transcript


def base_tools(notes: NoteStore, reminders: ReminderStore, weather: WeatherTool,
               hardware: HardwareTool, search: SearchTools | None = None) -> list[Tool]:
    """Доступны всегда. search — нумерованные результаты web_search сохраняются в чате («открой второй»)."""

    def web_search(query: str, news: bool = False, period: str = "") -> Any:
        found = web.web_search(query, news, period)
        return search.remember_web(query, found) if search else found

    return [
        Tool("get_time", "Точные дата, время и день недели на компьютере", get_time, safe=True),
        Tool("get_weather", "Погода сейчас и на 3 дня, либо на дату ГГГГ-ММ-ДД (прогноз до 16 дней)",
             weather.get_weather,
             {"city": {"type": "string", "description": "город в именительном падеже"}, "date": TEXT}, safe=True,
             outbound=lambda args: [args.get("city", "")], title="Узнать погоду", render=_render_weather,
             journal=("city", "date"), keep_result=True),
        Tool("web_search", "Поиск источников в интернете (DuckDuckGo), чтобы ответить пользователю по найденному или "
             "показать варианты: «найди информацию о…», «что пишут о…». news=true для новостей; нужную дату впиши в "
             "query. Результаты пронумерованы: открыть — open_result. Не называй эти результаты результатами Google",
             web_search, {"query": TEXT, "news": FLAG, "period": choice("d", "w", "m", "y")}, ("query",),
             untrusted=True, safe=True, found_urls=web.found_urls, outbound=lambda args: [args.get("query", "")],
             title="Искать в интернете", render=_render_search, keep_result=True),
        # Ходит в сеть по адресу от модели, поэтому под переключателем «Браузер».
        Tool("read_page", "Прочитать текст и ссылки веб-страницы", web.read_page, {"url": TEXT}, ("url",),
             permission="browser", untrusted=True, opens_url=True, title="Прочитать страницу",
             render=_render_page, journal=("url",), keep_result=True),
        Tool("youtube_transcript", "Субтитры видео YouTube по ссылке, чтобы пересказать его. url — ссылка ровно так, "
             "как она дана. Длинный текст разбит на части: part — номер, с 1, всего частей — parts. Для пересказа "
             "всего видео после первой части запроси все остальные сразу, одним ответом; прочитал не все — так и "
             "скажи. Если инструмент отказал, назови причину и не пересказывай по памяти, названию или поиску",
             youtube_transcript, {"url": TEXT, "part": ID}, ("url",), permission="browser", untrusted=True,
             opens_url=True, verbs=command.RETELL, targets=lambda args: [[args.get("url", "")]],
             check=lambda args: video_id(args.get("url", "")), title="Прочитать субтитры YouTube",
             render=_render_transcript, journal=("url", "part"), keep_result=True),
        Tool("add_note", "Создать заметку", notes.add_note, {"text": TEXT}, ("text",), title="Создать заметку"),
        Tool("find_notes", "Найти заметки (без query — все)", notes.find_notes, {"query": TEXT},
             private=True, safe=True, foreign_result=lambda found: any(note.get("shared") for note in found)),
        Tool("delete_note", "Удалить заметку по номеру", notes.delete_note, {"note_id": ID}, ("note_id",),
             title="Удалить заметку", journal=("note_id",)),
        Tool("add_reminder", "Напоминание: либо when (местное время ГГГГ-ММ-ДДTЧЧ:ММ), либо in_minutes. repeat — "
             "только если пользователь просит повторять: daily — каждый день, weekdays — по будням (пн–пт), "
             "weekly — раз в неделю в тот же день недели; when тогда — первый раз",
             reminders.add_reminder,
             {"text": TEXT, "when": TEXT, "in_minutes": NUMBER, "repeat": choice(*REPEATS)}, ("text",),
             title="Поставить напоминание", describe=_describe_reminder),
        Tool("list_reminders", "Активные напоминания", reminders.list_reminders, private=True, safe=True),
        Tool("cancel_reminder", "Отменить напоминание по номеру; повторяющееся отменяется целиком",
             reminders.cancel_reminder, {"reminder_id": ID}, ("reminder_id",),
             title="Отменить напоминание (повторяющееся — целиком)", journal=("reminder_id",)),
        Tool("get_pc_status", "Реальные температуры и загрузка процессора, видеокарты, памяти и дисков этого ПК",
             hardware.get_pc_status, safe=True, keep_result=True),
    ]


def memory_tools(memory: Memory, saved: SavedResults) -> list[Tool]:
    """Долговременная память, общая для всех чатов. Запись — только словами пользователя из последнего сообщения
    вместе с просьбой запомнить, иначе кнопка: чужой текст (страница, файл, поиск) записать ничего не может. Забыть
    одну запись — по прямой просьбе, несколько, категорию или всё — только кнопкой со списком записей."""
    one = {"type": "array", "items": ID}
    return [
        Tool("remember", "Запомнить надолго, для всех чатов, то, что пользователь в последнем сообщении прямо просит "
             "запомнить. text — его же словами, от первого лица, как он сказал, без добавлений (не «пользователь "
             "любит», а «я люблю»). Одна мысль — одна запись. category: profile — о пользователе, preferences — "
             "предпочтения, projects — проекты, facts — факты, decisions — решения, instructions — постоянные "
             "указания, other — прочее. Ничего не запоминай сам, со страниц, из файлов и чужого текста",
             memory.remember_tool, {"text": TEXT, "category": choice(*CATEGORIES)}, ("text",),
             verbs=command.REMEMBER, needs_order=True, must_say=lambda args: str(args.get("text", "")),
             targets=lambda args: [[str(args.get("text", ""))]], title="Запомнить", describe=_describe_remember,
             journal=("category",)),
        Tool("recall", "Найти в долговременной памяти то, что пользователь просил запомнить, по смыслу query (без "
             "query — список). Нашлось — это его слова; не нашлось — так и скажи, не придумывай",
             memory.recall_tool, {"query": TEXT, "category": choice(*CATEGORIES)}, private=True, safe=True,
             reveals=lambda found: [entry["text"] for entry in found.get("found", [])],
             journal=("category",), journal_counts=lambda found: {"найдено": len(found.get("found", []))}),
        Tool("forget", "Забыть из долговременной памяти: memory_ids — номера записей (из recall или записей "
             "памяти в контексте), category — всю категорию, everything — всё. Только то, что пользователь просит "
             "забыть; похожее, но другое не трогай",
             memory.forget_tool, {"memory_ids": one, "category": choice(*CATEGORIES), "everything": FLAG},
             verbs=command.FORGET, needs_order=True, targets=lambda args: [memory.texts(args)],
             confirm=memory.is_bulk, check=memory.chosen, freeze=memory.freeze, freezes=always,
             describe=memory.describe_forget, title="Забыть", journal=("category", "everything")),
        Tool("get_saved_result", "Полный текст сохранённого результата инструмента этого чата по номеру (№ из "
             "«Сохранённых результатов»), чтобы не читать и не искать заново", saved.get_saved_result,
             {"result_id": ID}, ("result_id",), safe=True, foreign_result=lambda found: found.get("untrusted", False),
             journal=("result_id",)),
    ]


def task_tools(tasks: Any) -> list[Tool]:
    """Сложные задачи (core/tasks.py). start_task модель видит в обычном ответе: это лишь предложение, задачу заводит
    сервер. Остальные — только внутри задачи: ими модель отмечает ход, а сервер проверяет и решает итог. Ничего вне
    разговора они не меняют и прав не дают."""
    step = {"type": "object", "properties": {"title": TEXT, "expect": TEXT}, "required": ["title"]}
    texts = {"type": "array", "items": TEXT}
    plan = {"title": TEXT, "goal": TEXT, "criteria": texts, "constraints": texts,
            "steps": {"type": "array", "items": step}}
    return [
        Tool("start_task", "Завести сложную задачу, если просьба в последнем сообщении пользователя действительно "
             "требует нескольких зависимых этапов: собрать сведения из разных источников, сравнить, составить итог из "
             "найденного, долгая работа с проверкой. Короткие вопросы, разговор и одно-два действия выполняй сразу, "
             "без задачи. Вызывай только первым и единственным действием ответа. title — коротко; goal — цель "
             "словами пользователя; criteria — по чему понять, что готово; constraints — ограничения из просьбы; "
             "steps — 2–10 осмысленных шагов {title, expect}", tasks.start_tool, plan, ("title", "goal", "steps"),
             safe=True, mode="chat", starts_task=True, title="Начать задачу", describe=_describe_task,
             render=tasks.render_start),
        Tool("task_plan", "План задачи. Первый — с title, goal, criteria, constraints и steps. Пересмотр — только "
             "когда план не годится: reason и новые ОСТАВШИЕСЯ шаги; выполненные сохраняются сами", tasks.plan_tool,
             {**plan, "reason": TEXT}, ("steps",), safe=True, mode="task"),
        Tool("task_step", "Отметить шаг плана (номер с 1): done — с кратким проверяемым результатом, failed или "
             "skipped — с причиной", tasks.step_tool,
             {"step": ID, "status": choice("done", "failed", "skipped"), "result": TEXT}, ("step", "status", "result"),
             safe=True, mode="task"),
        Tool("task_ask", "Спросить пользователя, если без его ответа задачу не продолжить. Задача ждёт ответа",
             tasks.ask_tool, {"question": TEXT}, ("question",), safe=True, mode="task"),
        Tool("task_finish", "Завершить задачу: outcome done — все критерии выполнены, partial — результат неполный, "
             "failed — не получилось; summary — итог для пользователя; unverified — что не удалось проверить",
             tasks.finish_tool, {"outcome": choice("done", "partial", "failed"), "summary": TEXT, "unverified": TEXT},
             ("outcome", "summary"), safe=True, mode="task"),
    ]


def _describe_task(args: Args) -> str:
    steps = args.get("steps") if isinstance(args.get("steps"), list) else []
    lines = [f"{n}. {step.get('title', '') if isinstance(step, dict) else step}" for n, step in enumerate(steps, 1)]
    return "\n".join([f"Начать задачу «{args.get('title', '')}»:", *lines[:10]])


# Слова, которыми пользователь управляет автоматизацией сам (пауза и «выключи все» — без кнопки только с ними).
AUTOMATION_VERBS = ("пауз", "приостан", "останов", "выключ", "отключ", "стоп", "прекрат", "хватит", "запуст", "включ",
                    "возобнов", "продолж", "удали", "убери", "pause", "stop", "disable", "run", "resume", "delete")


def automation_tools(proactive: Any) -> list[Tool]:
    """Автоматизации (core/proactive.py). Только в обычном ответе (mode chat): задача, в том числе запуск самой
    автоматизации, новых автоматизаций не заводит. Создание — всегда кнопкой с полной конфигурацией; запуск, повторное
    включение и удаление — тоже кнопкой; пауза и «выключить все» — только если пользователь сам это сказал."""
    from assistant.core.schedule import EVENTS, EVERY
    from assistant.tools.automations import DIGEST_PARTS, KINDS
    from assistant.tools import monitor
    from assistant.tools.monitor import MODES

    texts = {"type": "array", "items": TEXT}
    fields = {
        "title": TEXT, "kind": choice(*KINDS), "goal": TEXT, "when": TEXT, "in_minutes": NUMBER,
        "every": choice(*EVERY), "at": TEXT, "days": texts, "hours": NUMBER, "day": ID, "event": choice(*EVENTS),
        "target": TEXT, "source": choice(*monitor.SOURCES), "url": TEXT, "query": TEXT, "mode": choice(*MODES),
        "anchor": TEXT, "value": NUMBER, "unit": TEXT, "repo": TEXT, "watch": choice(*monitor.WATCHES), "ref": TEXT,
        "file": TEXT, "span": choice(*monitor.SPANS),
        "parts": {"type": "array", "items": choice(*DIGEST_PARTS)}, "city": TEXT, "until": TEXT, "only_changes": FLAG,
    }
    return [
        Tool("create_automation", "Сохранить поручение на будущее: только если пользователь сам просит делать что-то "
             "по расписанию, позже или при событии. kind: task — сложная работа Gemini (goal — что сделать, словами "
             "пользователя), monitor — следить за страницей url (mode change, или below/above с value и anchor — "
             "слова рядом с числом, unit — ₽, $, %…) или source=search — за новыми публикациями по query; source gmail "
             "(query), github (repo, watch commits/issues/pulls/runs, ref), drive (file) или calendar (span) — за "
             "подключённым сервисом; digest — только напоминания, состояние ПК, погода, calendar, gmail (parts) без модели; новости, подборки и сводки по теме — всегда task. Когда: "
             "when (ГГГГ-ММ-ДДTЧЧ:ММ) или in_minutes — один раз; every daily/weekdays/weekends/days/weekly/monthly "
             "с at (ЧЧ:ММ), days (mon…sun), day (число месяца) или every=interval с hours; event — по событию. "
             "until — до какой даты. Простое напоминание — add_reminder, а не это",
             proactive.create_tool, fields, ("kind",), confirm=always, check=proactive.check_create,
             describe=proactive.describe_create, title="Включить автоматизацию", mode="chat", takes_request=True,
             journal=("kind", "every", "event")),
        Tool("list_automations", "Автоматизации пользователя: id, название, вид, статус, расписание, следующий запуск",
             proactive.list_tool, private=True, safe=True, mode="chat"),
        Tool("control_automation", "Управлять автоматизацией по automation_id из list_automations: pause, resume, "
             "run (запустить сейчас), delete; all_off — выключить все автоматические запуски",
             proactive.control_tool, {"automation_id": TEXT,
                                      "action": choice("pause", "resume", "run", "delete", "all_off")}, ("action",),
             verbs=AUTOMATION_VERBS, needs_order=True,
             confirm=lambda args: args.get("action") in ("resume", "run", "delete"),
             describe=proactive.describe_control, title="Автоматизация", mode="chat",
             journal=("automation_id", "action")),
    ]


def trigger_tools(rules: triggers.TriggerTools) -> list[Tool]:
    """Триггер только говорит и показывает уведомление; создаётся всегда кнопкой, на которой видно всё правило."""
    return [
        Tool("add_trigger", "Создать триггер «если… то сказать». kind: time — в at (ЧЧ:ММ) по дням days; sensor — "
             "показатель metric выше (above) или ниже (below) value; download — когда скачается файл. text — что "
             "сказать. say=briefing (только time) — погода (city) и напоминания на день. speak=false — без голоса. "
             "Больше триггер ничего не умеет. Для разового напоминания есть add_reminder",
             rules.add_trigger, {
                 "kind": choice(*triggers.KINDS), "text": TEXT, "at": TEXT, "days": choice(*triggers.DAYS),
                 "say": choice(*triggers.SAYS), "city": TEXT, "metric": choice(*triggers.METRICS),
                 "direction": choice("above", "below"), "value": NUMBER, "speak": FLAG}, ("kind",),
             confirm=always, check=lambda args: triggers.parse(**args), describe=triggers.describe,
             title="Создать триггер", journal=("kind", "at", "days", "metric", "direction", "value")),
        Tool("list_triggers", "Список триггеров", rules.list_triggers, private=True, safe=True),
        Tool("remove_trigger", "Удалить триггер по номеру", rules.remove_trigger, {"trigger_id": ID}, ("trigger_id",),
             title="Удалить триггер", journal=("trigger_id",)),
    ]


def search_tools(search: SearchTools, pc: bool) -> list[Tool]:
    """Поиск YouTube и выбор из сохранённых результатов чата (server/AUTONOMY.md)."""
    return [
        Tool("youtube_search", "Найти видео на YouTube: настоящие результаты с номерами, названием, каналом, "
             "длительностью и датой; пользователь видит их карточками. query — суть просьбы (герой, игра, тема, автор, "
             "язык), без лишних слов. order: relevance (обычно), date — свежее; period: day/week/month/year — «свежий»,"
             " «актуальный»; duration: short (<4 мин), medium, long (>20 мин); language: ru/en; shorts=true только "
             "если просят Shorts. Ссылки не присылай: открывает open_result. «Найди и открой» — найди и сразу открой "
             "самый подходящий по смыслу (не по просмотрам). Точного совпадения нет — так и скажи",
             search.youtube_search, {"query": TEXT, "count": ID, "order": choice("relevance", "date", "views"),
                                     "duration": choice("", "short", "medium", "long"),
                                     "period": choice("", "day", "week", "month", "year"), "language": TEXT,
                                     "shorts": FLAG}, ("query",),
             untrusted=True, safe=True, outbound=lambda args: [args.get("query", "")], title="Искать на YouTube",
             journal=("order", "duration", "period"), journal_counts=lambda r: {"показано": len(r["results"])},
             keep_result=True),
        Tool("show_results", "Снова показать сохранённые результаты поиска этого чата без нового поиска: more — "
             "следующие («покажи ещё», «нет, другое»), current — те же, previous — предыдущий поиск («вернись к "
             "прошлым результатам»)", search.show_results,
             {"which": choice("more", "current", "previous"), "search_id": TEXT}, untrusted=True, safe=True,
             journal=("which",), keep_result=True),
        Tool("open_result", "Открыть результат поиска этого чата по номеру: «открой второе», «давай третье», «включи "
             "первое видео». Номер — из последних показанных результатов (search_id — если нужен другой поиск). "
             "device: pc — в браузере компьютера на переднем плане (обычно), phone — на телефоне, только если "
             "пользователь так сказал. Нового поиска для этого не нужно. Не говори, что видео играет: это не "
             "проверяется", search.open_result,
             {"number": ID, "search_id": TEXT, "device": choice("pc", "phone")}, ("number",),
             permission="browser" if pc else "", everyday=True, verbs=command.SELECT, title="Открыть результат",
             describe=lambda args: f"Открыть результат №{args.get('number')}", journal=("number", "device"),
             resource=DESKTOP if pc else ""),
    ]


def pc_tools(catalog: AppCatalog, apps: AppTools, windows: WindowTools, keyboard: KeyboardTools, files: FileTools,
             fileops: FileOps, downloader: DownloadTool, semantic: SemanticSearch) -> list[Tool]:
    """Только если есть config.json."""

    def check_input(args: Args) -> None:  # не предлагать кнопку для запрещённого
        keyboard.check(args.get("name", ""), args.get("text"), args.get("keys"))

    def freeze_window(args: Args) -> Args:  # закроется именно то окно, которое показано на кнопке
        return {**args, "title": windows.resolve(args.get("title", "")), "exact": True}

    def closes_foreign_window(args: Args) -> bool:  # окна разрешённых программ закрываются как close_app
        return args.get("action") == "close" and not windows.belongs_to_allowed(args.get("title", ""))

    def app(args: Args) -> list[list[str]]:
        return [catalog.titles(args.get("name", ""))]

    def check_app(args: Args) -> None:
        catalog.get(args.get("name", ""))

    return [
        Tool("open_url", "Открыть адрес (сайт) в браузере компьютера и вывести браузер на передний план. Найденное "
             "поиском открывай через open_result", apps.open_url, {"url": TEXT}, ("url",),
             permission="browser", opens_url=True, title="Открыть страницу", journal=("url",), resource=DESKTOP),
        Tool("browser_search", "Открыть страницу результатов поиска в браузере компьютера на переднем плане: «поищи в "
             "Google…», «загугли…», «открой поиск YouTube…». Ответа по результатам не даёт; если пользователь хочет "
             "ответ или варианты — web_search или youtube_search", apps.browser_search,
             {"query": TEXT, "engine": choice(*SEARCH_ENGINES)}, ("query",), permission="browser", everyday=True,
             verbs=(*command.SEARCH, *command.OPEN), outbound=lambda args: [args.get("query", "")],
             title="Открыть поиск в браузере", journal=("engine",), resource=DESKTOP),
        Tool("open_app", "Открыть разрешённую программу или игру и показать её окно: уже открытую — вывести на "
             "передний план (свёрнутую — восстановить), иначе запустить и дождаться окна. background=true — "
             "«открой в фоне», не переключаясь; new_window=true — только если просят новое окно или ещё один "
             "экземпляр. name — как назвал пользователь («телеграм», «хром», «ворд»)", apps.open_app,
             {"name": TEXT, "background": FLAG, "new_window": FLAG}, ("name",),
             permission="apps", everyday=True, verbs=command.OPEN, targets=app, check=check_app, title="Открыть",
             journal=("name", "background", "new_window"), resource=DESKTOP),
        Tool("close_app", "Закрыть разрешённую программу или игру", apps.close_app, {"name": TEXT}, ("name",),
             permission="apps", verbs=command.CLOSE, targets=app, check=check_app, title="Закрыть программу",
             journal=("name",), resource=DESKTOP),
        Tool("focus_app", "Переключиться на программу: «вернись в телеграм», «покажи стим». Окно выводится на "
             "передний план; если окна нет — программа запускается", lambda name: apps.open_app(name),
             {"name": TEXT}, ("name",), permission="apps", everyday=True, verbs=command.FOCUS, targets=app,
             check=check_app, title="Переключиться на", journal=("name",), resource=DESKTOP),
        Tool("app_window", "Окно программы: focus, minimize («сверни ворд»), maximize («разверни окно»), restore, "
             "close («закрой текущее окно»: как крестиком, несохранённое программа спросит сама). name — название "
             "программы, current — активное окно, previous — предыдущее приложение («переключись на предыдущее»)",
             windows.app_window, {"name": TEXT, "action": choice(*APP_ACTIONS)}, ("name", "action"),
             permission="apps", everyday=True, verbs=(*command.WINDOW, "верн", "предыдущ"),
             confirm=lambda args: args.get("action") == "close" and not windows.is_allowed_window(args.get("name", "")),
             describe=lambda args: f"Окно {args.get('name')}: {args.get('action')}", journal=("name", "action"),
             resource=DESKTOP),
        Tool("browser_control", "Браузер компьютера: сначала выводит его на передний план, затем нажимает штатное "
             "сочетание. new_tab, next_tab, previous_tab, close_tab, back, forward, reload, fullscreen (F11), "
             "video_fullscreen и video_play_pause (видео YouTube в открытой вкладке), focus («покажи браузер»), "
             "tab — перейти на вкладку с номером tab (1–8, 9 — последняя)", windows.browser_control,
             {"action": choice(*BROWSER_KEYS, "tab"), "tab": ID}, ("action",), permission="browser",
             also_needs="apps", everyday=True, verbs=command.BROWSER, title="Браузер", journal=("action", "tab"),
             resource=DESKTOP),
        Tool("media_control", "Воспроизведение: play_pause («пауза», «продолжи»), next, previous («следующий/"
             "предыдущий трек»), stop. target: system — текущий плеер Windows (обычно), browser — видео YouTube в "
             "браузере, если речь о нём. Громкость — set_volume", windows.media_control,
             {"action": choice(*MEDIA_ACTIONS), "target": choice("system", "browser")}, ("action",),
             permission="apps", everyday=True, verbs=command.MEDIA, title="Воспроизведение",
             journal=("action", "target"), resource=DESKTOP),
        Tool("type_text", "Вставить текст в активное поле программы; press_enter=true отправляет",
             keyboard.type_text, {"name": TEXT, "text": TEXT, "press_enter": FLAG}, ("name", "text"),
             permission="apps", confirm=always, check=check_input, describe=_describe_typing,
             journal=("name", "press_enter"), resource=DESKTOP),
        Tool("press_keys", "Нажать клавиши по очереди в окне программы", keyboard.press_keys,
             {"name": TEXT, "keys": {"type": "array", "items": choice(*ALLOWED_KEYS)}}, ("name", "keys"),
             permission="apps", confirm=always, check=check_input, title="Нажать клавиши", journal=("name",),
             resource=DESKTOP),
        Tool("find_files", "Найти файлы в папках пользователя и на рабочем столе: query — слова из имени (точно, "
             "частично, с опечаткой; можно пусто), kind — вид (pdf, document, table, presentation, image, video, "
             "audio, archive), days — изменённые за столько дней («последние», «недавние» — 7), place=desktop — "
             "только рабочий стол. Сначала лучшие совпадения, затем свежие", files.find_files,
             {"query": TEXT, "kind": choice("pdf", "document", "table", "presentation", "image", "video", "audio",
                                            "archive"), "days": ID, "place": choice("all", "desktop")},
             permission="files", untrusted=True, private=True, safe=True, keep_result=True,
             journal=("kind", "days", "place"), journal_counts=lambda found: {"найдено": len(found)}),
        Tool("desktop_files", "Что лежит прямо на рабочем столе: файлы (имя, размер, вид, дата) и названия папок. "
             "kind — только такой вид, sort — date (новые первыми), name, size, type", files.desktop_files,
             {"kind": choice("pdf", "document", "table", "presentation", "image", "video", "audio", "archive"),
              "sort": choice("date", "name", "size", "type")}, permission="files", untrusted=True, private=True,
             safe=True, keep_result=True, journal=("kind", "sort"),
             journal_counts=lambda found: {"файлов": found.get("total_files", 0)}),
        Tool("search_files_by_meaning", "Найти документы по смыслу написанного в них, а не по имени («где я писал "
             "про договор аренды»). Возвращает пути, подходящие для read_file и send_file. Отрывки пользователь видит "
             "сам под ответом, тебе они не даются: не пересказывай содержимое и не читай файл, если не просили",
             semantic.search_files_by_meaning, {"query": TEXT}, ("query",), permission="files", untrusted=True,
             private=True, safe=True, for_user=lambda found: ({"files": found["files"]}, found["shown"]),
             journal_counts=lambda found: {"найдено": len(found["files"])}, keep_result=True),
        Tool("read_file", "Прочитать документ по пути из find_files (txt, md, csv, pdf, docx, xlsx, pptx, json, код) "
             "— только если пользователь просит прочитать, пересказать или разобрать содержимое", files.read_file,
             {"path": TEXT}, ("path",),
             permission="files", untrusted=True, private=True, safe=True, journal=("path",), keep_result=True),
        # Оригинал файла на собственный телефон пользователя (карточка «Скачать»): по прямой просьбе — без кнопки,
        # как повседневное действие; любой тип в пределах TRANSFER_MAX_MB. Это не почта и не публикация.
        Tool("send_file", "Отправить пользователю файл как есть (оригинал, любой формат) — на его телефон или в чат: "
             "«отправь мне», «скинь на телефон», «пришли презентацию». Не читай и не пересказывай файл вместо "
             "отправки", files.send_file, {"path": TEXT}, ("path",), permission="files", everyday=True,
             verbs=command.SEND, title="Отправить файл", gives_file=True,
             render=lambda file: f"Файл готов: {file['name']}", journal=("path",)),
        *_file_changes(fileops),
        Tool("download_file", "Скачать файл по прямой ссылке https из белого списка пользователя; folder — папка "
             "пользователя (без неё — папка загрузок)", downloader.download_file, {"url": TEXT, "folder": TEXT},
             ("url",), permission="files", also_needs="browser", untrusted=True, opens_url=True,
             verbs=command.DOWNLOAD, targets=lambda args: [[args.get("url", "")]], title="Скачать",
             check=lambda args: downloader.check_source(args.get("url", "")),
             render=lambda result: result["message"], journal=("url", "folder"),
             unfinished=lambda result: "path" not in result),
        Tool("list_windows", "Список открытых окон", windows.list_windows,
             permission="apps", untrusted=True, private=True, safe=True),
        Tool("window_action", "Действие с окном по части заголовка", windows.window_action,
             {"title": TEXT, "action": choice("focus", "minimize", "maximize", "restore", "close")},
             ("title", "action"), permission="apps", untrusted=True, private=True,
             verbs=command.WINDOW, targets=lambda args: [[args.get("title", "")]],
             confirm=closes_foreign_window, freeze=freeze_window, freezes=lambda args: args.get("action") == "close",
             describe=lambda args: f"Окно «{args.get('title')}»: {args.get('action')}",
             journal=("action",), resource=DESKTOP),  # без title: заголовок окна — чужой текст
        Tool("set_volume", "Узнать или изменить громкость: level — 0-100, change — на сколько («громче» +10, «тише» "
             "-10), mute — выключить (true) или включить (false) звук", set_volume,
             {"level": ID, "change": ID, "mute": FLAG}, permission="apps", everyday=True, verbs=command.VOLUME,
             title="Изменить громкость", journal=("level", "change", "mute"), resource=DESKTOP),
    ]


def scenario_tools(scenarios: ScenarioTools) -> list[Tool]:
    step = {"type": "object", "properties": {"tool": choice(*STEP_TOOLS), "name": TEXT, "url": TEXT, "level": ID,
                                             "mute": FLAG, "app": TEXT, "action": TEXT, "role": TEXT, "text": TEXT},
            "required": ["tool"]}

    def check_run(args: Args) -> None:
        scenarios.steps(args.get("name", ""))

    return [
        Tool("save_scenario", "Создать сценарий (несколько действий одной фразой) или заменить шаги существующего. "
             "steps по порядку: open_app и focus_app с name, open_url с url, set_volume с level и/или mute, "
             "computer_do с app, name, action (и text для type). Другие "
             "действия в сценарий не положить", scenarios.save_scenario,
             {"name": TEXT, "steps": {"type": "array", "items": step}}, ("name", "steps"), permission="apps",
             confirm=always, check=scenarios.check_save, describe=scenarios.describe_save, journal=("name",)),
        Tool("remove_scenario", "Удалить сценарий", scenarios.remove_scenario, {"name": TEXT}, ("name",),
             permission="apps", confirm=always, check=check_run, title="Удалить сценарий", journal=("name",)),
        Tool("list_scenarios", "Сценарии и их шаги", scenarios.list_scenarios, permission="apps", private=True,
             safe=True),
        Tool("run_scenario", "Запустить сценарий, который пользователь назвал сам. В ответе — итог каждого шага",
             scenarios.steps, {"name": TEXT}, ("name",), permission="apps", verbs=command.RUN,
             must_be_named=lambda args: args.get("name", ""), check=check_run, freeze=scenarios.freeze,
             freezes=always, expand=scenarios.expand, check_step=scenarios.check_step,
             describe=scenarios.describe_run, journal=("name",)),
    ]


def _file_changes(fileops: FileOps) -> list[Tool]:
    """Изменения в папках пользователя: путь полный либо имя внутри первой папки."""

    def tool(name: str, about: str, function: Callable[..., str], verbs: tuple[str, ...], title: str,
             *more: str, also_needs: str = "", resource: str = FILES, critical=lambda _: False, **props) -> Tool:
        return Tool(name, about, function, {"path": TEXT, **props}, ("path", *more), permission="files",
                    also_needs=also_needs, verbs=verbs, targets=_file_names, check=fileops.check_paths, critical=critical,
                    describe=lambda args: _describe_file(title, args), journal=("path", "target", "mode"),
                    resource=resource)

    return [
        # Открытие файла запускает программу, поэтому нужны оба переключателя.
        tool("open_file", "Открыть файл программой по умолчанию или папку в Проводнике", fileops.open_file,
             command.OPEN, "Открыть", also_needs="apps", resource=DESKTOP),
        tool("write_file", "Записать текст в файл .txt, .md, .csv или .log: create — новый файл, append — дописать "
             "в конец, replace — заменить содержимое", fileops.write_file, command.WRITE, "Записать в файл",
             "text", text=TEXT, mode=choice("create", "append", "replace"),
             critical=lambda args: args.get("mode") == "replace"),  # перезапись — кнопкой
        tool("make_folder", "Создать папку", fileops.make_folder, command.FOLDER, "Создать папку"),
        tool("copy_file", "Скопировать файл; target — папка или новое имя", fileops.copy_file, command.COPY,
             "Скопировать файл", "target", target=TEXT),
        tool("move_file", "Переместить или переименовать файл; target — папка или новое имя", fileops.move_file,
             command.MOVE, "Переместить файл", "target", target=TEXT),
        tool("delete_file", "Удалить файл в корзину", fileops.delete_file, command.DELETE, "Удалить в корзину",
             critical=always),  # удаление — кнопкой на любом уровне
    ]


def _describe_file(title: str, args: Args) -> str:
    text = f"{title}: {args.get('path')}"
    if "target" in args:
        text += f" → {args['target']}"
    if "text" in args:
        text += f" ({args.get('mode', 'create')})\n{str(args['text'])[:500]}"
    return text


def _file_names(args: Args) -> list[list[str]]:
    """Что должно прозвучать в команде: имя файла и, если есть, куда он попадёт."""
    source = os.path.basename(str(args.get("path", "")).rstrip("\\/"))
    targets = [[source, os.path.splitext(source)[0]]]
    if "target" in args:
        target = str(args["target"]).rstrip("\\/")
        name = os.path.basename(target)
        if name.lower() == source.lower():  # «перенеси план в Архив»: важна папка, имя прежнее
            name = os.path.basename(os.path.dirname(target))
        targets.append([name, os.path.splitext(name)[0]])
    return targets


def _describe_remember(args: Args) -> str:
    category = CATEGORIES.get(str(args.get("category") or "other"), "Прочее")
    return f"Запомнить надолго ({category}):\n{args.get('text', '')}"


def _describe_reminder(args: Args) -> str:
    values = [str(value) for name, value in args.items() if name != "repeat"]
    if args.get("repeat"):
        values.append(f"повтор: {REPEATS.get(args['repeat'], args['repeat'])}")
    return f"Поставить напоминание: {', '.join(values)}"


def _render_search(found: Any) -> str:
    rows = found.get("results", []) if isinstance(found, dict) else found
    lines = [f"- {r.get('title') or 'без названия'}: {r.get('url') or ''}" for r in rows]
    return "\n".join(lines) or "Ничего не найдено."


def _render_weather(weather: dict[str, Any]) -> str:
    now = weather.get("now")
    lines = [weather["place"], *([f"Сейчас {now['temp']}°C, {now['sky']}"] if now else [])]
    lines += [f"- {day['date']}: {day['min']}…{day['max']}°C, {day['sky']}" for day in weather["days"]]
    return "\n".join(lines)


def _render_page(page: dict[str, Any]) -> str:
    return f"{page.get('title', '')}\n{page['text'][:1500]}"


def _render_transcript(result: dict[str, Any]) -> str:
    return f"Субтитры, часть {result['part']} из {result['parts']}:\n{result['text'][:1500]}"


def _describe_typing(args: Args) -> str:
    enter = " и нажать Enter (отправить)" if args.get("press_enter") else ""
    return f"Ввести в «{args.get('name')}», в то место, что открыто сейчас{enter}:\n{args.get('text')}"


SCREEN_VERBS = ("посмотр", "смотр", "глян", "взгля", "проверь", "прочит", "объясн", "скаж", "анализ", "проанализ",
                "разбер", "сними", "сделай", "найди", "что", "почему", "помоги", "подскаж")


def _describe_screen(args: Args) -> str:
    number = int(args.get("monitor") or 1)
    return (f"Снять экран монитора {number} сейчас и отправить снимок в Gemini для анализа. На снимке может быть "
            "личное (почта, переписка, пароли): отправляется только этот монитор, один кадр. После «Разрешить» снимок "
            "сохранится в чате — спросите о нём словами.")


def vision_tools(vision: Any) -> list[Tool]:
    """JARVIS Vision (server/VISION.md): изображение возвращается модели в ответе инструмента."""
    return [
        Tool("list_displays", "Мониторы ПК: номера и размеры (без снимка)", vision.list_displays,
             permission="vision_screen", safe=True),
        Tool("look_at_screen", "Снять ОДИН монитор ПК прямо сейчас и посмотреть на снимок. Только когда пользователь "
             "в этом сообщении сам просит посмотреть на экран; monitor — номер из list_displays, без него основной",
             vision.look_at_screen, {"monitor": ID}, permission="vision_screen", also_needs="vision",
             untrusted=True, private=True, verbs=SCREEN_VERBS, must_be_named=lambda args: "экран",
             describe=_describe_screen, title="Посмотреть на экран",
             render=lambda r: f"Снимок экрана сохранён в чате как {r['image']}: спросите о нём, например «что на "
                              f"{r['image'].lower()}?».", journal=("monitor",)),
        Tool("view_image", "Ещё раз посмотреть изображение этого чата по номеру («Изображение N»), если оригинал "
             "доступен", vision.view_image, {"number": ID}, ("number",), permission="vision", untrusted=True,
             private=True, safe=True, journal=("number",)),
        Tool("analyze_image_file", "Посмотреть изображение (JPEG, PNG, WebP) из папки пользователя по пути",
             vision.analyze_image_file, {"path": TEXT}, ("path",), permission="files", also_needs="vision",
             untrusted=True, private=True, safe=True, journal=("path",)),
    ]


def _describe_computer_type(args: Args) -> str:
    enter = " и нажать Enter (отправить)" if args.get("enter") else ""
    where = f"в поле {args['element']} последнего computer_state" if args.get("element") else "в поле с фокусом"
    return f"Ввести {where}{enter}:\n{args.get('text')}"


def computer_tools(computer: Any) -> list[Tool]:
    """JARVIS Control (server/COMPUTER.md): действия внутри окон разрешённых программ, браузера и «Параметров».
    Обычные клики, прокрутка и клавиши по прямой просьбе — без кнопки (everyday, глагол пользователя). Кнопка —
    существенное по имени элемента (удалить, отправить, купить, скачать…), Enter-отправка, ввод не словами
    пользователя. Чтение окна — чужой и личный текст (untrusted, private)."""
    from assistant.core.computer import VERBS
    from assistant.tools.computer import CLICKS, DIRECTIONS, KEYS

    element = {"type": "integer", "description": "номер элемента из последнего computer_state"}
    point = {"type": "number", "description": "доля 0–1000 снимка computer_look"}
    return [
        Tool("computer_state", "Что в окне программы сейчас: элементы (кнопки, поля, флажки, списки, меню, вкладки, "
             "ссылки страницы) с номерами, роль, имя, значение, состояние и действия; фокус; адрес страницы; другие "
             "окна. window — w-номер окна или название программы, пусто — активное; find — что ищешь (покажется "
             "первым); read=true — ещё текст страницы или документа; activate=true — вывести окно вперёд "
             "(переключение окон)", computer.state,
             {"window": TEXT, "find": TEXT, "read": FLAG, "activate": FLAG}, permission="computer", untrusted=True,
             private=True, safe=True, title="Посмотреть окно", journal=("window", "read", "activate"),
             journal_counts=lambda r: {"элементов": len(r.get("elements", []))}, resource=DESKTOP),
        Tool("computer_look", "Снимок окна (scope=window), монитора (monitor) или увеличенной части прошлого снимка "
             "(region: frame и x, y, width, height в долях 0–1000) — увидеть то, чего нет в computer_state: "
             "найти по описанию («красная кнопка», «второй результат»). Не после каждого действия", computer.look,
             {"window": TEXT, "scope": choice("window", "monitor", "region"), "monitor": ID, "frame": TEXT,
              "x": NUMBER, "y": NUMBER, "width": NUMBER, "height": NUMBER},
             permission="computer", also_needs="vision", untrusted=True, private=True, everyday=True, verbs=VERBS,
             effect="read", title="Снимок окна для анализа", journal=("scope", "monitor"), resource=DESKTOP),
        Tool("computer_click", "Нажать в окне: element — номер из computer_state (надёжнее всего) или frame с x, y — "
             "точка снимка computer_look (доли 0–1000). action: click, double, right, invoke, toggle (флажок), "
             "expand/collapse (меню, список, дерево), select (пункт списка, вкладка), focus, hover. target — что "
             "нажимаешь, словами («кнопка Дисплей»)", computer.click,
             {"element": element, "frame": TEXT, "x": point, "y": point, "action": choice(*CLICKS), "target": TEXT,
              "snapshot": ID},
             permission="computer", untrusted=True, everyday=True, verbs=VERBS, critical=computer.critical_click,
             repeatable=True, title="Нажать в окне",
             describe=lambda a: f"Нажать «{a.get('target') or a.get('element') or a.get('frame')}» ({a.get('action', 'click')})",
             journal=("element", "action", "frame"), resource=DESKTOP),
        Tool("computer_type", "Ввести текст в поле окна: element — поле из computer_state (значение заменяется; "
             "replace=false — дописать), без element — в поле с фокусом. enter=true — нажать Enter после (это "
             "отправка: поиск — да, сообщение или форму — пользователь подтвердит). Пароли не вводи", computer.type_text,
             {"text": TEXT, "element": element, "enter": FLAG, "replace": FLAG, "window": TEXT}, ("text",),
             permission="computer", untrusted=True, everyday=True,
             verbs=(*VERBS, *command.WRITE), must_say=lambda a: str(a.get("text", "")),
             critical=lambda a: bool(a.get("enter")) and computer.submit_needs_button(a), takes_request=True,
             repeatable=True, describe=_describe_computer_type, title="Ввести текст",
             journal=("element", "enter"), resource=DESKTOP),
        Tool("computer_key", "Нажать клавиши в окне программы по очереди: навигация (pagedown, ctrl+end — в конец "
             "документа), вкладки, Esc, сочетания из списка. Enter — отправка, как в computer_type", computer.key,
             {"keys": {"type": "array", "items": choice(*KEYS)}, "window": TEXT}, ("keys",), permission="computer",
             untrusted=True, everyday=True, verbs=VERBS, critical=computer.key_needs_button, takes_request=True,
             repeatable=True, title="Нажать клавиши", journal=("keys",), resource=DESKTOP),
        Tool("computer_scroll", "Прокрутить: element — список или страница из computer_state, frame с x, y — точка "
             "снимка, иначе середина окна. amount — 1–10 шагов", computer.scroll,
             {"direction": choice(*DIRECTIONS), "amount": ID, "element": element, "frame": TEXT, "x": point,
              "y": point, "window": TEXT}, ("direction",), permission="computer", untrusted=True, everyday=True,
             verbs=VERBS, repeatable=True, title="Прокрутить", journal=("direction", "amount"), resource=DESKTOP),
        Tool("computer_drag", "Перетащить внутри окна: from_element -> to_element (номера computer_state) или по "
             "снимку: frame, x, y -> to_x, to_y", computer.drag,
             {"from_element": element, "to_element": element, "frame": TEXT, "x": point, "y": point, "to_x": point,
              "to_y": point}, permission="computer", untrusted=True, everyday=True, verbs=VERBS,
             critical=computer.critical_drag, repeatable=True, title="Перетащить", journal=("from_element",
                                                                                           "to_element"),
             resource=DESKTOP),
        Tool("computer_do", "Нажать или ввести в окне по смыслу, без номеров: app — процесс программы (telegram, "
             "chrome, systemsettings), name — имя элемента, role — роль (button, edit…), action — click, toggle, "
             "select, type (с text), keys. Элемент ищется заново; не нашёлся однозначно — отказ", computer.do,
             {"app": TEXT, "name": TEXT, "action": choice("click", "double", "right", "invoke", "toggle", "expand",
                                                          "collapse", "select", "focus", "type", "keys"),
              "role": TEXT, "text": TEXT}, ("app", "name"), permission="computer", untrusted=True, everyday=True,
             verbs=VERBS, critical=lambda a: critical_computer(a), takes_request=True, repeatable=True,
             title="Действие в окне",
             describe=lambda a: f"{a.get('app')}: {a.get('action', 'click')} «{a.get('name')}»",
             journal=("app", "role", "action"), resource=DESKTOP),
        Tool("computer_control", "Остановить (stop), поставить на паузу (pause) или продолжить (resume) действия "
             "Джарвиса в окнах и задачу Computer Use. resume — только если пользователь сам просит продолжить",
             computer.control, {"action": choice("stop", "pause", "resume")}, ("action",), safe=True,
             takes_request=True, title="Управление Computer Use", journal=("action",)),
        Tool("computer_routine", "Сценарий из действий в окнах: start — начать запись (name — название), stop — "
             "сохранить запись, save_last — сохранить последние действия этого чата как сценарий name («запомни "
             "этот порядок действий как…»), cancel — отменить запись. Сохранение подтверждает пользователь",
             computer.routine, {"action": choice("start", "stop", "save_last", "cancel"), "name": TEXT},
             ("action",), permission="computer", also_needs="apps", verbs=(*command.REMEMBER, "начн", "запис",
                                                                          "отмен", "останов", "сохран"),
             needs_order=True, confirm=lambda a: a.get("action") in ("stop", "save_last"),
             freeze=computer.freeze_routine, freezes=lambda a: a.get("action") in ("stop", "save_last"),
             describe=lambda a: computer.describe_routine(a) if a.get("action") in ("stop", "save_last")
             else f"Сценарий: {a.get('action')}", title="Сценарий действий", journal=("action", "name")),
    ]


def critical_computer(args: Args) -> bool:
    """computer_do: существенное по имени; ввод — не словами пользователя (шаг сценария без кнопки запуска тоже);
    Enter — отправка."""
    from assistant.core.computer import critical_name

    action, text = args.get("action"), str(args.get("text", ""))
    if critical_name(str(args.get("name", ""))):
        return True
    if action == "type" and not command.Command(str(args.get("request", ""))).says(text):
        return True
    return action == "keys" and bool({"enter", "ctrl+enter"} & set(text.lower().split()))


def profile_tools(profile: Any) -> list[Tool]:
    """Персональный профиль (server/INTELLIGENCE.md): постоянные правила пользователя. Запись — только его словами в
    последнем сообщении с глаголом правила («когда я говорю…», «по умолчанию…», «запомни…»), иначе кнопка. Прав
    профиль не меняет: алиас программы указывает лишь на уже разрешённую."""
    from assistant.storage.profile import ALIAS_KINDS, PREFS

    texts = {"type": "array", "items": TEXT}
    return [
        Tool("set_preference", "Сохранить постоянное значение по умолчанию, когда пользователь сам задаёт правило "
             "(«открывай сайты в Chrome», «ищи на YouTube на русском», «отвечай короче», «файлы с телефона "
             "сохраняй в папку X»). key: browser — программа-браузер, search_language и youtube_language — ru/en/any, "
             "music_service, video_service, receive_folder — desktop или путь разрешённой папки, send_device — phone, "
             "document_format — txt/md/docx/pdf/csv/xlsx/pptx, studio_folder — куда сохранять созданные материалы "
             "(desktop или путь разрешённой папки), presentation_style — light/dark/academic/business/tech/jarvis, "
             "document_language — ru/en, answer_style и voice_brevity — short/normal/detailed, voice_mode — "
             "standard/live, language — ru/en. Пустой value — сбросить. Разовую поправку не сохраняй",
             profile.set_preference, {"key": choice(*PREFS), "value": TEXT}, ("key",), verbs=command.TEACH,
             needs_order=True, title="Запомнить настройку",
             describe=lambda args: f"Запомнить настройку: {PREFS.get(args.get('key', ''), ('?',))[0]} — "
                                   f"{args.get('value') or 'сбросить'}", journal=("key",)),
        Tool("set_alias", "Сохранить слово пользователя для программы, папки, файла, сайта, проекта или сценария, "
             "когда он сам так говорит («телега — это Telegram», «когда я говорю работа, открывай VS Code», «мои "
             "конспекты — эта папка»). alias — его слово, target — точное название программы, путь, адрес https, "
             "проект или сценарий", profile.set_alias,
             {"alias": TEXT, "kind": choice(*ALIAS_KINDS), "target": TEXT}, ("alias", "kind", "target"),
             verbs=command.TEACH, needs_order=True, must_say=lambda args: str(args.get("alias", "")),
             targets=lambda args: [[str(args.get("alias", ""))]], title="Запомнить слово",
             describe=lambda args: f"Запомнить: «{args.get('alias')}» — {ALIAS_KINDS.get(args.get('kind', ''), '')} "
                                   f"{args.get('target')}", journal=("kind",)),
        Tool("remove_alias", "Удалить сохранённое слово пользователя (алиас)", profile.remove_alias,
             {"alias": TEXT}, ("alias",), verbs=command.FORGET, needs_order=True,
             must_say=lambda args: str(args.get("alias", "")), targets=lambda args: [[str(args.get("alias", ""))]],
             title="Удалить алиас", journal=()),
        Tool("get_profile", "Персональный профиль: значения по умолчанию, алиасы, проекты, быстрые кнопки",
             profile.get_profile, private=True, safe=True),
        Tool("get_project", "Карточка проекта пользователя (описание, цель, этап, следующее, репозиторий, папки, "
             "файлы) — для «продолжим работу над X»; без name — список проектов", profile.get_project,
             {"name": TEXT}, private=True, safe=True, journal=("name",),
             reveals=lambda found: [str(v) for k, v in found.items() if k not in ("found",) and v]),
        Tool("save_project", "Сохранить или дополнить проект, когда пользователь просит запомнить проект или его "
             "этап: name, description, goal, stage, next — что дальше, repo, folders, files, notes. Только то, что он "
             "сам сказал; исходный код и содержимое файлов не сохранять", profile.save_project,
             {"name": TEXT, "description": TEXT, "goal": TEXT, "stage": TEXT, "next": TEXT, "repo": TEXT,
              "folders": texts, "files": texts, "notes": TEXT}, ("name",), verbs=command.TEACH, needs_order=True,
             must_say=lambda args: str(args.get("name", "")), targets=lambda args: [[str(args.get("name", ""))]],
             title="Сохранить проект", describe=lambda args: "Сохранить проект: " + "; ".join(
                 f"{k}: {v}" for k, v in args.items() if v), journal=("name",)),
    ]


def hub_tools(hub: Any) -> list[Tool]:
    """File Hub (server/FILES.md): что пришло с телефона. Имена файлов — от самого пользователя."""
    return [
        Tool("received_files", "Файлы, полученные с телефона пользователя (первый — последний): имя, размер, папка, "
             "путь для open_file и send_file, либо пометка, что файл перемещён или удалён. Для «открой файл, который "
             "я только что отправил», «куда ты сохранил фото с телефона»", hub.received_files, {"limit": ID},
             permission="files", private=True, safe=True, keep_result=True,
             journal_counts=lambda found: {"найдено": len(found.get("files", []))}),
    ]


# ---------- JARVIS Studio и Research (server/STUDIO.md, server/RESEARCH.md) ----------

_TEXTS = {"type": "array", "items": TEXT}
_ROWS = {"type": "array", "items": {"type": "array", "items": TEXT}}
_TABLE = {"type": "object", "properties": {"columns": _TEXTS, "rows": _ROWS, "caption": TEXT}}
_SERIES = {"type": "object", "properties": {"name": TEXT, "values": {"type": "array", "items": NUMBER}}}
_CHART = {"type": "object", "description": "только настоящие данные пользователя или источников, не выдуманные",
          "properties": {"type": choice("bar", "column", "line", "pie", "scatter", "area"), "title": TEXT,
                         "categories": _TEXTS, "series": {"type": "array", "items": _SERIES}, "x_title": TEXT,
                         "y_title": TEXT, "unit": TEXT, "source": TEXT}}
_STEP = {"type": "object", "properties": {"title": TEXT, "text": TEXT, "date": TEXT}}
_DIAGRAM = {"type": "object", "properties": {"kind": choice("flow", "timeline", "cycle"), "title": TEXT,
                                             "items": {"type": "array", "items": _STEP}}}
_IMAGE = {"type": "object", "description": "image — номер изображения из чата (Vision) или path — файл пользователя",
          "properties": {"image": TEXT, "path": TEXT, "caption": TEXT, "source": TEXT}}
_BLOCK = {"type": "object", "properties": {
    "type": choice("heading", "paragraph", "bullets", "numbered", "table", "chart", "diagram", "image", "quote", "note",
                   "page_break"),
    "text": TEXT, "level": ID, "title": TEXT, "author": TEXT, "items": _TEXTS, "columns": _TEXTS, "rows": _ROWS,
    "caption": TEXT, "chart": _CHART, "diagram": _DIAGRAM, "image": _IMAGE}}
_SIDE = {"type": "object", "properties": {"title": TEXT, "bullets": _TEXTS, "text": TEXT}}
_SLIDE = {"type": "object", "properties": {
    "layout": choice("title", "section", "bullets", "two_column", "cards", "timeline", "table", "chart", "diagram",
                     "image", "quote", "summary", "sources", "closing"),
    "title": TEXT, "subtitle": TEXT, "text": TEXT, "bullets": _TEXTS, "notes": TEXT, "left": _SIDE, "right": _SIDE,
    "items": {"type": "array", "items": {"type": "object", "properties": {"title": TEXT, "text": TEXT,
                                                                         "value": TEXT}}},
    "events": {"type": "array", "items": _STEP}, "table": _TABLE, "chart": _CHART, "diagram": _DIAGRAM,
    "image": _IMAGE, "quote": TEXT, "author": TEXT}}
_COLUMN = {"type": "object", "properties": {"title": TEXT, "type": choice("text", "number", "integer", "money",
                                                                          "percent", "date"),
                                            "width": ID, "currency": TEXT, "formula": TEXT}}
_SHEET = {"type": "object", "properties": {
    "name": TEXT, "title": TEXT, "columns": {"type": "array", "items": _COLUMN}, "rows": _ROWS, "freeze": FLAG,
    "filter": FLAG, "notes": TEXT,
    "totals": {"type": "object", "properties": {"label": TEXT, "func": choice("SUM", "AVERAGE", "MIN", "MAX", "COUNT"),
                                                "columns": _TEXTS}},
    "conditional": {"type": "array", "items": {"type": "object", "properties": {
        "column": TEXT, "rule": choice("negative_red", "positive_green", "color_scale", "data_bar", "over_value",
                                       "under_value"), "value": NUMBER}}},
    "chart": {"type": "object", "properties": {"type": choice("bar", "column", "line", "pie", "scatter", "area"),
                                               "title": TEXT, "categories_column": TEXT, "value_columns": _TEXTS,
                                               "x_title": TEXT, "y_title": TEXT}}}}
_REFERENCE = {"type": "object", "properties": {"title": TEXT, "url": TEXT, "author": TEXT, "publisher": TEXT,
                                               "date": TEXT, "note": TEXT}}
_STUDIO_SPEC = {
    "format": choice("docx", "pdf", "pptx", "xlsx", "csv", "txt", "md"),
    "template": choice("essay", "notes", "report", "business", "presentation", "budget", "comparison", "schedule",
                       "project_plan"),
    "title": TEXT, "subtitle": TEXT, "author": TEXT, "date": TEXT, "language": choice("ru", "en"), "audience": TEXT,
    "style": choice("light", "dark", "academic", "business", "tech", "jarvis"),
    "page": {"type": "object", "properties": {"size": choice("A4", "A5", "A3", "Letter", "Legal"),
                                              "orientation": choice("portrait", "landscape"), "margins_mm": ID}},
    "title_page": FLAG, "toc": FLAG, "header": TEXT, "footer": TEXT, "page_numbers": FLAG,
    "blocks": {"type": "array", "items": _BLOCK}, "slides": {"type": "array", "items": _SLIDE},
    "sheets": {"type": "array", "items": _SHEET}, "references": {"type": "array", "items": _REFERENCE},
    "research": TEXT, "send": FLAG}
_MATERIAL = {"material": ID}


def _studio_count(found: Any) -> dict[str, int]:
    return {"материалов": len(found.get("materials", []))} if isinstance(found, dict) else {}


def studio_tools(studio: Any) -> list[Tool]:
    """JARVIS Studio: настоящие файлы из структуры, без выполнения кода модели. Создание — обычное обратимое действие
    (новый файл под свободным именем, существующее не затирается): по прямой просьбе без кнопки (everyday)."""
    return [
        Tool("create_material", "Создать файл: документ Word (docx), PDF, презентацию (pptx), таблицу Excel (xlsx), "
             "CSV, txt или md — когда пользователь просит сделать, подготовить, оформить. Передавай структуру, а не "
             "код: документ — blocks (heading, paragraph, bullets, numbered, table, chart, diagram, image, quote, "
             "note); презентация — slides с разными layout (title, section, bullets, two_column, cards, timeline, "
             "table, chart, diagram, image, quote, summary, sources, closing) и notes — текстом для выступающего, "
             "в слайде 3–6 коротких пунктов; таблица — sheets (columns с type: money, percent, date…, rows, формулы "
             "=SUM(B2:B9) или {row} для строки, totals, conditional, chart). template — готовая структура (essay — "
             "реферат, notes — конспект, report, business, presentation, budget, comparison, schedule, "
             "project_plan). style — оформление. Графики и цифры — только из данных пользователя или источников, не "
             "выдумывай. research — номер исследования, если материал по нему (список литературы подставится сам). "
             "send=true — если просят сразу отправить на телефон. Путь файла тебе не нужен: ссылайся на номер "
             "материала. Правка созданного: get_material, затем create_material с material — его номером, полной "
             "новой структурой и note — что изменено (новая версия рядом, прежняя остаётся)",
             studio.create_tool, {**_STUDIO_SPEC, **_MATERIAL, "note": TEXT}, ("format", "title"), permission="files",
             everyday=True,
             verbs=command.CREATE, title="Создать файл", resource=FILES, render=_render_material,
             describe=lambda args: f"Создать {args.get('format', '')}: «{args.get('title', '')}»",
             journal=("format", "template", "style", "material")),
        Tool("get_material", "Текущая структура материала Studio по номеру (для правки) и его версии",
             studio.get_tool, {**_MATERIAL, "version": ID}, ("material",), permission="files", private=True,
             safe=True, journal=("material", "version")),
        Tool("list_materials", "Созданные материалы Studio (последние первыми): номер, название, формат, версия",
             studio.list_tool, {"kind": choice("document", "presentation", "spreadsheet", "pdf", "text", "image"),
                                "limit": ID}, permission="files", private=True, safe=True, journal=("kind",),
             journal_counts=_studio_count),
        Tool("export_material", "Тот же материал в другом формате: docx, pdf, pptx или md (отчёт — в презентацию, "
             "документ — в PDF). send=true — сразу отправить на телефон", studio.export,
             {**_MATERIAL, "fmt": choice("docx", "pdf", "pptx", "md", "txt"), "send": FLAG}, ("material", "fmt"),
             permission="files", everyday=True, verbs=command.CREATE, title="Экспортировать материал",
             resource=FILES, render=_render_material, journal=("material", "fmt")),
        Tool("send_material", "Отправить материал Studio на телефон пользователя (карточка «Скачать»)",
             studio.send_tool, _MATERIAL, ("material",), permission="files", everyday=True, verbs=command.SEND,
             title="Отправить материал", gives_file=True, render=lambda file: f"Файл готов: {file['name']}",
             journal=("material",)),
        Tool("open_material", "Открыть материал Studio на этом ПК программой по умолчанию", studio.open_tool,
             _MATERIAL, ("material",), permission="files", also_needs="apps", everyday=True, verbs=command.OPEN,
             title="Открыть материал", resource=DESKTOP, journal=("material",)),
        Tool("make_chart", "Отдельная картинка PNG или SVG: график (chart с categories и series — только настоящие "
             "данные) или схема (items: шаги процесса, этапы, хронология)", studio.chart_tool,
             {"chart": {"type": "object", "properties": {**_CHART["properties"], **_DIAGRAM["properties"]}},
              "format": choice("png", "svg"), "title": TEXT, "style": choice("light", "dark", "academic", "business",
                                                                             "tech", "jarvis"), "send": FLAG},
             ("chart",), permission="files", everyday=True, verbs=command.CREATE, title="Построить график",
             resource=FILES, render=_render_material, journal=("format",)),
        Tool("edit_docx", "Изменить документ Word пользователя (путь из find_files): replacements — замены "
             "{find, replace}, append — блоки в конец. Результат — копия «(изменено)», оригинал не меняется",
             studio.edit_docx, {"path": TEXT, "replacements": {"type": "array", "items": {
                 "type": "object", "properties": {"find": TEXT, "replace": TEXT}}},
                 "append": {"type": "array", "items": _BLOCK}, "style": TEXT}, ("path",), permission="files",
             everyday=True, verbs=command.CREATE, title="Изменить документ (копия)", resource=FILES,
             render=_render_material, journal=("path",)),
        Tool("pdf_tools", "Работа с PDF пользователя (пути из find_files): merge — объединить, extract — выбрать "
             "страницы (pages «1-3,5»), reorder — новый порядок (pages «3,1,2»), split — по every страниц, text — "
             "извлечь текст, append — дописать в конец материал Studio в PDF (material). Исходные файлы не меняются",
             studio.pdf_tool, {"action": choice("merge", "extract", "reorder", "split", "text", "append"),
                               "paths": _TEXTS, "pages": TEXT, "every": ID, "material": ID}, ("action", "paths"),
             permission="files", everyday=True, verbs=(*command.CREATE, *command.RETELL, "прочит", "текст"),
             title="Работа с PDF", resource=FILES, render=_render_material,
             journal=("action", "pages")),
    ]


def _render_material(result: Any) -> str:
    if not isinstance(result, dict):
        return str(result)
    if "materials" in result:
        return f"Готово файлов: {result.get('files', len(result['materials']))}"
    if "title" in result:
        return f"Готово: «{result['title']}» ({result.get('format', '')}, {result.get('size', '')})"
    return "Готово."


def research_tools(research: Any, studio: Any | None) -> list[Tool]:
    """Инструменты исследования (core/research.py) — только внутри задачи-исследования (mode="research"). Источники
    записывает код; модель лишь выбирает, что искать и читать, и пишет заметки по прочитанному."""
    tools = [
        Tool("research_search", "Найти источники по теме: source web — интернет, news — новости, scholar — научные "
             "работы (OpenAlex), crossref — статьи с DOI, arxiv — препринты, pubmed — медицина, youtube — видео. "
             "Найденное получает номер источника; пока он не прочитан — это только сниппет",
             research.search, {"query": TEXT, "source": choice("web", "news", "scholar", "crossref", "arxiv",
                                                               "pubmed", "youtube"), "period": choice("d", "w", "m",
                                                                                                       "y")},
             ("query",), untrusted=True, safe=True, mode="research", outbound=lambda args: [args.get("query", "")],
             journal=("source",)),
        Tool("research_read", "Прочитать источник по номеру (страницу, аннотацию или субтитры). Возвращает отрывок; "
             "затем запиши факты research_note", research.read, {"source": ID}, ("source",), permission="browser",
             untrusted=True, safe=True, mode="research", journal=("source",)),
        Tool("research_note", "Записать проверяемые факты из прочитанного источника своими словами (3–8 коротких), "
             "question — к какому вопросу плана, evidence — сила данных. Только то, что есть в источнике",
             research.note, {"source": ID, "facts": _TEXTS, "question": TEXT,
                             "evidence": choice("strong", "moderate", "weak", "opinion", "unknown")},
             ("source", "facts"), safe=True, mode="research", journal=("source", "evidence")),
    ]
    if research._read_text is not None:
        tools.append(Tool("research_local", "Добавить в исследование файл пользователя (путь из find_files или "
                          "received_files): PDF, Word, текст, таблица", research.local, {"path": TEXT}, ("path",),
                          permission="files", untrusted=True, private=True, safe=True, mode="research",
                          journal=("path",)))
    if studio is not None:
        def report(**args: Any) -> Any:
            return research.report(**args, studio=studio)

        tools.append(Tool("research_report", "Итоговый отчёт исследования: summary — краткое резюме, goal, findings "
                          "— главные выводы, sections — {heading, text, bullets, table} с анализом, сравнением и "
                          "противоречиями, tables, limitations — чего не удалось выяснить, recommendations. После "
                          "каждого утверждения — номер источника в квадратных скобках [3]; только изученные "
                          "источники. Отчёт сохраняется как материал Studio", report,
                          {"title": TEXT, "summary": TEXT, "goal": TEXT, "findings": _TEXTS,
                           "sections": {"type": "array", "items": {"type": "object", "properties": {
                               "heading": TEXT, "text": TEXT, "bullets": _TEXTS, "table": _TABLE}}},
                           "tables": {"type": "array", "items": _TABLE}, "limitations": _TEXTS,
                           "recommendations": _TEXTS}, ("title", "summary", "findings", "sections"),
                          permission="files", everyday=True, verbs=(*command.RESEARCH, *command.CREATE),
                          mode="research", title="Сохранить отчёт", resource=FILES, render=_render_material,
                          journal=()))
    return tools


def research_start_tool(tasks: Any) -> Tool:
    """start_research — как start_task: модель предлагает по явной просьбе, задачу заводит сервер."""
    return Tool("start_research", "Начать глубокое исследование — только если пользователь прямо просит "
                "исследовать, изучить по источникам, сделать обзор литературы, «глубокое исследование». Обычные "
                "вопросы — web_search или ответ сразу. Вызывай первым и единственным действием. topic — тема словами "
                "пользователя; depth — quick (5–8 источников), detailed (15–25), deep (30–50); output — если просит "
                "по итогам файл: pptx, docx, pdf, xlsx; style — оформление", tasks.research_tool,
                {"topic": TEXT, "depth": choice("quick", "detailed", "deep"),
                 "output": choice("pptx", "docx", "pdf", "xlsx", "md"),
                 "style": choice("light", "dark", "academic", "business", "tech", "jarvis")}, ("topic",),
                safe=True, mode="chat", starts_task=True, title="Начать исследование",
                describe=lambda args: f"Начать исследование: «{args.get('topic', '')}»", render=tasks.render_research)
