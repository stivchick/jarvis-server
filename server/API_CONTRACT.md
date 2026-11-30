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
В ответе может быть `confirm: [{"id": "...", "text": "..."}]` — действия, ждущие кнопки.

- `POST /api/confirm`, JSON `{"id": "...", "approve": true}` → `{"reply_text": "...", "files": [{"id","name","size"}]}`
- `GET /api/files/{id}` → файл. Ссылка одноразовая, действует 10 минут.

## Напоминания
- `GET /api/reminders` → `{"due": [{"id": 1, "text": "...", "due": "ГГГГ-ММ-ДД ЧЧ:ММ"}]}`
- `POST /api/reminders/{id}/done` → `{"ok": true}`

Все `/api/*` требуют `X-API-Key`.

## Синхронизация
`GET /api/state?chat=ID` →
```json
{
  "chats": [{"id": "...", "title": "...", "updated": 0}],
  "chat": "ID показанного чата",
  "messages": [{"id": 1, "role": "user|assistant|note", "text": "...", "confirm": [], "files": []}],
  "reminders": {"due": [{"id": 1, "text": "...", "due": "...", "at": 0}], "upcoming": []},
  "permissions": {"browser": true, "apps": true, "files": true, "mic": false},
  "permission_titles": {"browser": "..."},
  "pc_control": true,
  "jarvis": "статус",
  "tunnel": {"url": "", "gist_id": "", "error": "", "enabled": false},
  "speech": {"rate": 1.4, "stop_id": 1764550000000, "stopped_ago": 2.5},
  "system": {"cpu_percent": 42.0, "ram_percent": 68.0, "disk_percent": 72.0}
}
```
`system` — нагрузка ПК для главного экрана; `disk_percent` — системный диск, `null`, если не прочитан.

## Озвучка
- `POST /api/tts/stop` → `{"ok": true, "rate": 1.4, "stop_id": N, "stopped_ago": 0.0}`. Сразу обрывает голос на ПК.
  Генерацию и текст ответов не трогает: ответы, запрошенные до команды, приходят, но не озвучиваются.
- `GET /api/tts/wait?seen=N` → `{"rate", "stop_id", "stopped_ago"}`. Отвечает, как только `stop_id` станет больше
  `seen`, иначе через 2,5 с. Нужен клиенту, пока у него звучит речь.
- В `/api/state` поле `speech`: `rate` — скорость речи для клиента (1 — обычная), `stop_id` — номер последней
  команды «стоп» (0 — не было; только растёт, в том числе после перезапуска), `stopped_ago` — сколько секунд
  назад (или `null`). Увидев `stop_id` больше известного, клиент гасит всё, что запрошено раньше этого момента.

## Чаты и разрешения
- `POST /api/chats` → `{"id": "..."}`. Хранятся три чата, самый давний удаляется.
- `DELETE /api/chats/{id}` → `{"ok": true}`
- `PUT /api/permissions`, JSON с любыми из `browser`, `apps`, `files`, `mic` (true/false) → все значения.

## Питание
- `POST /api/power`, JSON `{"action": "shutdown"}` → `{"ok": true, "delay": 30}`;
  `{"action": "cancel"}` → `{"ok": true}`. Нужно разрешение `power`.
- В `/api/state` поле `wake`: `[{"name": "Ethernet", "mac": "AA-BB-...", "ip": "192.168.0.2"}]`.

## Адрес в gist
Файл `jarvis-server.json`: `{"url": "https://...", "updated": 1700000000, "signature": "..."}`,
где `signature` — hex HMAC-SHA256 от строки `url\nupdated` с ключом `API_ACCESS_KEY`.
