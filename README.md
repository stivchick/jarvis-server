# Джарвис

Голосовой ИИ-ассистент для Windows. Сервер на FastAPI и Gemini работает на компьютере,
управлять им можно из окна на ПК, из браузера и из приложения на Android.

Что умеет: отвечает голосом и текстом, ищет в интернете, подсказывает погоду, ведёт заметки и
напоминания, запускает разрешённые программы, работает с файлами в разрешённых папках, скачивает
файлы с сайтов из белого списка, откликается на слово «Джарвис». По кнопке в приложении показывает
снимок экрана ПК (по умолчанию выключено).

## Что понадобится

- Windows 10 или 11 (без управления ПК сервер запускается и на Linux или macOS).
- [Python](https://www.python.org/downloads/) 3.10 или новее. При установке отметьте «Add python.exe to PATH».
- Ключ Gemini API из [Google AI Studio](https://aistudio.google.com/apikey).
- Для доступа с телефона: `cloudflared` и токен GitHub с единственным правом `gist` (необязательно).

## Установка и запуск

```powershell
git clone https://github.com/stivchick/jarvis-server.git
cd jarvis-server\server
.\install.bat
```

`install.bat` создаёт окружение `.venv`, ставит зависимости из `requirements.txt`, создаёт `.env` и
`config.json` из образцов, если их ещё нет, создаёт папку `Documents\Assistant` и открывает `.env` в Блокноте.

1. В `.env` заполните две обязательные переменные:
   - `GEMINI_API_KEY` — ключ Gemini;
   - `API_ACCESS_KEY` — ваш секрет для клиентов, не короче 24 символов. Сгенерировать:
     `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

   Остальные переменные можно оставить пустыми: их описание есть в [`server/.env.example`](server/.env.example).
2. В `config.json` проверьте разрешённые папки и программы (в путях пишите `/`).
   Без этого файла управление ПК выключено и остаётся только голосовой чат.
3. Запустите `start.bat` (не от имени администратора). Откроется окно ассистента, а в трее появится
   значок. Закрытие окна ассистента не выключает: для этого есть «Выход» в меню значка.

### Только сервер, без окна

Из папки `server`:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
notepad .env
.venv\Scripts\python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Веб-клиент откроется на http://localhost:8000, проверка сервера — http://127.0.0.1:8000/health.
`copy` заменит уже существующий `.env`, поэтому при повторной настройке эту строку пропустите.

### Тесты

Настоящий ключ не нужен, квота не расходуется. Запускайте каждый файл отдельно, из папки `server`:

```powershell
.venv\Scripts\python test_server.py
.venv\Scripts\python test_agent.py
.venv\Scripts\python test_features.py
.venv\Scripts\python test_memory.py
.venv\Scripts\python test_tasks.py
.venv\Scripts\python test_proactive.py
.venv\Scripts\python test_integrations.py
.venv\Scripts\python test_mcp.py
.venv\Scripts\python test_vision.py
```

## Структура папок

```
server/                 сервер и окно для ПК
  main.py, app.pyw        точки входа: сервер и окно
  assistant/
    config.py             все настройки: .env и config.json
    container.py          сборка частей, запуск и остановка
    desktop.py            сервер в отдельном потоке и окно Edge
    tray.py, instance.py  значок в трее; защита от второго запуска
    core/                 цикл «модель → инструмент», права, подтверждения, разговор
    tools/                инструменты: программы, окна, файлы, корзина, скачивание, веб, защита
    services/             Gemini, туннель, слово «Джарвис», озвучка, планировщик, питание
    integrations/         Google (OAuth, Gmail, Календарь, Диск, Документы), GitHub, MCP-клиент
    storage/              база SQLite: чаты, заметки, напоминания; разрешения
    api/                  HTTP-эндпоинты
  test_*.py               тесты
  .env.example            образец переменных окружения
  config.example.json     образец списка папок и программ
  mcp.example.json        образец списка MCP-серверов
fronted/                веб-клиент: HTML, CSS и JavaScript без сборки
android/                приложение для Android (Java, сборка без Gradle)
CLAUDE.md               правила проекта и безопасности для разработки с Claude Code
```

## Подробная документация

- [`server/README.md`](server/README.md) — возможности, доступ с телефона, `config.json`, защита, частые ошибки.
- [`server/API_CONTRACT.md`](server/API_CONTRACT.md) — контракт API.
- [`server/TASKS.md`](server/TASKS.md) — сложные задачи: план, шаги, кнопки, бюджет, перезапуск.
- [`server/PROACTIVE.md`](server/PROACTIVE.md) — автоматизации, мониторинг, уведомления, фоновая доставка на телефон.
- [`server/INTEGRATIONS.md`](server/INTEGRATIONS.md) — Google и GitHub: настройка, права, безопасность.
- [`server/MCP.md`](server/MCP.md) — MCP-серверы: `mcp.json`, граница доверия, лимиты.
- [`server/VISION.md`](server/VISION.md) — изображения, экран ПК и камера телефона: права, хранение, безопасность.
- [`fronted/README.md`](fronted/README.md) — веб-клиент.
- [`android/README.md`](android/README.md) — приложение для Android и сборка APK.

## Сборка APK

Выполняется в Linux или WSL, нужные пакеты перечислены в начале `android/build.sh`.
Скопируйте `android/.env.example` в `android/.env` и задайте `KEYSTORE_PASSWORD`, затем из корня проекта:

```powershell
wsl -d Ubuntu -- sh android/build.sh
```

Обновить уже установленное приложение можно только сборкой с тем же `android/jarvis.keystore`.
Если файла нет, скрипт создаст новый ключ.

## Чего нет в репозитории

Эти файлы не загружаются в git, потому что в них секреты и личные данные: `.env`, `config.json`,
`data.db`, `permissions.json`, `gist_id.txt`, профиль браузера, журналы, модели распознавания,
`.venv`, резервные копии, ключ подписи `jarvis.keystore` и готовый APK.

Репозиторий не заменяет резервную копию: ключ подписи и свои настройки храните отдельно.

## Безопасность

- Не коммитьте `.env` и ключи, никому не пересылайте `.env` и `config.json`.
- Туннель открывает сервер в интернет, поэтому `API_ACCESS_KEY` должен быть длинным и случайным.
- Системные папки и опасные программы запрещены прямо в коде (`server/assistant/tools/guard.py`).

## Порядок работы с репозиторием

Перед работой — `git pull`. После работы — коммит с понятным сообщением и `git push`.
