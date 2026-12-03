"""Проверка настоящей модели Gemini Live: один короткий ход (текст → голос), без микрофона и инструментов.

Тратит квоту Gemini Live (несколько секунд звука). Запускать только с согласия пользователя:
    .venv\\Scripts\\python smoke_live.py --yes
Модель и голос — из .env (GEMINI_LIVE_MODEL, GEMINI_LIVE_VOICE). Ключ не печатается."""

import asyncio
import sys

from google import genai
from google.genai import types

from assistant.config import get_settings
from assistant.services.live import GeminiLive, build_config, explain


async def main() -> int:
    settings = get_settings()
    if not settings.live_model:
        print("GEMINI_LIVE_MODEL не задан: Live недоступен, обычный режим работает.")
        return 1
    client = genai.Client(api_key=settings.gemini_api_key, http_options=types.HttpOptions(api_version="v1beta"))
    config = build_config("Отвечай по-русски одним коротким предложением.", settings.live_voice, [], False)
    audio_bytes, words = 0, ""
    try:
        async with GeminiLive(client).connect(settings.live_model, config) as link:
            await link._session.send_client_content(  # type: ignore[attr-defined]
                turns=[types.Content(role="user", parts=[types.Part(text="Скажи: проверка связи.")])],
                turn_complete=True)
            async with asyncio.timeout(30):
                async for message in link.receive():
                    content = message.server_content
                    if content is None:
                        continue
                    for part in (content.model_turn.parts if content.model_turn else None) or ():
                        if part.inline_data is not None:
                            audio_bytes += len(part.inline_data.data or b"")
                    if content.output_transcription and content.output_transcription.text:
                        words += content.output_transcription.text
                    if content.turn_complete:
                        break
    except Exception as exc:  # noqa: BLE001 — показать понятную причину
        print("Не получилось:", explain(exc, settings.live_model))
        return 1
    print(f"Модель {settings.live_model}: звук {audio_bytes / 48000:.1f} с, транскрипция: {words.strip()!r}")
    return 0 if audio_bytes else 1


if __name__ == "__main__":
    if "--yes" not in sys.argv:
        print(__doc__)
        sys.exit(2)
    sys.exit(asyncio.run(main()))
