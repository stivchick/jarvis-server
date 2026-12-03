"""Обращение к API Google от имени подключённого аккаунта: токен из GoogleAuth, ограничение частоты из реестра,
ошибки понятными словами. Токен уходит только в заголовок запроса к Google."""

import re
from typing import Any

from assistant.errors import ToolError
from assistant.integrations.http import MAX_BYTES, Http, Reply, ServiceError
from assistant.integrations.oauth import GoogleAuth
from assistant.integrations.registry import IntegrationRegistry

TEXT_LIMIT = 150


def clean(text: Any, limit: int) -> str:
    """Одна строка без служебных и невидимых знаков, не длиннее limit."""
    text = "".join(c if c.isprintable() else " " for c in str(text or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def block(text: Any, limit: int) -> str:
    """Многострочный текст без служебных знаков, не длиннее limit."""
    text = "".join(c if c.isprintable() or c == "\n" else " " for c in str(text or ""))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(line.split()) for line in text.splitlines())).strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


class GoogleApi:
    def __init__(self, auth: GoogleAuth, http: Http, registry: IntegrationRegistry) -> None:
        self.auth = auth
        self._http = http
        self._registry = registry

    def call(self, method: str, url: str, *, params: dict[str, Any] | None = None, json_body: Any = None,
             content: bytes | None = None, headers: dict[str, str] | None = None, max_bytes: int = MAX_BYTES,
             timeout: float = 20) -> Reply:
        with self._registry.call("google"):
            try:
                reply = self._send(method, url, params, json_body, content, headers, max_bytes, timeout, False)
                if reply.status == 401:  # токен отклонён до выполнения: обновить и повторить безопасно
                    reply = self._send(method, url, params, json_body, content, headers, max_bytes, timeout, True)
                checked = self._check(reply)
            except ServiceError as exc:
                if exc.kind in ("network", "provider"):
                    self._registry.failed("google", str(exc))
                raise
        self._registry.recovered("google")
        return checked

    def json(self, method: str, url: str, **kwargs: Any) -> Any:
        reply = self.call(method, url, **kwargs)
        return reply.json() if reply.body else {}

    def _send(self, method: str, url: str, params: dict[str, Any] | None, json_body: Any, content: bytes | None,
              headers: dict[str, str] | None, max_bytes: int, timeout: float, force: bool) -> Reply:
        token = self.auth.token(force=force)
        return self._http.request(method, url, params=params, json_body=json_body, content=content,
                                  headers={**(headers or {}), "Authorization": f"Bearer {token}"},
                                  max_bytes=max_bytes, timeout=timeout)

    @staticmethod
    def _check(reply: Reply) -> Reply:
        if 200 <= reply.status < 300:
            return reply
        reason, message = "", ""
        try:
            error = reply.json().get("error", {}) if reply.body else {}
            if isinstance(error, dict):
                message = clean(error.get("message", ""), TEXT_LIMIT)
                details = error.get("errors") or [{}]
                reason = str(details[0].get("reason", "") or error.get("status", ""))
        except (ToolError, AttributeError, IndexError):
            pass
        status = reply.status
        if status == 401:
            raise ServiceError("Google не принял доступ. Переподключите Google в разделе «Интеграции».", "auth", status)
        if status == 403 and ("insufficient" in reason.lower() or "scope" in message.lower()):
            raise ServiceError("Google не выдал доступ для этого действия. Переподключите Google с нужным доступом.",
                               "scope", status)
        if status == 429 or reason in ("rateLimitExceeded", "userRateLimitExceeded", "RESOURCE_EXHAUSTED"):
            raise ServiceError("Google ограничил частоту запросов. Повторите позже.", "rate", status,
                               float(reply.headers.get("retry-after", "0") or 0))
        if status == 403:
            raise ServiceError("Google запретил это действие для этого объекта (нет прав на него).", "forbidden", status)
        if status in (404, 410):
            raise ServiceError("Объект не найден: удалён или нет доступа.", "gone", status)
        if status in (409, 412) or (status == 400 and "revision" in message.lower()):
            raise ServiceError("Объект изменили в другом месте: действие не выполнено, чтобы не затереть изменения.",
                               "conflict", status)
        if status >= 500:
            raise ServiceError("Сервис Google временно недоступен.", "provider", status)
        raise ServiceError(f"Google отклонил запрос{': ' + message if message else '.'}", "request", status)
