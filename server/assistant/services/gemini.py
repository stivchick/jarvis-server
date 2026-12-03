"""Клиент Gemini и перевод его ошибок в ответы по API_CONTRACT.md."""

import logging
from collections.abc import Callable

import httpx2
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from assistant.errors import ApiError

log = logging.getLogger(__name__)

TRANSCRIBE_PROMPT = ("Верни дословную расшифровку речи в transcript. "
                     "Если речи не слышно, transcript пустой.")


class Transcript(BaseModel):
    transcript: str


class GeminiClient:
    def __init__(self, api_key: str, model: str, timeout_seconds: int) -> None:
        self.model = model
        # Учёт мультимодальных запросов (JARVIS Vision): usage_metadata ответа, если в запросе были изображения.
        self.on_usage: Callable[[list[types.Content], types.GenerateContentResponse], None] | None = None
        # Перед КАЖДОЙ отправкой (и в каждом проходе агентного цикла): право на изображения и учёт передач.
        # Бросает ApiError — запрос не уходит.
        self.before_send: Callable[[list[types.Content]], None] | None = None
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                # SDK 3.x по умолчанию ходит в v1; JSON-схема и system_instruction проверены временем в v1beta.
                api_version="v1beta",
                timeout=timeout_seconds * 1000,  # SDK ждёт миллисекунды
                retry_options=types.HttpRetryOptions(attempts=1),  # не тратить квоту на повторы
            ),
        )

    async def generate(self, contents: list[types.Content],
                       config: types.GenerateContentConfig) -> types.GenerateContentResponse:
        if self.before_send is not None:
            self.before_send(contents)
        try:
            response = await self.client.aio.models.generate_content(
                model=self.model, contents=contents, config=config)
        except errors.APIError as exc:
            raise self._api_error(exc) from exc
        except (httpx2.TimeoutException, TimeoutError) as exc:
            raise ApiError(500, "Gemini не ответил вовремя. Повторите запрос.") from exc
        except (httpx2.HTTPError, OSError) as exc:
            log.warning("Нет связи с Gemini: %r", exc)
            raise ApiError(500, "Сервер не смог связаться с Gemini API. Проверьте интернет/VPN.") from exc
        if self.on_usage is not None:
            try:
                self.on_usage(contents, response)
            except Exception:
                log.exception("Учёт запроса не записан")
        return response

    async def transcribe(self, audio: bytes, mime_type: str) -> str:
        content = types.Content(role="user", parts=[types.Part.from_bytes(data=audio, mime_type=mime_type)])
        config = types.GenerateContentConfig(
            system_instruction=TRANSCRIBE_PROMPT,
            response_mime_type="application/json",
            response_schema=Transcript,
        )
        response = await self.generate([content], config)
        try:
            return Transcript.model_validate_json(response.text or "").transcript.strip()
        except ValidationError as exc:
            log.warning("Некорректный ответ модели: %r", response.text)
            raise ApiError(500, "Модель вернула пустой или некорректный ответ. Повторите запрос.") from exc

    async def close(self) -> None:
        try:
            await self.client.aio.aclose()
            self.client.close()
        except Exception as exc:  # остановке сервера это мешать не должно
            log.warning("Клиент Gemini закрыт с ошибкой: %r", exc)

    def _api_error(self, exc: errors.APIError) -> ApiError:
        log.warning("Gemini вернул ошибку %s %s: %s", exc.code, exc.status, exc.message)
        message = (exc.message or "").lower()
        if exc.code == 429:
            return ApiError(429, "Превышен лимит Gemini API. Подождите минуту и повторите. "
                                 "Если не помогло, возможно, исчерпана суточная квота.")
        if exc.code in (401, 403) or "api key" in message:
            return ApiError(500, "Gemini отклонил ключ сервера. Проверьте GEMINI_API_KEY в .env.")
        if "location is not supported" in message:
            return ApiError(500, "Gemini API недоступен из региона, откуда выходит сервер.")
        if exc.code == 404:
            return ApiError(500, f"Модель {self.model} недоступна. Проверьте GEMINI_MODEL в .env.")
        if exc.code == 400:
            return ApiError(400, "Gemini не смог обработать запрос. Возможно, аудиофайл или изображение повреждены, "
                                 "формат не поддерживается или модель не принимает изображения в этом режиме.")
        if exc.code in (500, 503, 504):
            return ApiError(500, "Gemini временно недоступен или перегружен. Повторите позже.")
        return ApiError(500, f"Ошибка Gemini API (код {exc.code}). Подробности в консоли сервера.")
