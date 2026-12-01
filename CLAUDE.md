# Джарвис: голосовой ИИ-ассистент для Windows
Сервер FastAPI + Gemini на ПК, веб (`fronted/`), Android (`android/`). Для пользователя — `server/README.md`, API —
`server/API_CONTRACT.md`.

## Не читать и не трогать
`server/.env`, `server/config.json`, `server/data.db`, `server/permissions.json`, `server/gist_id.txt`
(секреты и данные), `server/browser-profile/` (огромный профиль Edge), `.venv/`, `models/`, `*.log`,
`backup_*/`, `android/jarvis.keystore`. Значения ключей не печатать.

## Запуск (из `server/`)
- Окно: `start.bat` или `pythonw app.pyw` (так же делает ярлык автозапуска, файл не перемещать). Только сервер:
  `.venv\Scripts\python -m uvicorn main:app --host 127.0.0.1 --port 8000`
- Тесты: `.venv\Scripts\python test_server.py`, `test_agent.py`, `test_features.py` — **отдельными
  процессами** (разное окружение). Квоту, настоящие данные и системные папки не трогают.
- APK (только с разрешения пользователя, нужен ключ): `wsl -d Ubuntu -- sh android/build.sh`. Без ключа проверять
  `javac` и dex; определение паузы — `android/test/VadTest.java`.

## Структура `server/`
```
main.py, app.pyw     тонкие входы: сервер и окно
assistant/
  config.py          все настройки: Settings (.env), PcConfig/AppSpec/DownloadConfig (config.json)
  container.py       build(): сборка и связи; Container.start/stop: жизненный цикл
  desktop.py         сервер в потоке + окно Edge; закрытие окна не выключает, выключает «Выход» в трее
  tray.py, instance.py  значок (pystray); один экземпляр: повторный запуск лишь просит открыть окно
  errors.py, logs.py ToolError (текст пользователю), ApiError (HTTP), журнал
  core/
    tool.py          Tool: описание и правила одного инструмента; current_chat. style.py — вид ответов, числа цифрами
    policy.py        Trust и Policy: права, когда нужна кнопка
    command.py       что пользователь велел сам: глагол и цель в его словах
    agent.py         цикл модель -> инструмент, выполнение по кнопке, инструкция модели
    pending.py       действия, ждущие кнопки; share.py — пересказ и перевод присланного
    conversation.py  история чата, блокировки, голос; journal.py — сводка действий для следующих сообщений
  tools/             catalog.py (список), guard.py (системные пути и запрещённые программы), apps, windows
                     (+клавиатура), win32, files (папки, чтение), fileops (изменение), recycle (корзина),
                     download (белый список), shelf («Файлы»), info, web, youtube (субтитры), hardware, volume
  services/          gemini, tunnel (cloudflared+gist), wake (Vosk), speech (Speaker: голос ПК и «стоп»),
                     scheduler, power, child_process, screen (снимок экрана по кнопке)
  storage/           db, chats, notes (+напоминания), permissions, shelf
  api/               app (middleware, ошибки), chat, share, shelf, sync (/api/state), actions, screen, speech, deps
```
Зависимости: `api → container → core/tools/services → storage → config`.
## Как добавить
- **Инструмент:** функция в `tools/`, запись `Tool` в `tools/catalog.py`. Флаги: `permission`, `also_needs`,
  `untrusted` (чужой текст), `private` (личные данные), `confirm`, `safe`, `opens_url`; `verbs` + `targets` —
  что должно прозвучать в команде, чтобы после чужого текста обойтись без кнопки; `journal` — какие аргументы
  попадут в журнал действий (только пути, имена, параметры).
- **Настройку:** поле в `Settings`, чтение в `get_settings()`, строка в `.env.example`.
- **Эндпоинт:** `api/`, `API_CONTRACT.md` и тест; сервисы — `deps.py: Services`. **Таблицу:** `storage/db.py: SCHEMA`.
## Правила
- Окружение читает только `config.py` (исключение — системные пути Windows). После чтения ключи удаляются из `os.environ`.
- Ошибка пользователю — `ToolError`; лог — `getLogger(__name__)`, без `print`; блокирующее в `async` — `to_thread`.
- У каждого внешнего вызова таймаут. Gemini не повторять (квота); ретраи только для безопасных GET.
- Фоновый поток или процесс обязан останавливаться в `Container.stop()` (потоки программы с окном — в
  `desktop.py`). Служебный процесс — через `child_process.bind_to_parent`; программы пользователя так не привязывать.
- Имена полей API, таблиц, файлов данных и переменных `.env` не менять: на них телефон и веб.
  Клиенты обязаны работать и со старым сервером. Один процесс, без `--workers`.
- COM-объекты отпускать до `CoUninitialize`; у обработчиков COM нужен параметр `this`, иначе код отказа теряется.
- Ассистент делает только названное в текущей команде: новое поведение «от себя» не добавлять.
- Разметка — набор из `core/style.py` (и в `markup.js`, `Markup.java`, `speech.plain_speech`): без HTML и ссылок;
  слова пользователя и текст у кнопки подтверждения не размечать.
## Безопасность (не ослаблять)
- Списки в `guard.py` зашиты в код, настройкой не снимаются. Любое создание, изменение, перемещение, удаление и
  открытие — через `guard.check`/`check_change` (и по тексту, и по настоящему пути), запуск — `check_program`.
- Файлы — только через `Folders.locate`, программы — только через `AppCatalog.get`. Из `folders` ничего не запускается.
- Удаление и замена — только через `recycle.to_bin`. Существующее молча не затирается.
- Скачивание — только `download.py`: https, белый список на каждом редиректе, проверка до и во время загрузки.
- Без кнопки: программы из `config.json`, файлы в `folders`, белый список. Ввод текста, отправка файлов, закрытие
  чужих окон — кнопка всегда. После чужого текста без кнопки — лишь названное пользователем (`Command`).
- Журнал действий собирает код: без результатов, текстов ошибок и файлов, запросов и заголовков окон. В контекст —
  только с ролью `model`: `Command` не должен принимать его за слова пользователя.
- `Trust.observe()` — ДО выполнения. Право проверяется при вызове и ещё раз при нажатии «Разрешить».
- Снимок экрана — не инструмент: только `api/screen.py` по кнопке, право `screen` (выключено) и `config.json`.
  Не на диск (на телефоне — лишь по кнопке «Сохранить»), не в чат, не в Gemini.
- «Файлы» — не инструмент: `api/shelf.py` по действию пользователя; `safe_file` (и заново для списка), `download.py`.
- Присланное через «Поделиться» — только `/api/share` (не `/api/chat`): Gemini без инструментов, не роль `user`,
  чат помечен до чтения; такая заметка метит чат при чтении (`foreign_result`).
- Разговор в Android — только `/api/voice`, подтверждения только касанием. Пока открыт `VoiceActivity`, телефон сам
  ничего не произносит (микрофон принял бы это за команду); после ухода, тишины и ошибки микрофон сам не включается.
- Права и питание модель менять не может. `web.py`: локальные адреса закрыты, проверяется и адрес соединения.
