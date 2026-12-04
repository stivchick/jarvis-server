# API_CONTRACT — голосовой AI-ассистент

## Эндпоинт
`POST /api/voice`, `Content-Type: multipart/form-data`

## Заголовки
`X-API-Key: <секретный_ключ>` — обязательный, сверяется с переменной окружения `API_ACCESS_KEY`.

## Тело запроса
| Поле | Обязательное | Описание |
|---|---|---|
| `audio` | да | файл `audio/webm`, `audio/ogg`, `audio/wav` или `audio/mp4` |
| `session_id` | нет | id чата; без него история не сохраняется |

## Успешный ответ — HTTP 200
```json
{
  "transcript": "распознанный текст запроса пользователя",
  "reply_text": "ответ ассистента",
  "reply_audio_base64": null
}
```
`reply_audio_base64` — `null` или base64 MP3/WAV, если включена озвучка.

Этим же адресом пользуется голосовой разговор в Android и в окне на ПК: по одной фразе в `audio/wav` (16 кГц, моно). Пустой
`transcript` значит, что речь не распознана и в чат ничего не записано.

### Конец фразы: `POST /api/voice/pause`
Тело — `audio/wav` (16 кГц, моно, 16 бит, не длиннее 4,5 с): последние секунды речи перед паузой. Ответ `{"state": "done"}`:
`done` — мысль закончена, `more` — нет, `unknown` — неясно (или нет модели Vosk). Клиент меняет по нему только длину
паузы: 1,5, 3 и 2 с. Распознаёт Vosk на ПК; ни Gemini, ни чат, ни инструменты не участвуют, звук не хранится.
400 — отрывок слишком длинный. У прежнего сервера адреса нет (404): пауза 2 с.

## Ошибки
JSON вида `{"detail": "..."}`:
- 401 — неверный `X-API-Key`
- 429 — превышен лимит Gemini API
- 400 / 500 — прочие ошибки

## CORS
Разрешены запросы с любых origin.

## Текст: `POST /api/chat`
JSON `{"message": "до 4000 символов", "session_id": "..."}`. Ответ той же формы, что у `/api/voice`
(`transcript` равен присланному тексту). История по `session_id` общая с голосом.

## Подтверждения и файлы
В ответе может быть `confirm: [{"id": "...", "text": "..."}]` — действия, ждущие кнопки. `text` — то, что
выполнится, с аргументами; если в них сведения из долговременной памяти, в конце отдельная строка об этом.

- `POST /api/confirm`, JSON `{"id": "...", "approve": true}` → `{"reply_text": "...", "files": [{"id","name","size"}]}`;
  у `/api/chat` и `/api/voice` тоже может быть `files` (`send_file` без кнопки, server/FILES.md): у записи ещё
  `kind`, `source: "pc"`, `transfer` (номер в истории передач); то же сохраняется в `messages[].files`;
  у кнопки задачи ещё `task_id` — задача после решения продолжается сама.
- `GET /api/files/{id}` → файл. Ссылка одноразовая, действует 10 минут.
- Новое поле `studio: [card]` (у `/api/chat`, `/api/voice`, `/api/confirm` и в `messages[].studio`) — карточки
  созданных материалов (см. «JARVIS Studio» ниже). Старые клиенты поле не читают.

## JARVIS File Hub: `/api/files/…` (server/FILES.md)
Нужны управление ПК и разрешение `files`; ошибки — 400 с `detail`, у прежнего сервера адресов нет (404).

- `GET /api/files/desktop?sort=name|date|size|type&query=&offset=` — как `GET /api/browse?root=-1`.
- `GET /api/files/recent?days=14&kind=&query=&limit=30` → `{"items": [{"name","size","modified","root","path",
  "desktop","sendable"}]}`.
- Телефон → ПК: `POST /api/files/upload` `{"name","size","root"?,"path"?}` → `{"upload","transfer","name","size",
  "received":0,"chunk","folder"}`; `PUT /api/files/upload/{upload}?offset=N` (тело — байты, до 16 МБ, 413 больше) →
  `{"received"}`; `GET /api/files/upload/{upload}` — сколько принято; `POST /api/files/upload/{upload}/finish`
  `{"sha256"?}` → запись истории и `message` («Файл сохранён на рабочем столе компьютера: …»); `DELETE` — отмена.
- `GET /api/files/transfers?limit=50` → `{"items": [{"id","direction":"to_phone|to_pc","name","saved_name","size",
  "received","status":"ready|downloading|sending|done|cancelled|error","kind","folder","exists","created",
  "updated"}], "chunk", "max_bytes", "max_text", "receive_folder"}`.
- `POST /api/files/transfers/{id}/status` `{"status":"downloading|done|error"}` — клиент после скачивания.
- `GET /api/files/received?since=UNIX` — полученные за 15 минут, для уведомления окна на ПК.
- Только окно на ПК (`require_open`): `POST /api/files/transfers/{id}/open` и `/reveal`.
- `PUT /api/files/settings` `{"receive_folder": "desktop|путь разрешённой папки"}` → `{"receive_folder","folder"}`.

## Профиль: `/api/profile` (server/INTELLIGENCE.md)
`GET /api/profile` → `{"prefs": [{"key","title","value","options","titles"}], "aliases": [{"alias","kind","target"}],
"alias_kinds", "projects": [...], "project_fields", "quick": [{"id","label","action","target"}], "quick_actions",
"suggestions": [{"label","action","target","count"}]}`. Изменения — см. INTELLIGENCE.md; ошибки — 400 с `detail`.

