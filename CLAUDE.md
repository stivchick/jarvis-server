# Джарвис: голосовой ИИ-ассистент для Windows
Сервер FastAPI + Gemini, веб (`fronted/`), Android (`android/`). `server/README.md` — пользователю, `server/API_CONTRACT.md` — API.
## Не читать и не трогать
`server/.env`, `server/config.json`, `server/data.db`, `server/permissions.json`, `server/gist_id.txt` (секреты и данные),
`server/browser-profile/` (профиль Edge), `.venv/`, `models/`, `*.log`, `backup_*/`, `android/jarvis.keystore`. Значения ключей не печатать.
## Запуск (из `server/`)
- Окно: `start.bat` или `pythonw app.pyw` (так же ярлык автозапуска, не перемещать). Сервер: `.venv\Scripts\python -m uvicorn main:app`
- Тесты: `test_{server,agent,features,memory,tasks,proactive,integrations,mcp,vision,live,hub,studio}.py` — **отдельными процессами**, квоту, данные
  и настоящие сервисы не трогают. `smoke_{tasks,proactive,vision,live,studio}.py` — настоящий Gemini: только с согласия пользователя.
- APK (только с разрешения пользователя, нужен ключ): `wsl -d Ubuntu -- sh android/build.sh`. Без ключа — тесты
  `wsl -d Ubuntu -- sh android/test/run.sh` (сборка, правила, экраны). Вид — `DESIGN.md`, цвета только в `Palette` и `style.css`.
## Структура `server/`
```
main.py, app.pyw     тонкие входы: сервер и окно; всё остальное — в assistant/:
  config.py          все настройки: Settings (.env), PcConfig/AppSpec/DownloadConfig (config.json); container.py — сборка, start/stop
  desktop.py         сервер в потоке + окно Edge; закрытие окна не выключает, выключает «Выход» в трее
  tray.py, instance.py  значок, один экземпляр; errors.py, logs.py  ToolError (текст пользователю), ApiError (HTTP), журнал
  core/tool.py       Tool: описание и правила одного инструмента; current_chat. style.py — вид ответов, числа цифрами; journal.py — журнал; resources.py — общие ресурсы ПК
    policy.py        Trust и Policy: права, когда нужна кнопка; command.py — что пользователь велел сам (глагол и цель)
    agent.py         цикл модель -> инструмент, выполнение по кнопке; pending.py — кнопки; share.py — пересказ присланного
    tasks.py         сложные задачи (`server/TASKS.md`): исполнитель отрезками поверх Agent.run, бюджет, восстановление
    research.py      исследование (`server/RESEARCH.md`): задача со state.research, источники пишет код, научные API, отчёт
    proactive.py     автоматизации (`server/PROACTIVE.md`): тик, резерв запуска, мониторинг, уведомления; schedule.py — сроки
    live.py          JARVIS Live (`server/LIVE.md`): WebSocket-сессия Gemini Live, лимиты, учёт; инструменты — Agent.live_call
    computer.py      JARVIS Control (`server/COMPUTER.md`): окна для действий, стоп/перехват, снимки и сверка, бюджет, запись
    (повседневное — `server/AUTONOMY.md`: уровни автономности, Tool.everyday/critical в policy.py)
    conversation.py  чат (создаётся с первым ответом), голос; context.py — что видит модель: сводка, реплики, результаты, память
  tools/             catalog.py (список), guard.py (системные пути, запрещённые программы), apps, windows (+клавиатура), win32,
                     activation (окна на передний план), search (YouTube, результаты по номеру),
                     files (папки, чтение), fileops (изменение), recycle, download (белый список), shelf и browse («Файлы»), hub (приём, `FILES.md`), profile (`INTELLIGENCE.md`), info,
                     web, youtube, hardware, volume, semantic, triggers, scenarios, memory, automations, monitor, integrations, vision, computer
  studio/            JARVIS Studio (`server/STUDIO.md`): spec (проверка структуры, формулы), documents, presentations, spreadsheets, pdf, text, charts, themes, check, artifacts (файлы, версии, карточки)
  vision/            JARVIS Vision (`server/VISION.md`): images (проверка, нормализация), store (черновики, сроки, DPAPI), context (что видит модель)
  integrations/      сервисы (`INTEGRATIONS.md`, `MCP.md`): models, registry (права, лимиты), oauth, credentials, http, google/, github, mcp_servers
  services/          gemini, live (транспорт Gemini Live), tunnel (cloudflared+gist), wake (Vosk), endpoint, speech (голос ПК), scheduler, triggers, ollama, power, child_process, screen, uia (UI Automation, свой поток), pointer (мышь, DPI, мониторы)
  storage/           db, chats, notes (+напоминания), permissions (+уровень автономности), shelf, vectors, rules, scenarios, context (результаты, сводки), memory, tasks (состояния), automations, notifications, searches, profile, transfers, studio
  api/               app, chat, share, shelf, browse, sync (/api/state), actions, screen, speech, wake, local, memory, tasks, automations, integrations, vision, live, search, hub, profile, studio, research, control, deps
```
## Как добавить (зависимости: `api → container → core/tools/services → storage → config`)
- **Инструмент:** функция в `tools/`, `Tool` в `tools/catalog.py` (флаги — `core/tool.py`): `verbs`+`targets` — что должно
  прозвучать после чужого текста; `journal` — пути, имена, параметры; `resource` — если меняет рабочий стол или файлы.
