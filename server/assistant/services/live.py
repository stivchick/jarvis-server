"""Соединение с Gemini Live API (server/LIVE.md). Только транспорт: что слать и что принимать — решает core/live.py.

Ключ Gemini остаётся на сервере: клиенты говорят с Джарвисом, а не с Google. Повторов нет (квота): обрыв — конец
сессии. Форматы — по документации Live API: вход PCM16 mono 16 кГц, выход PCM16 mono 24 кГц, кадры JPEG."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Protocol

from google import genai
from google.genai import errors, types

log = logging.getLogger(__name__)

INPUT_MIME = "audio/pcm;rate=16000"
INPUT_RATE = 16000
OUTPUT_RATE = 24000


class LiveLink(Protocol):
    async def send_audio(self, pcm: bytes) -> None: ...
    async def send_frame(self, data: bytes, mime: str) -> None: ...
    async def send_history(self, turns: list[types.Content]) -> None: ...
    async def send_tool_responses(self, responses: list[types.FunctionResponse]) -> None: ...
    async def send_turn(self, turns: list[types.Content]) -> None: ...
    def receive(self) -> AsyncIterator[types.LiveServerMessage]: ...


class LiveUnavailable(Exception):
    """Понятный пользователю текст: почему Live не открылся."""


def explain(exc: BaseException, model: str) -> str:
    if isinstance(exc, LiveUnavailable):
        return str(exc)
    if isinstance(exc, errors.APIError):
        log.warning("Gemini Live: ошибка %s %s", exc.code, exc.status)
        if exc.code == 429:
            return "Квота Gemini Live исчерпана или превышен лимит. Используйте обычный режим."
        if exc.code in (401, 403):
            return "Gemini отклонил ключ сервера для Live API."
        if exc.code == 404:
            return f"Модель Live «{model}» недоступна для этого ключа. Выберите другую в настройках Live."
        if exc.code == 400:
            return "Gemini не принял настройки Live (модель, голос или формат). Проверьте настройки Live."
        return "Gemini Live временно недоступен. Используйте обычный режим."
    log.warning("Gemini Live: %r", exc)
    return "Нет связи с Gemini Live. Используйте обычный режим."


class _SdkLink:
    def __init__(self, session: Any) -> None:
        self._session = session

    async def send_audio(self, pcm: bytes) -> None:
        await self._session.send_realtime_input(audio=types.Blob(data=pcm, mime_type=INPUT_MIME))

    async def send_frame(self, data: bytes, mime: str) -> None:
        await self._session.send_realtime_input(video=types.Blob(data=data, mime_type=mime))

    async def send_history(self, turns: list[types.Content]) -> None:
        await self._session.send_client_content(turns=turns, turn_complete=False)

    async def send_tool_responses(self, responses: list[types.FunctionResponse]) -> None:
        await self._session.send_tool_response(function_responses=responses)

    async def send_turn(self, turns: list[types.Content]) -> None:
        """Ход без голоса (итог кнопки подтверждения): модель отвечает на него сразу."""
        await self._session.send_client_content(turns=turns, turn_complete=True)

    async def receive(self) -> AsyncIterator[types.LiveServerMessage]:
        # receive() SDK заканчивается на turn_complete: следующий ход — новый вызов.
        while True:
            async for message in self._session.receive():
                yield message


class GeminiLive:
    def __init__(self, client: genai.Client) -> None:
        self._client = client

    @asynccontextmanager
    async def connect(self, model: str, config: types.LiveConnectConfig) -> AsyncIterator[LiveLink]:
        async with self._client.aio.live.connect(model=model, config=config) as session:
            yield _SdkLink(session)


def history_flag(model: str) -> bool:
    """По документации Live API: начальная история через send_client_content требует history_config только у
    моделей 3.8 и 3.1; Gemini 4 Live принимает её и так, 2.5 — без флага."""
    return "-3.8-" in model or "-3.1-" in model


def build_config(system: str, voice: str, tools: list[types.FunctionDeclaration],
                 with_history: bool, model: str = "") -> types.LiveConnectConfig:
    config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=system,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        # Собственный VAD Live: пользователь может перебить ответ (interrupted).
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(disabled=False),
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )
    if tools:
        config.tools = [types.Tool(function_declarations=tools)]
    if voice:
        config.speech_config = types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)))
    if with_history and history_flag(model):
        config.history_config = types.HistoryConfig(initial_history_in_client_content=True)
    return config
