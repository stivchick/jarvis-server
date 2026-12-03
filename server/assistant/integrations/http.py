"""HTTP для внешних сервисов: проверка TLS, таймауты, предел размера ответа, без перенаправлений и без прокси из
окружения. Повтор — только для чтения (GET) и только при временных ошибках, в пределах малого бюджета. Отправка,
создание и изменение не повторяются никогда: таймаут после отправки — «итог неизвестен», а не ошибка."""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2

from assistant.errors import ToolError, UnknownOutcome

log = logging.getLogger(__name__)

TIMEOUT = 20
CONNECT_TIMEOUT = 10
MAX_BYTES = 4 * 1024 * 1024
RETRIES = 2                  # повторов чтения после первой попытки
MAX_WAIT = 8                 # дольше Retry-After не ждём: отказ с понятной причиной
SAFE = ("GET", "HEAD")
TEMPORARY = (429, 500, 502, 503, 504)


class ServiceError(ToolError):
    """Ошибка сервиса понятными словами. kind: auth, scope, rate, network, gone, conflict, size, provider."""

    def __init__(self, text: str, kind: str = "provider", status: int = 0, retry_after: float = 0) -> None:
        super().__init__(text)
        self.kind, self.status, self.retry_after = kind, status, retry_after


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes = b""
    data: Any = field(default=None, repr=False)

    def json(self) -> Any:
        if self.data is None:
            try:
                self.data = json.loads(self.body.decode("utf-8") or "null")
            except (UnicodeDecodeError, ValueError) as exc:
                raise ServiceError("Сервис вернул непонятный ответ.") from exc
        return self.data


def _retry_after(headers: dict[str, str]) -> float:
    raw = headers.get("retry-after", "")
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 0.0


class Http:
    def __init__(self, transport: httpx2.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._client = httpx2.Client(transport=transport, trust_env=False, follow_redirects=False, verify=True,
                                     timeout=httpx2.Timeout(TIMEOUT, connect=CONNECT_TIMEOUT),
                                     limits=httpx2.Limits(max_connections=8, max_keepalive_connections=4))
        self._sleep = sleep

    def close(self) -> None:
        self._client.close()

    def request(self, method: str, url: str, *, headers: dict[str, str] | None = None,
                params: dict[str, Any] | None = None, json_body: Any = None, data: dict[str, str] | None = None,
                content: bytes | None = None, max_bytes: int = MAX_BYTES, timeout: float = TIMEOUT,
                retries: int = RETRIES) -> Reply:
        method = method.upper()
        attempts = 1 + (retries if method in SAFE else 0)
        for attempt in range(attempts):
            last = attempt == attempts - 1
            try:
                reply = self._once(method, url, headers, params, json_body, data, content, max_bytes, timeout)
            except httpx2.ConnectError as exc:  # соединения не было: запрос не ушёл, это не «итог неизвестен»
                if not last:
                    self._sleep(0.5 * 2 ** attempt)
                    continue
                raise ServiceError("Нет связи с сервисом. Проверьте интернет.", "network") from exc
            except httpx2.ConnectTimeout as exc:
                if not last:
                    continue
                raise ServiceError("Сервис не ответил: нет связи.", "network") from exc
            except httpx2.TimeoutException as exc:
                if method in SAFE:
                    if not last:
                        continue
                    raise ServiceError("Сервис не ответил вовремя.", "network") from exc
                raise UnknownOutcome("Сервис не ответил вовремя: выполнено ли действие, неизвестно.") from exc
            except httpx2.HTTPError as exc:
                if method in SAFE:
                    raise ServiceError("Связь с сервисом прервалась.", "network") from exc
                raise UnknownOutcome("Связь прервалась посреди действия: выполнено ли оно, неизвестно.") from exc
            if reply.status in TEMPORARY and method in SAFE and not last:
                wait = _retry_after(reply.headers) or 0.5 * 2 ** attempt
                if wait > MAX_WAIT:
                    return reply
                self._sleep(wait)
                continue
            return reply
        raise AssertionError("unreachable")

    def _once(self, method: str, url: str, headers: dict[str, str] | None, params: dict[str, Any] | None,
              json_body: Any, data: dict[str, str] | None, content: bytes | None, max_bytes: int,
              timeout: float) -> Reply:
        kwargs: dict[str, Any] = {"headers": headers or {}, "params": params,
                                  "timeout": httpx2.Timeout(timeout, connect=CONNECT_TIMEOUT)}
        if json_body is not None:
            kwargs["json"] = json_body
        elif data is not None:
            kwargs["data"] = data
        elif content is not None:
            kwargs["content"] = content
        with self._client.stream(method, url, **kwargs) as response:
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > max_bytes:
                raise ServiceError("Ответ сервиса слишком большой.", "size", response.status_code)
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise ServiceError("Ответ сервиса слишком большой.", "size", response.status_code)
            return Reply(response.status_code, {k.lower(): v for k, v in response.headers.items()}, bytes(body))