- **Настройку:** `Settings`, `.env.example`. **Эндпоинт:** `api/`, `API_CONTRACT.md`, тест. **Таблицу:** `db.py: SCHEMA`.
  **Сервис:** `Capability` в `integrations/models.py`, адаптер (`http.py`, токен — из `credentials`), `Tool` в `tools/integrations.py`.
## Правила
- Окружение читает только `config.py` (кроме путей Windows), потом ключи удаляются из `os.environ`. COM-объекты отпускать до `CoUninitialize`; у обработчиков COM нужен параметр `this`, иначе код отказа теряется.
- Ошибка пользователю — `ToolError`; лог — `getLogger(__name__)`, без `print`; блокирующее в `async` — `to_thread`. У каждого внешнего вызова таймаут. Gemini не повторять (квота); ретраи только для безопасных GET.
- Фоновое останавливается в `Container.stop()` (у окна — `desktop.py`); процесс — `bind_to_parent`, но не программы пользователя.
  Имена полей API, таблиц, файлов, переменных `.env` не менять; клиенты работают и со старым сервером. Без `--workers`.
- Ассистент делает только названное в текущей команде: новое поведение «от себя» не добавлять. Разметка — `core/style.py`
  (и `markup.js`, `Markup.java`, `plain_speech`): без HTML и ссылок; слова пользователя и текст кнопок — без разметки.
## Безопасность (не ослаблять)
- Списки в `guard.py` зашиты в код, настройкой не снимаются. Любое создание, изменение, перемещение, удаление и открытие — через `guard.check`/`check_change` (и по тексту, и по настоящему пути), запуск — `check_program`.
- Файлы — только через `Folders.locate` (скрытое и секретное — в каждой части пути), программы — только через `AppCatalog.get`. Из `folders` ничего не запускается.
- Удаление и замена — только `recycle.to_bin`, существующее молча не затирается. Скачивание — только `download.py`: https, белый список на каждом редиректе, проверка до и во время загрузки.
- Без кнопки: программы из `config.json`, файлы в `folders`, белый список; повседневное (`everyday`) — по прямой просьбе и после чужого текста
  (уровень «Персональный»). Удаление и перезапись (`critical`) — кнопкой на любом уровне. Окна — только через `activation.py`. Ввод текста, письма, закрытие чужих окон — кнопка всегда; `send_file` на свой телефон — `everyday`, файл уходит лишь по «Скачать» на карточке. После чужого текста без кнопки — лишь названное пользователем (`Command`, `outbound`).
- Триггер только говорит и уведомляет (создание — кнопка), сводка — из `safe`. Сценарий: шаги лишь из `STEP_TOOLS`, без
  кнопки — только названный в этой фразе (`must_be_named`), каждый шаг — через `Policy`/`Trust`.
- Журнал действий собирает код: без результатов (кроме `journal_counts`), текстов ошибок и файлов, запросов и заголовков окон.
  Результаты `keep_result` — отдельным блоком с пометкой чужого. Журнал, сводка, результаты и память — только роль `model`.
- Память пишет лишь `remember` (глагол и слова пользователя в последнем сообщении — `needs_order`, `must_say`, иначе
  кнопка) и вкладка; забыть несколько — кнопка с замороженным списком. Не в `system_instruction`. Отметки увиденных записей (`Trust.personal`, `command.personal_marks`) наружу — лишь названные пользователем без запрета.
- `Trust.observe()` — ДО выполнения. Право проверяется при вызове и ещё раз при нажатии «Разрешить». Обрезка и сводка
  `Trust` не трогают (сводка наследует `tainted`); без ответа новый чат создаётся, только если есть отметки.
- Рабочий стол без `folders` — только файлы прямо на нём (текст и настоящий путь), папки — лишь из `folders`. Приём с телефона —
  `FileHub`: `clean_name`, без программ, скрытый `.part`, без затирания. Профиль не расширяет права; привычки только предлагают.
