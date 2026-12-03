"""Вход в Google для локального сервера Джарвиса: OAuth 2.0 для настольных приложений (installed app, loopback).

1. Пользователь в окне на ПК выбирает возможности и нажимает «Подключить» (только с этого ПК: api/integrations.py).
2. Открывается системный браузер со страницей Google. Пароль, MFA и согласие пользователь проходит сам: Джарвис их не
   видит и не автоматизирует, cookies браузера не читает.
3. Google возвращает браузер на http://127.0.0.1:<порт> — временный приёмник, слушающий только этот ПК, живёт до
   первого ответа или FLOW_SECONDS. Публичный туннель для этого не используется.
4. Код обменивается на токены с PKCE (S256); state — случайный, одноразовый, с ограниченным сроком.
5. Токены — только в Диспетчере учётных данных Windows (credentials.py). Модели, журналу и клиентам они не выдаются.

Устаревший способ «out-of-band» (вставить код вручную) не используется: Google его закрыл."""

import base64
import hashlib
import html
import json
import logging
import secrets
import threading
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from assistant.errors import ToolError
from assistant.integrations.credentials import SecretStore, SecretStoreError
from assistant.integrations.http import Http, ServiceError
from assistant.integrations.models import (CONNECTED, NOT_CONNECTED, PENDING, REAUTH, google_scopes)
from assistant.integrations.registry import IntegrationRegistry

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
FLOW_SECONDS = 600
EARLY_REFRESH = 120          # обновить токен заранее, за столько секунд до конца
SECRET = "google"
PAGE = ("<!doctype html><meta charset=utf-8><title>Джарвис</title><body style=\"font:16px system-ui;background:#0b1220;"
        "color:#e6edf7;display:grid;place-items:center;height:90vh\"><div><h2>{title}</h2><p>{text}</p></div>")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def pkce_pair() -> tuple[str, str]:
    """(verifier, challenge S256) по RFC 7636: 86 знаков из алфавита base64url."""
    verifier = secrets.token_urlsafe(64)
    return verifier, _b64(hashlib.sha256(verifier.encode()).digest())


def id_claims(token: str) -> dict[str, Any]:
    """Утверждения id_token. Подпись не проверяется: токен получен прямо от Google по TLS при обмене кода (так
    допускает документация OpenID Connect для этого случая) и используется только для имени аккаунта и его id."""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}


@dataclass
class Flow:
    state: str
    verifier: str
    redirect: str
    scopes: list[str]
    expires: float
    used: bool = False
    outcome: str = "waiting"   # waiting, connected, failed, expired
    message: str = ""
    server: Any = field(default=None, repr=False)
    timer: Any = field(default=None, repr=False)


class _Receiver(HTTPServer):
    """Принимает один ответ браузера. Только 127.0.0.1, только GET /, только с верным Host."""

    def __init__(self, auth: "GoogleAuth") -> None:
        self.auth = auth
        super().__init__(("127.0.0.1", 0), _Handler)