## Разметка ответов
`reply_text` и `text` сообщений `assistant` и `note` могут содержать ограниченную разметку: `## заголовок`,
`- пункт`, `1. шаг`, `**жирный**`, `` `код` ``, строку-разделитель `───` и блок схемы между строками ```` ``` ````.
Клиент показывает её без HTML и ссылок (или как обычный текст) и убирает значки перед озвучкой.

Запуск сценария отвечает как одно действие: в `confirm` может быть несколько шагов, в `reply_text` после кнопки — итог
каждого шага строками.

Поиск по смыслу дописывает в чат сообщение `note` с отрывками: в `reply_text` и в контекст модели они не попадают. Без
`session_id` отрывков нет.

## Вкладка «Файлы»
Только по явному действию пользователя; у модели такого инструмента нет. Нужны управление ПК и разрешение
`files`, для ссылки ещё `browser`.

- `POST /api/shelf`, JSON `{"source": "имя, путь или ссылка https", "session_id": "..."}` → `{"message": "..."}`.
  Точный файл добавляется в список. Если это слова из имени, приходит ещё `matches: ["полный путь"]` и ничего не
  добавляется: клиент повторяет запрос с выбранным путём. Ссылка скачивается на ПК по правилам белого списка и
  попадает в список после загрузки. Если загрузка дольше 40 секунд, ответ приходит раньше, а итог — сообщением
  `note` в чат `session_id` (без него или если такого чата ещё нет — в последний). Файлы только из `folders`, типы как у отправки, до `TRANSFER_MAX_MB`.
- `POST /api/shelf`, JSON `{"root": 0, "path": "Отчёты/итог.pdf"}` (как у `/api/browse/link`, `root` -1 — рабочий
  стол) → `{"message": "Добавлено: …"}` — «Отправить на телефон» из проводника окна на ПК: файл появляется в
  `shelf`, телефон скачивает его в «Файлы → Недавние». Путь проверяется заново.
- `POST /api/shelf/{id}/open` и `/api/shelf/{id}/reveal` → `{"ok": true}` — открыть файл из списка или показать его в
  папке. Условия те же, что у `/api/browse/open`.
- `POST /api/shelf/{id}/link` → `{"id": "...", "name": "...", "size": 0}` — новая одноразовая ссылка для
  `GET /api/files/{id}`. Файл проверяется заново.
- Ошибки: 400 с `detail`. У прежнего сервера этих адресов и поля `shelf` нет (404).

### Проводник
Тоже только по действию пользователя; нужны управление ПК и разрешение `files`. Полных путей клиент не присылает:
только номер папки `root` и путь внутри неё через `/`.

- `GET /api/browse` → `{"roots": [{"root": 0, "name": "Assistant", "folder": "~\\Documents\\Assistant"}]}` — папки
  из `folders`, которые есть и доступны. Первым может идти `{"root": -1, "name": "Рабочий стол", "desktop": true}`:
  только файлы прямо на рабочем столе; папка на нём — с `root`/`path` разрешённой папки или с `locked: true`.
  Параметр `sort` (`name`, `date`, `size`, `type`); у записей есть `kind` (pdf, document, table, image…).
  `sendable` — тип и размер в пределе `TRANSFER_MAX_MB` (а не прежние 50 МБ); программы и секретные типы не видны.
- `GET /api/browse?root=0&path=Отчёты/2026&query=итог&offset=0` →
  `{"root": 0, "path": "Отчёты/2026", "entries": [{"name": "итог.pdf", "folder": false, "size": 1024,
  "modified": 1764550000, "sendable": true}], "total": 1, "next": null}`. Сначала папки, потом файлы по названию, не
  больше 100; `next` — `offset` следующей части или `null`; `total` — сколько всего подошло. `query` — часть названия
  в этой папке, без вложенных, регистр не важен. `modified` — Unix-время в секундах; у папки `size` 0 и
  `sendable` false. `sendable: false` у файла — больше предела или программа. Отдаются только названия и свойства.
- `POST /api/browse/link`, JSON `{"root": 0, "path": "Отчёты/2026/итог.pdf"}` →
  `{"id": "...", "name": "итог.pdf", "size": 1024}` — одноразовая ссылка для `GET /api/files/{id}`. Путь проверяется
  заново. В список `shelf` файл не добавляется.

Только из окна на самом ПК (поле `local` в `/api/state`) и с разрешениями `files` и `apps`, как у инструмента
`open_file`; иначе 400:

- `POST /api/browse/open`, JSON как у `link` → `{"ok": true}` — открыть файл программой по умолчанию.
- `POST /api/browse/reveal`, JSON как у `link` → `{"ok": true}` — показать файл или папку в Проводнике Windows. Сам
  файл не открывается.
- `GET /api/browse` такому окну показывает ещё файлы, которые можно открыть, но нельзя передать (`.mkv`, `.rar` и
  другие), и добавляет к записям `openable`; у таких файлов `sendable` false. Программы, сценарии, документы с
  макросами и веб-страницы не показываются и не открываются. Ответ остальным клиентам не изменился.

Показываются только папки и файлы типов, которые передаются на телефон. Скрытые (точка в начале, атрибуты «скрытый»
и «системный»), `AppData`, `node_modules`, секретные по названию, системные (`guard`), папка самого ассистента и
ссылки за пределы `folders` не показываются и по пути не открываются; проверяется каждая часть пути, в том числе
настоящего. Ошибки: 400 с `detail`. У прежнего сервера этих адресов нет (404).

## «Поделиться»: `POST /api/share`
Только по кнопке пользователя над присланным (в Android — меню «Поделиться»). Присланное — чужой текст:
**клиент не должен отправлять его через `/api/chat`**, в том числе когда этого адреса нет.

JSON `{"action": "summarize|translate|note|open", "text": "до 20000 символов", "session_id": "..."}` →
`{"reply_text": "..."}`.

- `summarize`, `translate` — пересказ (по-русски) и перевод (на русский; русский текст — на английский).
  Если в `text` одна ссылка и не больше 300 символов вокруг неё, сервер сам читает страницу или субтитры YouTube
  (нужно разрешение `browser`). Длинное читается не целиком, об этом сказано в ответе: страница — первые 12000
  символов, субтитры — до 5 частей для пересказа и 1 для перевода. Gemini вызывается без инструментов. С
  `session_id` ответ дописывается в чат сообщением `note`, а чат помечается как содержащий чужой текст. Реплики
  пользователя при этом не появляется; в контекст модели ответ идёт только от её имени.
- `note` — сохранить `text` в заметки (до 4000 символов). Заметка помечается: когда модель её прочитает, чат
  тоже станет содержащим чужой текст. Gemini не вызывается.
- `open` — открыть на ПК; `text` — ровно один адрес http/https без другого текста, клиент показывает его
  пользователю до нажатия. Нужны управление ПК и разрешение `browser`; локальные адреса закрыты. Gemini не
  вызывается.

Ошибки: 400 — неверный запрос, отказ или выключенное разрешение; 429 и 500 — как у `/api/chat`. У прежнего
сервера адреса нет: он отвечает 404 или 405.

## Память: `/api/memory`
Долговременная память, общая для всех чатов. Только по действию пользователя во вкладке «Память»; тот же слой, что у
инструментов `remember`, `recall`, `forget`. Запись:
`{"id": 1, "text": "...", "category": "projects", "category_title": "Проекты", "created": 1764550000,
"updated": 1764550000, "source": "chat|button|ui", "source_title": "...", "confidence": "...",
"status": "active|outdated", "outdated": false}`; у помеченной устаревшей ещё `newer` — номер новой похожей записи.
Категории: `profile`, `preferences`, `projects`, `facts`, `decisions`, `instructions`, `other`.

- `GET /api/memory?query=&category=` → `{"items": [запись], "categories": {"profile": "О пользователе", …},
  "total": 0}`. Без `query` — все записи категории (или все), новые первыми; с `query` — до 10 найденных по смыслу
  или по словам, лучшие первыми, с полями `score` и `how`.
- `GET /api/memory/{id}` → запись; 404 — нет такой.
- `POST /api/memory`, JSON `{"text": "до 500 символов", "category": "other"}` → `{"saved": true, "id": 1,
  "message": "...", "item": запись}`. Такая же уже есть — `saved: false` и её `id`. Похожие прежние записи
  не меняются, а помечаются устаревшими: они в `similar: [{"id", "text"}]`.
- `PUT /api/memory/{id}`, JSON `{"text": "...", "category": "..."}` (любое из двух) → запись. 404 — нет такой.
- `DELETE /api/memory/{id}` → `{"deleted": 1}`; 404 — нет такой.
- `DELETE /api/memory?category=projects&confirm=true` → `{"deleted": N}` — вся категория, без `category` — вся
  память. Без `confirm=true` — 400: клиент спрашивает пользователя до запроса.

Пользуются вкладки «Память» в окне и в Android (с версии 3.1).

Ошибки: 400 с `detail`. У прежнего сервера адресов нет (404). Контекст чата (сохранённые результаты инструментов и
сводка) — только на сервере: ответы `/api/chat` и `/api/state` не изменились.

## Напоминания
- `GET /api/reminders` → `{"due": [напоминание]}`
- `POST /api/reminders/{id}/done` → `{"ok": true}`. «Готово»: закрывает только это срабатывание, серия
  продолжается. Если срабатывание повторяющегося напоминания ещё не наступило, снимается вся серия: так
  прежние клиенты отменяют напоминания. Повторный вызов и неизвестный номер — тоже `{"ok": true}`.
- `POST /api/reminders/{id}/cancel` → `{"ok": true}`. Отмена: разовое снимается, повторяющееся — вся серия
  (по номеру любого её срабатывания, в том числе уже закрытого). У прежнего сервера этого адреса нет:
  клиент вызывает его только для напоминаний с непустым `repeat`.

Напоминание:
```json
{"id": 1, "text": "...", "due": "ГГГГ-ММ-ДД ЧЧ:ММ", "at": 0, "repeat": "", "series": 0}
```
`repeat` — `""` (разовое), `daily` (каждый день), `weekdays` (пн–пт, праздники не учитываются) или `weekly`
(раз в неделю). `series` — общий номер срабатываний одной серии, `0` у разового. Прежний сервер этих двух
полей не присылает.

Каждое срабатывание серии — отдельное напоминание со своим `id`, `id` и `at` не меняются. Сервер заводит
7 будущих срабатываний вперёд, чтобы клиент мог поставить на них будильники. Из наступивших в серии
остаётся одно, самое свежее: новое заменяет неотмеченное прежнее, а после простоя компьютера пропущенные
не накапливаются. Повтор идёт по местному времени компьютера.

Все `/api/*` требуют `X-API-Key`.

## Синхронизация
`GET /api/state?chat=ID` →
```json
{
  "chats": [{"id": "...", "title": "...", "updated": 0}],
  "chat": "ID показанного чата",
  "max_chats": 10,
  "messages": [{"id": 1, "role": "user|assistant|note", "text": "...", "confirm": [], "files": []}],
  "shelf": [{"id": 1, "name": "...", "size": 0, "folder": "~\\Documents", "sendable": true}],
  "reminders": {"due": [{"id": 1, "text": "...", "due": "...", "at": 0, "repeat": "", "series": 0}], "upcoming": []},
  "permissions": {"browser": true, "apps": true, "files": true, "mic": false, "power": true, "screen": false},
  "permission_titles": {"browser": "..."},
  "local": false,
  "pc_control": true,
  "jarvis": "статус",
  "tunnel": {"url": "", "gist_id": "", "error": "", "enabled": false},
  "speech": {"rate": 1.4, "stop_id": 1764550000000, "stopped_ago": 2.5},
  "voice": {"follow_up": 8},
  "alerts": [{"id": 1764550000000, "text": "Температура видеокарты 85°.", "at": 1764550000}],
  "system": {"cpu_percent": 42.0, "ram_percent": 68.0, "disk_percent": 72.0},
  "quick": [{"id": "...", "label": "Телеграм", "action": "app", "target": "telegram"}],
  "file_hub": {"desktop": true, "max_bytes": 1073741824}
}
```
`reminders.upcoming` идёт по времени: ближайший раз каждого напоминания (не больше 20 напоминаний) и
следующие повторы этих серий, всего не больше 60 записей. В списке для пользователя серию достаточно
показать один раз (по `series`), будильники нужны на все записи.

`shelf` — список вкладки «Файлы», сначала свежие, не больше 50: добавленные пользователем, отправленные по
кнопке и скачанные. `sendable: false` — файл есть на ПК, но на телефон не передаётся (тип или размер). Пустой без
управления ПК или разрешения `files`.

`voice.follow_up` — сколько секунд после ответа разговор ждёт продолжения. `alerts` — сработавшие триггеры за сутки, не
больше 20; `id` только растёт, в том числе после перезапуска. Клиент показывает каждое один раз и голосом не читает: это
делает компьютер. У прежнего сервера этих полей нет.

`quick` — быстрые кнопки пользователя, `file_hub` — есть ли рабочий стол и предел файла (server/FILES.md,
INTELLIGENCE.md). У прежнего сервера полей нет.

`system` — нагрузка ПК для главного экрана; `disk_percent` — системный диск, `null`, если не прочитан.

`tasks` — до 3 последних задач показанного чата, новые первыми (вид — как у `GET /api/tasks/{id}`, без `events`). У
прежнего сервера поля нет, при `TASKS=0` — пустой список.

`messages[].images` (JARVIS Vision) — изображения сообщения: `[{"id", "number", "width", "height", "source",
"status"}]`, без пикселей. `status`: `sent` (доступно), `expired`, `deleted`, `discarded`; картинку клиент берёт
`GET /api/vision/attachments/{id}?session_id=`. У прежнего сервера поля нет.

## Сложные задачи: `/api/tasks`
Подробно — `TASKS.md`. Ответ `/api/chat` и `/api/voice`, который завёл задачу или относится к ней (сообщения «Задача: …»,
«отмени задачу», ответ на её вопрос), содержит необязательные `task_id` и `task_status`; `reply_text` понятен и без них.
Итог задачи появляется в чате сообщением `assistant` с полем `task`, кнопки её действий — сообщением `note` с `confirm`.

- `POST /api/tasks`, `{"message": "...", "session_id": "..."}` — явный запуск (как «Задача: …»; без `session_id` — новый
  чат) → `{"chat", "reply_text", "task"}`. 409 — в чате уже есть незавершённая задача или их слишком много.
- `GET /api/tasks?chat=ID&limit=20` → `{"tasks": [...]}`, новые первыми.
- `GET /api/tasks/{id}?after=N` → задача и события с номером больше `N` (не больше 50): `events: [{"id","at","kind",
  "text"}]`, `next` — номер последнего; его и передавать в следующий раз.
- `POST /api/tasks/{id}/pause|resume|cancel` → задача. 409 — так сейчас нельзя (текст в `detail`).
- `POST /api/tasks/{id}/input`, `{"text": "...", "question": 2}` (до 1000 символов) — ответ на вопрос задачи → задача.
  `question` — `question_id` из задачи; ответ на прежний вопрос отклоняется (409). Без него — к текущему вопросу.
- Текстом и голосом ответ задаче — только сообщением «Ответ задаче: …» (или «Ответ на вопрос задачи: …»); остальное
  — обычный диалог.

Задача:
```json
{"id": "a1b2c3", "chat_id": "...", "title": "...", "goal": "...", "status": "running", "status_title": "выполняется",
 "created": 0, "updated": 0,
 "steps": [{"title": "...", "status": "done|failed|skipped|pending", "result": "...", "basis": "actions|model|"}],
 "current": 1, "done": 1, "plan_version": 1, "reason": "", "result": "", "question": "", "question_id": 0,
 "confirm": [{"id": "...", "text": "..."}], "actions": ["pause", "cancel"], "stopping": "",
 "budget": {"model": 3, "model_max": 16, "tools": 2, "tools_max": 30, "seconds": 12, "seconds_max": 240}}
```
`status`: `queued`, `planning`, `running`, `waiting_confirmation`, `waiting_input`, `paused`, `interrupted`, `completed`,
`partial`, `failed`, `cancelled`. `basis` шага — чем он подтверждён: удачными действиями или только оценкой модели.
`confirm` непуст только в `waiting_confirmation`, пока по кнопке ничего не выполняется. `actions` — что можно нажать сейчас (`input` — ответить на `question`). `stopping` —
`pause` или `cancel`, пока заканчивается уже начатое действие. `current` — номер шага с 0, `null` у завершённой. Процент
выполнения сервер не считает. Аргументы инструментов, отметки доверия и рассуждения модели не отдаются.

## Пауза слова «Джарвис»
Пока в окне на ПК открыт голосовой разговор, прослушивание слова «Джарвис» стоит на паузе: иначе одну фразу услышали
бы оба. Разрешение `mic` не меняется, на диск ничего не пишется. Только с самого компьютера (см. `local`), иначе 400.

- `POST /api/wake/pause`, JSON `{"id": "8–64 знака: латиница, цифры, -"}` → `{"ready": true, "seconds": 15}`. Берёт или
  продлевает паузу на `seconds`. `ready: false` — «Джарвис» ещё держит микрофон, выполняет команду или говорит, либо звучит триггер (или
  окон с паузой уже 8): клиент повторяет запрос и до `ready: true` свой микрофон не включает. Фраза, которую
  «Джарвис» в этот момент записывал, не выполняется.
- `POST /api/wake/resume`, JSON `{"id": "..."}` → `{"ok": true}`. Без продления и без этого вызова пауза истекает сама.
- В `/api/state` поле `local` — запрос пришёл из окна на этом же компьютере. Сервер решает это сам: соединение с
  127.0.0.1 или ::1, `Host` — localhost, нет заголовков посредника (туннель), `Origin` свой или отсутствует. У
  прежнего сервера этих адресов (404) и поля нет.

## Озвучка
- `POST /api/tts/stop` → `{"ok": true, "rate": 1.4, "stop_id": N, "stopped_ago": 0.0}`. Сразу обрывает голос на ПК.
  Генерацию и текст ответов не трогает: ответы, запрошенные до команды, приходят, но не озвучиваются.
- `GET /api/tts/wait?seen=N` → `{"rate", "stop_id", "stopped_ago"}`. Отвечает, как только `stop_id` станет больше
  `seen`, иначе через 2,5 с. Нужен клиенту, пока у него звучит речь.
- В `/api/state` поле `speech`: `rate` — скорость речи для клиента (1 — обычная), `stop_id` — номер последней
  команды «стоп» (0 — не было; только растёт, в том числе после перезапуска), `stopped_ago` — сколько секунд
  назад (или `null`). Увидев `stop_id` больше известного, клиент гасит всё, что запрошено раньше этого момента.

## Чаты и разрешения
- Хранятся 10 чатов; когда появляется одиннадцатый, самый давний удаляется. `/api/state` сообщает это число полем
  `max_chats`; прежний сервер его не присылает и хранит 3.
- Чат создаётся с первым сообщением: клиенту достаточно придумать новый `session_id` и прислать его в `/api/chat`
  или `/api/voice`. Пока ответа нет, чата в `/api/state` нет (на незнакомый `chat` сервер отдаёт последний —
  клиент с пустым чатом на это не переключается). Если запрос не удался, чат не создаётся; исключения — когда в
  разговор уже попали чужой текст или личные данные (отметки должны сохраниться) и неудачное «Поделиться».
  Удалённый во время ответа чат не появляется снова.
- `POST /api/chats` → `{"id": "..."}` — для прежних клиентов. Если уже есть нетронутый пустой чат, возвращается он,
  новый не создаётся.
- `DELETE /api/chats/{id}` → `{"ok": true}`. Удаляет переписку; неизвестный id — тоже `{"ok": true}`.
- Память: модель получает всю сохранённую беседу этого чата и только её — до `HISTORY_MAX_MESSAGES` (200) сообщений
  и `HISTORY_MAX_CHARS` (40000) знаков вместе с журналом действий; самое старое отбрасывается, последний вопрос с
  ответом остаётся всегда. Отметки о чужом тексте и личных данных хранятся отдельно и от обрезки не зависят.
  `messages` в `/api/state` — по-прежнему последние 60.
- `PUT /api/permissions`, JSON с любыми из `browser`, `apps`, `files`, `mic`, `power`, `screen`, `vision`,
  `vision_screen`, `vision_keep` (true/false) → все значения. Включить `screen`, `mic` и `vision_screen` можно
  только из окна на самом ПК (`local`), иначе 400 с `detail`, и
  тогда не меняется ничего из запроса. Выключить их можно откуда угодно. Прежний сервер включал их отовсюду.

## Экран ПК
Только по явному действию пользователя в клиенте. Нужны разрешение `screen` (по умолчанию выключено) и
управление ПК (`config.json`). Снимок не сохраняется на диск, не попадает в чат и не отправляется в Gemini;
у модели такого инструмента нет. Анализ экрана моделью — отдельно: JARVIS Vision, право `vision_screen`.

- `GET /api/screen/monitors` → `{"monitors": [{"id": 1, "width": 1920, "height": 1080, "primary": true}]}`.
  Основной первым, остальные слева направо. Экран при этом не снимается.
- `POST /api/screen`, JSON `{"monitor": 1}` → один снимок этого монитора: `image/jpeg`, `Cache-Control: no-store`.
- Ошибки: 400 — разрешение или управление ПК выключено, неверный запрос; 500 — такого монитора нет или экран
  снять не удалось (например, компьютер заблокирован). У прежнего сервера этих адресов нет (404).

## Питание
- `POST /api/power`, JSON `{"action": "shutdown"}` → `{"ok": true, "delay": 30}`;
  `{"action": "cancel"}` → `{"ok": true}`. Нужно разрешение `power`.
- В `/api/state` поле `wake`: `[{"name": "Ethernet", "mac": "AA-BB-...", "ip": "192.168.0.2"}]`.

## Адрес в gist
Файл `jarvis-server.json`: `{"url": "https://...", "updated": 1700000000, "signature": "..."}`,
где `signature` — hex HMAC-SHA256 от строки `url\nupdated` с ключом `API_ACCESS_KEY`.

## Автоматизации: `/api/automations` (server/PROACTIVE.md)
Без `PROACTIVE=0`. Клиент шлёт только поля конфигурации — те же, что у инструмента модели `create_automation` — и
выбор действия; статусы, бюджеты, согласие и ключи запусков решает сервер. Лишние поля — 400.

Поля: `kind` (`task`|`monitor`|`digest`), `title`, `goal` (task); `source` (`page`|`search`|`gmail`|`github`|`drive`|
`calendar`), `url`, `query`, `mode` (`change`|`below`|`above`), `anchor`, `value`, `unit` (`₽`, `$`, `€`, `%`…),
`initial`, `repo` (`владелец/имя`), `watch` (`commits`|`issues`|`pulls`|`runs`), `ref`, `file` (id файла Диска),
`span` (`today`|`tomorrow`|`week`) (monitor); `parts` (`reminders`, `pc`, `weather`, `calendar`, `gmail`), `city`
(digest); запуск — `when` (ГГГГ-ММ-ДДTЧЧ:ММ) или `in_minutes` (один раз), `every` (`daily`|`weekdays`|`weekends`|`days`|
`weekly`|`monthly`|`interval`) с `at` (ЧЧ:ММ), `days` (`mon`…`sun`), `day`, `hours`, или `event` (`download`|`reminder`|
`task`) с `target`; `until` (ГГГГ-ММ-ДД), `tz` (`local` или `UTC+03:00`), `misfire` (`grace`|`latest`|`skip`),
`only_changes`.

- `POST /api/automations` без `confirm` (или `false`) → `{"preview": {"title", "items": [{"name", "value"}],
  "first_at"}}`, ничего не сохраняется. С `"confirm": true` → `{"automation": {...}, "created": true}`; повтор с тем же
  `request_id` → та же автоматизация, `"created": false`. Ошибка проверки — 400 с `detail`.
- `GET /api/automations` → `{"automations": [...], "enabled": true, "usage": {"model", "model_max", "tasks",
  "tasks_max", "web", "web_max", "active_max"}}`.
- `GET /api/automations/{id}` → автоматизация и `runs` (последние 10).
  Автоматизация: `id, title, request, kind, kind_title, what, when, tz, status` (`active`|`paused`|`done`|`expired`|
  `attention`), `status_title, reason, next_at, last_at, version, consent {by, at}, expires, only_changes, misfire,
  chat_id` (служебный чат или пусто), `form` (поля для изменения), `last` и `running` (запуск: `id, status, status_title,
  origin, planned, created, finished, task_id, reason, result, model, tokens`; у `running` ещё `task_status`,
  `task_status_title`), у мониторинга — `monitor {checked, errors, error, retry_at, value}`.
- `PATCH /api/automations/{id}` — те же поля и `version` (обязательно); без `confirm` — предпросмотр, с ним — новая
  версия и новое согласие. Чужая версия — 409.
- `DELETE /api/automations/{id}?version=N` → `{"ok": true}`: вместе с историей запусков и служебным чатом.
- `POST /api/automations/{id}/pause` | `/resume` → `{"automation": ...}`; нельзя в этом состоянии — 409.
- `POST /api/automations/{id}/run`, JSON `{"request_id": "..."}` → `{"run": ..., "automation": ...}`. Идёт прежний — 409;
  повтор того же `request_id` — тот же запуск; исчерпан лимит — запуск `skipped` с `reason`.
- `GET /api/automations/{id}/runs?before=&limit=` → `{"runs": [...]}` (новые первыми, `before` — время `created`).
- `POST /api/automation-runs/{run_id}/cancel` → `{"run": ...}`: отменяет задачу запуска (начатое действие закончится).
- Статусы запуска: `reserved`, `running`, `done`, `partial`, `nochange`, `failed`, `skipped`, `missed`, `cancelled`,
  `interrupted`. Ход задачи запуска — `/api/tasks/{task_id}` и служебный чат: `GET /api/state?chat=auto-<id>` открывает
  его, хотя в `chats` его нет.

## Уведомления: `/api/notifications`
- `GET /api/notifications?after=N&limit=50` → новые после курсора по возрастанию; `?before=N` — старые по убыванию; без
  них — последние. Ответ: `{"items": [{"id", "category", "category_title", "at", "title", "text", "level", "automation_id",
  "run_id", "task_id", "chat_id", "action", "read", "private"}], "unread", "latest", "categories", "quiet"}`.
  `category`: `result`, `change`, `confirm`, `input`, `error`, `missed`, `suggestion`. У `confirm` ещё `stale`:
  `true` — кнопка уже не действует (срок вышел, задача ушла дальше). Такое уведомление не показывать как
  требующее ответа: только «Открыть ход». Прежние серверы поля не шлют. `private` — в тексте может быть
  чужое или личное: в системном уведомлении показывать нейтрально. `quiet` — сейчас тихие часы (по часам ПК).
- `POST /api/notifications/{id}/read` → `{"ok": true, "unread", "latest"}`; нет такого — 404.
- `POST /api/notifications/read-all`, JSON `{"upto": N}` (необязательно) → `{"ok": true, "changed", "unread", "latest"}`.
- `POST /api/notifications/{id}/accept` | `/dismiss` — для предложений (`action`): принять можно только паузу.

## Общий режим: `/api/proactive`
- `GET /api/proactive` → `{"available", "settings": {"enabled", "quiet_from", "quiet_to", "sound" (`off`|`beep`|`voice`),
  "suggestions", "muted": [категории]}, "usage", "categories"}`.
- `PATCH /api/proactive` — любые из этих полей → `{"settings", "usage"}`. Включить автоматизации снова может только
  пользователь (у модели — только выключить).
- В `/api/state` поле `proactive`: `{"available", "enabled", "quiet", "active", "attention", "unread", "latest", "next_at",
  "waiting"}` — только счётчики. Прежние клиенты его не читают.

## Интеграции: `/api/integrations` (server/INTEGRATIONS.md, server/MCP.md)
Без `INTEGRATIONS=0` (иначе 404 с `detail`). Токены, секрет OAuth-клиента и данные входа MCP не возвращаются никогда.
Маршруты с пометкой **ПК** — только из окна на самом компьютере (`require_local`): с телефона и через туннель 403.
Универсального «вызвать что угодно у сервиса» нет.

- `GET /api/integrations` → `{"available": true, "items": [...], "local", "google_configured", "secure_store",
  "usage": [{"day", "provider", "calls", "errors", "ms"}], "google_flow": {"state", "message", "expires"}}`; `state` —
  `idle`|`waiting`|`connected`|`failed`|`expired`.
  Элемент `items`: `id` (`google`|`github`|`mcp`), `title`, `status` (`not_connected`|`pending`|`connected`|`disabled`|
  `reauth`|`error`), `status_title`, `account` (маской: `iv***@gmail.com`), `last_error`, `cached` (сохранённых
  результатов), `capabilities: [{"permission", "title", "service", "changes", "granted", "allowed", "note"}]`; у GitHub —
  `repos`, у MCP — `servers`. `granted` — сервис выдал доступ, `allowed` — переключатель Джарвиса.
- `GET /api/integrations/{provider}` → один элемент.
- `PATCH /api/integrations/{provider}/permissions`, JSON `{"gmail_read": true, ...}` → состояние целиком. Чужая
  возможность — 400; включить без выданного доступа — 409.
- `POST /api/integrations/{provider}/disconnect`, JSON `{"purge_cache": false}` (необязательно) → состояние и
  `outcome {revoked, had_token, purged, note}`. Все возможности сервиса выключаются; старые кнопки не выполнятся. Для
  `mcp` — 400 (серверы выключаются по одному).
- `POST /api/integrations/{provider}/cache/clear` → состояние и `outcome {purged}`.
- **ПК** `POST /api/integrations/google/connect`, JSON `{"permissions": ["gmail_read", ...]}` → `{"url", "expires"}`:
  страница входа Google (сервер сам открывает её в системном браузере). Нет OAuth-клиента — 409.
- `GET /api/integrations/google/status` → `{"flow", "item"}` — для ожидания входа. **ПК** `POST .../google/cancel`.
- **ПК** `POST /api/integrations/github/connect`, JSON `{"token", "repos": ["владелец/имя"]}` → состояние и `outcome`.
  Токен проверяется у GitHub и уходит в Диспетчер учётных данных; неверный — 409.
- **ПК** `PATCH /api/integrations/github/repos`, JSON `{"repos": [...]}` (до 30) → состояние.
- `GET /api/integrations/mcp/servers` → `{"servers": [{"id", "title", "transport", "target", "enabled", "connected",
  "error", "problem", "tools_total", "tools_enabled", "tools": [{"name", "about", "enabled", "read", "read_config",
  "changed", "problem", "visible"}]}]}`. `about` — со слов сервера (не полномочия),
  `changed` — инструмент изменился после согласия и скрыт.
- `POST /api/integrations/mcp/{server}/enable` | `/disable` | `/refresh` → сервер. Выключение останавливает процесс.
- `GET /api/integrations/mcp/{server}/tools` → сервер с инструментами.
- `PATCH /api/integrations/mcp/{server}/tools`, JSON `{"name", "enabled"?, "read"?}` → сервер. `enabled: true` —
  согласие на текущую версию инструмента; `read` (без кнопки) — только **ПК**.

## JARVIS Vision: `/api/vision` (server/VISION.md)
Изображение уходит в Gemini только вместе с сообщением пользователя. Все запросы — с `X-API-Key`; вложение доступно
только с `session_id` своего чата. 404 на любой адрес — прежний сервер: клиент прячет вложения.

- `POST /api/vision/attachments?session_id=&source=&detail=` — тело: само изображение (`Content-Type: image/*`, но
  формат решает содержимое: JPEG, PNG, WebP). `source`: `upload`, `gallery`, `camera`, `clipboard`, `screen`,
  `local_file`; `detail`: `normal` | `high` (по умолчанию — из настроек). → метаданные черновика:
  `{"id", "chat_id", "number": 0, "source", "mime_type": "image/jpeg", "width", "height", "size", "created_at",
  "expires_at", "status": "draft", "status_title", "detail", "private": true, "encrypted"}`. Черновик живёт 30 минут.
  413 — больше 15 МБ; 400 — не изображение, анимация, слишком много пикселей; 403 — право `vision` выключено.
- `GET /api/vision/attachments/{id}?session_id=` → `image/jpeg` (без метаданных), `Cache-Control: private, no-store`.
  `GET …/{id}/info` — метаданные. `DELETE …/{id}?session_id=` — удалить оригинал (статус `deleted`).
- `POST /api/vision/attachments/{id}/crop`, `{"session_id", "box": [левый, верхний, правый, нижний]}` (доли 0–1) —
  только черновик: область новым черновиком, прежний удаляется.
- `POST /api/vision/chat`, `{"message", "session_id", "attachments": ["id", …]}` (до 4) → как `/api/chat`, плюс
  `images` (вложения сообщения с номерами) и `reply_images` (снимки, сделанные инструментами в этом ответе).
  Чужой, устаревший или уже отправленный id — 400, ничего не отправляется.
- `POST /api/vision/voice` — multipart: `audio`, `session_id`, `attachments` (id через запятую) → как `/api/voice`.
  Нераспознанная речь — вложения остаются черновиками.
- `GET /api/vision/monitors` → `{"monitors": [{"id", "width", "height", "primary", "title"}]}` — право `vision_screen`.
- `POST /api/vision/capture`, `{"monitor", "session_id", "detail"}` — один снимок монитора черновиком (права
  `vision` и `vision_screen`). В Gemini — только с последующим `/api/vision/chat`.
- `GET /api/vision/settings` → `{"permissions", "settings": {"hours", "detail", "encrypted"}, "usage": {"days":
  [{"day", "requests", "prompt_tokens", "output_tokens", "total_tokens", "images", "bytes"}], "stored": {"count",
  "bytes"}}, "limits", "statuses", "notice", "local", "screen_available", "model"}`.
- `PATCH /api/vision/settings`, `{"hours"?: 1–72, "detail"?: "normal" | "high"}`. `POST /api/vision/purge` →
  `{"deleted": N}` — удалить все сохранённые изображения.

## JARVIS Live: `/api/live` (server/LIVE.md)

Старые маршруты не менялись. Сервер без Live отвечает 404 — клиент показывает «Live недоступен».

- `GET /api/live/status` → `{"available", "reason", "enabled", "model", "voice", "active", "state", "limits":
  {"session_minutes", "daily_minutes", "idle_seconds"}, "today": {usage}, "daily_left_seconds", "audio":
  {"input_rate": 16000, "output_rate": 24000, "format": "pcm16le-mono"}, "permissions": {"live_audio",
  "live_camera", "live_screen"}, "monitors"}` (`monitors` — число мониторов, только окну на самом ПК, иначе 0).
- `GET /api/live/settings` → `{"enabled", "model", "voice", "max_session_minutes", "max_daily_minutes",
  "spend_cap_minutes", "effective_daily_minutes", "idle_timeout_seconds", "choices", "cost_note"}`; `PATCH` —
  `{"model"?, "voice"?, "max_session_minutes"?, "max_daily_minutes"?, "idle_timeout_seconds"?}`. Значения — только из
  `choices`: в день 30, 60, 120 (по умолчанию), 240, 480, 0 — без внутреннего ограничения; сессия 10, 30 (по
  умолчанию), 60, 0 — длинная, с переподключением после GoAway; тишина 60, 180, 300, 600 с. Иное — 400.
  `spend_cap_minutes` — предел администратора (`LIVE_SPEND_CAP_MINUTES` в `.env`, 0 — нет), действует отдельно от
  выбора пользователя: `effective_daily_minutes` — меньший из двух ненулевых. `cost_note` — предупреждение о расходе.
  В `/api/live/status` в `limits` новые `spend_cap_minutes`, `effective_daily_minutes`; новые `used_today_minutes`,
  `cost_note`; `daily_left_seconds` = `null`, если предела нет. Событие `usage`: `session_left`/`daily_left` = `null`
  без предела, новое `used_today`. Событие `error` — с `"fallback": "standard"`. Новое событие
  `{"type":"studio","studio":[card],"chat_id"}` — созданный материал.
- `GET /api/live/usage` → `{"today": {"sessions", "connect_seconds", "audio_in_ms", "audio_out_ms", "frames",
  "prompt_tokens", "response_tokens", "total_tokens", "errors", "tool_calls", "resumes"}, "days": [...], "daily_left_seconds",
  "note"}`.
- `POST /api/live/ticket` → `{"ticket", "expires_in": 30}`; 400 с причиной, если Live недоступен (выключен, нет модели,
  нет права `live_audio`, исчерпан дневной лимит).
- `WS /api/live/ws?ticket=…` — одноразовый билет; без него, с повторным или с чужим Origin соединение закрывается
  кодом 4401 до принятия. Сообщения — в LIVE.md. Права `live_audio`, `live_camera`, `live_screen` — в
  `PUT /api/permissions` (`live_screen` включается только с самого ПК).
- `/api/vision/settings`: `settings.encrypted` — шифрует ли DPAPI; новое `settings.in_memory` — DPAPI нет, изображения
  только в памяти процесса. В `usage.days` новое поле `images_sent` — фактические передачи изображений в Gemini
  (включая повторы в цикле агента).

## JARVIS Studio: `/api/studio` (server/STUDIO.md)

Только с управлением ПК и правом «Файлы» (иначе 400). Путь на диске не отдаётся.

- Карточка `card`: `{"id", "title", "name", "format", "kind", "type", "size", "size_text", "count", "count_text",
  "version", "created", "updated", "exists", "research", "checked", "problems", "exports"}`.
- `GET /api/studio?kind=&limit=` → `{"materials": [card], "research": [task view], "folder"}` (`kind`: document,
  presentation, spreadsheet, pdf, text, image; `research` — идущие исследования; `folder` — имя папки Studio).
- `GET /api/studio/templates` → `{"templates": [{"id","title","format","style","hint"}], "styles": [{"id","title","dark"}]}`.
- `GET /api/studio/settings` → `{"folder", "style", "language"}`; `PUT` — `{"folder"?, "style"?, "language"?}`
  (`folder` — `desktop`, `default` или путь разрешённой папки, только окно на самом ПК).
- `GET /api/studio/{id}` → карточка и `versions: [{"version","note","size","created","name","exists"}]`, `preview`.
- `POST /api/studio/{id}/link?version=` → `{"id","name","size",…}` — одноразовая ссылка, как у `/api/files/{id}`.
- `POST /api/studio/{id}/export` `{"format": "docx|pdf|pptx|md|txt"}` → `{"material": card}` — новый материал.
- `POST /api/studio/{id}/shelf` — во вкладку «Файлы». `POST /api/studio/{id}/open|reveal` — только окно на ПК и право
  «Программы». `GET /api/studio/{id}/preview` — только PNG/SVG, иначе 400. `DELETE /api/studio/{id}` — убрать из
  списка (файл на диске остаётся).
- `/api/state`: новое `studio: {"enabled", "research"}`.

## JARVIS Research: `/api/research` (server/RESEARCH.md)

Исследование — обычная задача (`/api/tasks/{id}` и `pause|resume|cancel` работают как раньше); в её виде новое
поле `research: {"depth", "depth_title", "stage", "stage_title", "output", "found", "read", "noted", "searches",
"searches_max", "pages", "pages_max", "report", "materials", "findings", "sources": [{"n","title","url","kind","read",
"date","org","notes"}]}`.

- `POST /api/research` `{"topic", "depth": "quick|detailed|deep", "output": ""|"pptx|docx|pdf|xlsx|md", "style",
  "session_id"}` → `{"chat", "task"}`; 409 — в чате уже идёт задача.
- `GET /api/research/{task_id}?after=` → вид задачи (404 — не исследование).
- `POST /api/research/{task_id}/continue` `{"question", "depth", "output"}` → `{"chat", "task"}`: изученные источники
  переходят, бюджет новый; 409 — пока прежнее идёт.

## Повседневные поручения: поиск и автономность (server/AUTONOMY.md)
- В ответе `/api/chat`, `/api/voice`, `/api/vision/chat` может быть `search` — карточки результатов поиска:
  `{"search_id", "kind": "youtube"|"web", "query", "source", "more": bool, "items": [{"n", "id", "title", "channel",
  "duration", "published", "views", "description", "thumbnail", "url"}]}` (пустые поля — источник их не дал). Те же
  карточки — в `extra` сообщения ассистента (`messages[].search` в `/api/state`).
- `open_on_phone` — адрес https, который телефон открывает сам («открой на телефоне»). В Live — события
  `{"type": "search", "search": {...}}` и `{"type": "open_url", "url": "..."}`.
- `/api/confirm` тоже может вернуть `search` и `open_on_phone` (кнопка у поиска или открытия). Если кнопка из Live,
  сессия получает итог и озвучивает его; в WebSocket — событие `{"type": "confirmed", "id", "approved", "text"}`
  (клиент убирает карточку кнопки и показывает `text`). `reply_text` кнопки — читаемый текст, без JSON и служебных полей.
- `POST /api/search/open`, JSON `{"chat_id", "search_id", "number"}` → `{"text"}`: открыть результат этого чата в
  браузере ПК (на переднем плане). 400 с `detail` — нет такого результата в этом чате, устарел или ПК выключен.
- `GET /api/autonomy` → `{"level", "levels": {ключ: подпись}}`; `PUT /api/autonomy` с `{"level": "cautious"|"personal"|
  "extended"}` → то же; неизвестный уровень — 400. В `/api/state` — `autonomy` и `autonomy_levels` (прежний сервер их
  не присылает). `PUT /api/permissions` уровень не меняет.

## JARVIS Control: `/api/control` (server/COMPUTER.md)
Нужно управление ПК (`config.json`), иначе 400. Права `computer` и `remote_control` (по умолчанию выключены) меняются
только на самом ПК, как `screen` и `mic`.
- `GET /api/control` → `{"active", "halted", "manual", "goal", "app", "last", "observed", "step", "actions", "updated",
  "task": null | {"id", "title", "status", "status_title", "done", "current", "steps", "actions"},
  "recording": null | {"name", "steps"}, "enabled", "remote", "screen", "monitors": [{"id", "width", "height",
  "primary"}]}` (`monitors` — только при праве `screen`). То же без `screen`/`monitors` — поле `computer` в
  `/api/state` (прежний сервер его не присылает).
- `GET /api/control/frame?monitor=1&width=1280&quality=60` → `image/jpeg` (ширина 320–1920, качество 30–85, курсор
  обведён кольцом), заголовки `ETag`, `X-Monitor-Width`, `X-Monitor-Height`, `Cache-Control: no-store`. С
  `If-None-Match` прежнего `ETag` и тем же кадром — 304 без тела. Право `screen`; кадр не сохраняется и в Gemini не идёт.
- `POST /api/control/input`, JSON `{"monitor", "action": "click"|"double"|"right"|"move"|"scroll"|"drag"|"key"|"text",
  "x", "y", "x2", "y2", "amount", "horizontal", "keys", "text"}` → `{"ok": true}`. `x, y` (и `x2, y2` для `drag`) —
  доли монитора 0..1; `amount` — щелчки колеса (−20..20, > 0 — вниз); `keys` — из списка `REMOTE_KEYS`
  (`api/control.py`); `text` — до 500 знаков, переводы строк — Enter. Права `screen` и `remote_control`; только в
  режиме перехвата, иначе 409.
- `POST /api/control/{pause|resume|stop|takeover|release}` → то же, что `GET /api/control` (без `monitors`).
  `takeover` (нужно `remote_control`) — ручное управление: Джарвис и его задача на паузе; `release` — вернуть.
  `stop` отменяет задачу, `pause`/`resume` — останавливают и продолжают Джарвиса и задачу.
- В `/api/permissions` — ключи `computer` и `remote_control`: включаются только с самого ПК (иначе 400), выключаются откуда угодно.