- «Файлы» — не инструмент: `api/shelf.py`, `api/browse.py` по действию пользователя; `safe_file` (и заново для списка),
  `download.py`. Проводник: клиент шлёт номер папки и путь внутри; скрытое и секретное проверяется на каждой части.
  «Открыть» и «Показать в папке» — только `require_open` (этот ПК, права `files` и `apps`), типы `OPEN_TYPES`.
- «Поделиться» — только `/api/share`: Gemini без инструментов, не роль `user`, чат помечен до чтения (`foreign_result`).
  `semantic`: текст — только в локальную Ollama; модели — одни пути, отрывки — пользователю мимо неё (`for_user`).
- Разговор — только `/api/voice` (`/api/voice/pause` — лишь длина паузы: Vosk на ПК, без Gemini, чата и записи), подтверждения только кнопкой; после ухода, тишины и ошибки микрофон сам не включается.
  Пока звучит ответ, микрофон лишь замечает речь (`Barge`, `BargeIn`), звук не хранится; вслух — только ответ разговора, а «Джарвис» на паузе:
  окно включает микрофон после `ready` (`wake.pause`), пауза истекает сама, ставит её лишь этот ПК (`api/local.py`).
- Права и питание модель не меняет; `screen`, `mic`, `vision_screen` включает лишь `is_local`. Локальные адреса закрыты: `web.py`, `open_url`.
  Показ экрана на телефоне — не инструмент: `api/screen.py` по кнопке, право `screen`; не на диск (кроме «Сохранить»), не в чат и Gemini.
- Vision: изображение — в Gemini лишь с сообщением пользователя (до него черновик), чат `tainted`+`private` ДО модели; байты — только
  `vision/` (DPAPI), в чате и SQLite — метаданные; формат по содержимому, метаданные стираются. `look_at_screen` без кнопки — лишь при
  «экран» в фразе; авто-чаты и Proactive изображений не видят; задача хранит только id.
- Задача — тот же `Agent.run` и каталог (`mode`, `starts_task`), без своих прав; цель — слова пользователя ролью `user`, план —
  `model`. `start_task` — первым вызовом, после чужого текста — кнопка; переходы — `TRANSITIONS`, итог решает код. Намерение
  `Tool.changes` — до действия, `started` — в потоке; сделанное и отклонённое не повторяется, неизвестное — кнопкой. Кнопка
  задачи — через `gate` (статус, намерение) и `Agent.execute`. Ответ задаче — только явно. `set_trust` сливает.
- Интеграции: всё выключено; `registry.require` (подключено, scope, право) — при вызове и кнопке. Токены — только `credentials`,
  не модели и клиентам; вход — `require_local`. Изменение — `confirm=always`, заморозка с `_bind` и отпечатком; чтение — `untrusted`,
  `private`. MCP — только `mcp.json`, абсолютный путь, без оболочек и установщиков; без кнопки лишь отмеченное `read`.
- Инструмент выполняет только `Agent.execute`: ресурс (`resources.py`) держит поток до конца функции, таймаут его не отпускает.
- Live: только по действию пользователя, одна сессия, WebSocket по одноразовому билету (ключ не в URL), лимиты и учёт
  `live_usage`; возобновление — только после GoAway, не больше `MAX_RESUMES`, вызовы не повторяются. Инструменты — только `Agent.live_call` (набор `LIVE_TOOLS`), Command — лишь
  транскрипция речи пользователя; права `live_audio`/`live_camera`/`live_screen` раздельны; звук и кадры не хранятся.
  Vision: без DPAPI — только память; право `vision` проверяется перед каждой отправкой (`GeminiClient.before_send`).
- Studio и Research: модель даёт только структуру (`studio/spec.py`), код не выполняется, формулы — белый список; файл —
  свободное имя, `guard.check_change`, без затирания, путь наружу не отдаётся. Источники исследования пишет код (`core/research.py`).
- Автоматизация — только согласием (кнопка `create_automation` с конфигурацией или форма после предпросмотра), правка — новое. В запуске
  `Command` пустой, `Tool.changes` — свежей кнопкой; без `start_task` и автоматизаций; событие — данные; `fire_key` в транзакции; бюджет Gemini.
- Computer Use: только `computer_*` через `Agent.execute` и окна из `ComputerUse.kind` (каталог, браузер, «Параметры»;
  не guard, не Джарвис, не UAC/вход). Существенное по имени, Enter-отправка, чужой текст — кнопка; пароли не читаются и не вводятся,
  CAPTCHA/2FA — пользователь. Точка снимка — лишь после сверки окна и участка. Ручной ввод с телефона — `remote_control` и перехват.