class _Handler(BaseHTTPRequestHandler):
    server: _Receiver

    def do_GET(self) -> None:  # noqa: N802 — имя задаёт http.server
        parts = urlsplit(self.path)
        expected = f"127.0.0.1:{self.server.server_address[1]}"
        if parts.path != "/" or self.headers.get("Host", "") != expected:
            self._send(404, "Не найдено", "Эта страница не относится к входу.")
            return
        query = {key: values[0] for key, values in parse_qs(parts.query).items() if values}
        status, title, text = self.server.auth.callback(query)
        self._send(status, title, text)

    def _send(self, status: int, title: str, text: str) -> None:
        body = PAGE.format(title=html.escape(title), text=html.escape(text)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:  # в адресе код авторизации: в журнал не пишем
        return


class GoogleAuth:
    def __init__(self, client_id: str, client_secret: str, http: Http, store: SecretStore,
                 registry: IntegrationRegistry, clock: Callable[[], float] = time.time,
                 browser: Callable[[str], Any] = webbrowser.open, listen: bool = True) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = http
        self._store = store
        self._registry = registry
        self._clock = clock
        self._browser = browser
        self._listen = listen          # тесты зовут callback напрямую, без сокета
        self._flow: Flow | None = None
        self._flow_lock = threading.Lock()
        self._token_lock = threading.Lock()  # одно обновление токена за раз, сколько бы задач ни ждали

    @property
    def configured(self) -> bool:
        return bool(self._client_id)

    # ---------- вход ----------

    def start(self, permissions: list[str]) -> dict[str, Any]:
        if not self.configured:
            raise ToolError("Не настроен OAuth-клиент Google: впишите GOOGLE_CLIENT_ID и GOOGLE_CLIENT_SECRET в .env "
                            "(server/INTEGRATIONS.md) и перезапустите Джарвиса.")
        if not self._store.available:
            raise ToolError("Защищённое хранилище Windows недоступно: подключать Google без него нельзя.")
        scopes = google_scopes(permissions)
        if len(scopes) <= 2:
            raise ToolError("Выберите хотя бы одну возможность Google.")
        with self._flow_lock:
            self._close_flow()
            verifier, challenge = pkce_pair()
            state = secrets.token_urlsafe(32)
            server = _Receiver(self) if self._listen else None
            port = server.server_address[1] if server else 0
            redirect = f"http://127.0.0.1:{port}"
            self._flow = Flow(state, verifier, redirect, scopes, self._clock() + FLOW_SECONDS, server=server)
            if server:
                threading.Thread(target=server.serve_forever, name="google-oauth", daemon=True).start()
                timer = threading.Timer(FLOW_SECONDS, self._expire, (state,))
                timer.daemon = True  # не держит выход из Джарвиса
                self._flow.timer = timer
                timer.start()
        url = AUTH_URL + "?" + urlencode({
            "client_id": self._client_id, "redirect_uri": redirect, "response_type": "code",
            "scope": " ".join(scopes), "code_challenge": challenge, "code_challenge_method": "S256",
            "state": state, "access_type": "offline", "prompt": "consent"})
        self._registry.pending("google")
        if self._listen:
            threading.Thread(target=self._browser, args=(url,), daemon=True).start()
        return {"url": url, "expires": self._flow.expires, "scopes": scopes}

    def _expire(self, state: str) -> None:
        with self._flow_lock:
            if self._flow and self._flow.state == state and self._flow.outcome == "waiting":
                self._flow.outcome, self._flow.message = "expired", "Время входа истекло. Начните подключение заново."
                self._settle_status()
                self._close_flow(keep=True)

    def _close_flow(self, keep: bool = False) -> None:
        flow = self._flow
        if flow and flow.timer:
            flow.timer.cancel()
            flow.timer = None
        if flow and flow.server:
            server, flow.server = flow.server, None
            threading.Thread(target=lambda: (server.shutdown(), server.server_close()), daemon=True).start()
        if not keep:
            self._flow = None

    def _settle_status(self) -> None:
        """Вход не удался: статус возвращается к прежнему (подключённый аккаунт остаётся подключённым)."""
        item = self._registry.get("google")
        if item["status"] == PENDING:
            self._registry.set_status("google", REAUTH if item["account_id"] else NOT_CONNECTED)

    def callback(self, query: dict[str, str]) -> tuple[int, str, str]:
        """Ответ Google в браузере. Возвращает (код HTTP, заголовок, текст) для страницы."""
        with self._flow_lock:
            flow = self._flow
            state = str(query.get("state", ""))
            if flow is None or not state or not secrets.compare_digest(state.encode(), flow.state.encode()):
                return 400, "Вход не принят", "Ссылка входа неверная или устарела. Начните подключение в Джарвисе заново."
            if flow.used:
                return 400, "Вход не принят", "Этот ответ уже использован."
            flow.used = True  # одноразово: повтор того же ответа (и того же кода) не будет обменян второй раз
            if self._clock() > flow.expires:
                flow.outcome, flow.message = "expired", "Время входа истекло. Начните подключение заново."
                self._settle_status()
                self._close_flow(keep=True)
                return 400, "Вход не принят", flow.message
            if query.get("error") or not query.get("code"):
                flow.outcome = "failed"
                flow.message = ("Вход отменён." if query.get("error") == "access_denied" else
                                "Google не выдал доступ.")
                self._settle_status()
                self._close_flow(keep=True)
                return 400, "Вход не выполнен", flow.message
            code = query["code"]
        try:
            outcome = self._exchange(flow, code)
        except (ToolError, SecretStoreError) as exc:
            flow.outcome, flow.message = "failed", str(exc)
            self._settle_status()
            outcome = None
        with self._flow_lock:
            self._close_flow(keep=True)
        if outcome is None:
            return 400, "Вход не выполнен", flow.message
        flow.outcome, flow.message = "connected", outcome
        return 200, "Google подключён", outcome + " Эту вкладку можно закрыть и вернуться в Джарвис."

    def _exchange(self, flow: Flow, code: str) -> str:
        reply = self._http.request("POST", TOKEN_URL, data={
            "code": code, "client_id": self._client_id, "client_secret": self._client_secret,
            "code_verifier": flow.verifier, "grant_type": "authorization_code", "redirect_uri": flow.redirect},
            timeout=20)
        data = reply.json() if reply.body else {}
        if reply.status != 200 or not isinstance(data, dict) or not data.get("access_token"):
            raise ToolError("Google не принял код входа. Начните подключение заново.")
        if not data.get("refresh_token"):
            raise ToolError("Google не выдал долгосрочный доступ. Отзовите доступ Джарвиса в настройках аккаунта "
                            "Google и подключите заново.")
        claims = id_claims(str(data.get("id_token", "")))
        account = str(claims.get("sub", ""))
        if not account:
            raise ToolError("Google не сообщил, какой это аккаунт: подключение не сохранено.")
        granted = str(data.get("scope", "")).split()
        self._store.put(SECRET, {"refresh_token": data["refresh_token"], "access_token": data["access_token"],
                                 "expires_at": self._clock() + float(data.get("expires_in", 3600))})
        self._registry.connected("google", account, str(claims.get("email", "")), granted)
        missing = [s.rsplit("/", 1)[-1] for s in flow.scopes if s not in granted and "/" in s]
        return ("Подключено." if not missing else
                "Подключено, но Google не выдал часть доступов: " + ", ".join(missing) + ".")

    def status(self) -> dict[str, Any]:
        flow = self._flow
        if flow is None:
            return {"state": "idle"}
        if flow.outcome == "waiting" and self._clock() > flow.expires:
            self._expire(flow.state)
        return {"state": flow.outcome, "message": flow.message, "expires": flow.expires}

    def cancel(self) -> None:
        with self._flow_lock:
            if self._flow and self._flow.outcome == "waiting":
                self._flow.outcome, self._flow.message = "failed", "Подключение отменено."
                self._settle_status()
            self._close_flow()

    # ---------- токены ----------

    def token(self, force: bool = False) -> str:
        """Действующий access token. Обновление — под замком: параллельные задачи не обновляют один токен дважды."""
        with self._token_lock:
            saved = self._store.get(SECRET)
            if not saved or not saved.get("refresh_token"):
                if self._registry.get("google")["status"] in (CONNECTED, "error"):
                    self._registry.set_status("google", REAUTH, "Сохранённый доступ Google не найден.")
                raise ToolError("Google не подключён или доступ потерян. Нужен вход в разделе «Интеграции» на ПК.")
            if not force and saved.get("access_token") and saved.get("expires_at", 0) > self._clock() + EARLY_REFRESH:
                return str(saved["access_token"])
            try:
                reply = self._http.request("POST", TOKEN_URL, data={
                    "client_id": self._client_id, "client_secret": self._client_secret,
                    "refresh_token": saved["refresh_token"], "grant_type": "refresh_token"}, timeout=20, retries=0)
            except ServiceError:
                raise
            except ToolError as exc:  # таймаут обновления: токен не выдан, ничего не изменилось
                raise ServiceError("Google не ответил при обновлении доступа.", "network") from exc
            data = reply.json() if reply.body else {}
            if reply.status in (400, 401) and isinstance(data, dict) and data.get("error") in (
                    "invalid_grant", "unauthorized_client", "invalid_client"):
                # Отозван, истёк (тестовый режим — 7 дней) или клиент удалён: бесконечно не пробуем.
                self._store.delete(SECRET)
                self._registry.set_status("google", REAUTH, "Доступ Google отозван или истёк.")
                raise ToolError("Доступ Google отозван или истёк. Нужен повторный вход в разделе «Интеграции» на ПК.")
            if reply.status != 200 or not isinstance(data, dict) or not data.get("access_token"):
                raise ServiceError("Google не обновил доступ. Повторите позже.", "provider", reply.status)
            saved.update(access_token=data["access_token"],
                         expires_at=self._clock() + float(data.get("expires_in", 3600)))
            if data.get("refresh_token"):
                saved["refresh_token"] = data["refresh_token"]
            self._store.put(SECRET, saved)
            return str(saved["access_token"])

    def disconnect(self) -> dict[str, Any]:
        """Отзыв у Google (по возможности) и удаление токенов здесь. Локальный доступ прекращается в любом случае."""
        saved = self._store.get(SECRET) or {}
        revoked = False
        token = saved.get("refresh_token") or saved.get("access_token")
        if token:
            try:
                reply = self._http.request("POST", REVOKE_URL, data={"token": token}, timeout=15, retries=0)
                revoked = reply.status == 200
            except ToolError:
                revoked = False
        self._store.delete(SECRET)
        self._registry.forget("google")
        return {"revoked": revoked, "had_token": bool(token)}
