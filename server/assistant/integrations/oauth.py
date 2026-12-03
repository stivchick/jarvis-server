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
import uuid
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
    generation: int = 0         # номер попытки: отмена, новый вход и отключение его меняют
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
    """Состояние входа и токенов.

    Гонки (обмен кода и обновление токена идут по сети без общего замка):
    - каждая попытка входа получает номер (generation); отмена, новый вход и отключение его меняют. Ответ Google,
      пришедший для устаревшей попытки, не сохраняется и не регистрирует подключение;
    - сохранённые токены помечены id подключения (conn). Обновление токена сохраняет результат, только если в хранилище
      всё ещё то же подключение: отключение или замена аккаунта во время обновления не «воскрешают» старые токены;
    - каждый приёмник (loopback) закрывается своей попыткой: поздний ответ старой попытки не закроет приёмник новой."""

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
        self._generation = 0
        self._flow_lock = threading.Lock()   # короткий: состояние попытки и запись в хранилище, без сети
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
            self._generation += 1
            verifier, challenge = pkce_pair()
            state = secrets.token_urlsafe(32)
            server = _Receiver(self) if self._listen else None
            port = server.server_address[1] if server else 0
            redirect = f"http://127.0.0.1:{port}"
            flow = Flow(state, verifier, redirect, scopes, self._clock() + FLOW_SECONDS, self._generation,
                        server=server)
            self._flow = flow
            if server:
                threading.Thread(target=server.serve_forever, name="google-oauth", daemon=True).start()
                timer = threading.Timer(FLOW_SECONDS, self._expire, (state,))
                timer.daemon = True  # не держит выход из Джарвиса
                flow.timer = timer
                timer.start()
            self._registry.pending("google")
        url = AUTH_URL + "?" + urlencode({
            "client_id": self._client_id, "redirect_uri": redirect, "response_type": "code",
            "scope": " ".join(scopes), "code_challenge": challenge, "code_challenge_method": "S256",
            "state": state, "access_type": "offline", "prompt": "consent"})
        if self._listen:
            threading.Thread(target=self._browser, args=(url,), daemon=True).start()
        return {"url": url, "expires": flow.expires, "scopes": scopes}

    def _current(self, flow: Flow) -> bool:
        """Попытка всё ещё та, которую ждёт пользователь: не отменена, не заменена новой, Google не отключён."""
        return self._flow is flow and flow.generation == self._generation and flow.outcome == "waiting"

    def _expire(self, state: str) -> None:
        with self._flow_lock:
            flow = self._flow
            if flow and flow.state == state and flow.outcome == "waiting":
                self._finish(flow, "expired", "Время входа истекло. Начните подключение заново.")

    def _finish(self, flow: Flow, outcome: str, message: str) -> None:
        """Под _flow_lock: итог текущей попытки, её приёмник закрывается. Неудача возвращает статус к прежнему."""
        flow.outcome, flow.message = outcome, message
        if outcome != "connected":
            self._settle_status()
        self._shutdown(flow)

    @staticmethod
    def _shutdown(flow: Flow) -> None:
        """Закрыть таймер и приёмник именно этой попытки (не той, что сейчас в self._flow)."""
        if flow.timer:
            flow.timer.cancel()
            flow.timer = None
        if flow.server:
            server, flow.server = flow.server, None
            threading.Thread(target=lambda: (server.shutdown(), server.server_close()), daemon=True).start()

    def _close_flow(self) -> None:
        """Под _flow_lock: прежняя попытка больше не ждёт ответа."""
        flow, self._flow = self._flow, None
        if flow:
            if flow.outcome == "waiting":
                flow.outcome, flow.message = "failed", "Подключение отменено."
            self._shutdown(flow)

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
                self._finish(flow, "expired", "Время входа истекло. Начните подключение заново.")
                return 400, "Вход не принят", flow.message
            if query.get("error") or not query.get("code"):
                self._finish(flow, "failed", "Вход отменён." if query.get("error") == "access_denied" else
                             "Google не выдал доступ.")
                return 400, "Вход не выполнен", flow.message
            code = query["code"]
        try:
            data = self._exchange(flow, code)  # сеть — без замка: отмена и новый вход в это время не ждут
        except ToolError as exc:
            with self._flow_lock:
                if self._current(flow):
                    self._finish(flow, "failed", str(exc))
                else:
                    self._shutdown(flow)
            return 400, "Вход не выполнен", str(exc)
        revoke = ""
        with self._flow_lock:
            if not self._current(flow):
                # Отменено, начат новый вход или Google отключён, пока шёл обмен: токены не сохраняются. Отзываются,
                # только если этот аккаунт не подключён сейчас и не ждёт новый вход: иначе отзыв у Google мог бы
                # закрыть и действующий доступ того же аккаунта.
                self._shutdown(flow)
                waiting = self._flow is not None and self._flow.outcome == "waiting"
                if not waiting and self._registry.get("google")["account_id"] != data["account"]:
                    revoke = data["refresh_token"]
                outcome = None
            else:
                try:
                    outcome = self._save(flow, data)
                    self._finish(flow, "connected", outcome)
                except SecretStoreError as exc:
                    self._finish(flow, "failed", str(exc))
                    return 400, "Вход не выполнен", str(exc)
        if outcome is None:
            if revoke:
                self._revoke(revoke)
            return 400, "Вход не принят", "Подключение было отменено или начато заново: этот вход не сохранён."
        return 200, "Google подключён", outcome + " Эту вкладку можно закрыть и вернуться в Джарвис."

    def _exchange(self, flow: Flow, code: str) -> dict[str, Any]:
        """Только сеть и проверка ответа: ничего не сохраняет."""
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
        return {"access_token": data["access_token"], "refresh_token": data["refresh_token"],
                "expires_in": float(data.get("expires_in", 3600)), "granted": str(data.get("scope", "")).split(),
                "account": account, "email": str(claims.get("email", ""))}

    def _save(self, flow: Flow, data: dict[str, Any]) -> str:
        """Под _flow_lock, попытка проверена как текущая: токены с id подключения, затем запись в реестр."""
        self._store.put(SECRET, {"refresh_token": data["refresh_token"], "access_token": data["access_token"],
                                 "expires_at": self._clock() + data["expires_in"], "conn": uuid.uuid4().hex})
        self._registry.connected("google", data["account"], data["email"], data["granted"])
        missing = [s.rsplit("/", 1)[-1] for s in flow.scopes if s not in data["granted"] and "/" in s]
        return ("Подключено." if not missing else
                "Подключено, но Google не выдал часть доступов: " + ", ".join(missing) + ".")

    def _revoke(self, token: str) -> bool:
        try:
            return self._http.request("POST", REVOKE_URL, data={"token": token}, timeout=15, retries=0).status == 200
        except ToolError:
            return False

    def status(self) -> dict[str, Any]:
        flow = self._flow
        if flow is None:
            return {"state": "idle"}
        if flow.outcome == "waiting" and self._clock() > flow.expires:
            self._expire(flow.state)
        return {"state": flow.outcome, "message": flow.message, "expires": flow.expires}

    def cancel(self) -> None:
        with self._flow_lock:
            self._generation += 1
            if self._flow and self._flow.outcome == "waiting":
                self._finish(self._flow, "failed", "Подключение отменено.")
            self._close_flow()

    # ---------- токены ----------

    def token(self, force: bool = False) -> str:
        """Действующий access token. Обновление — под замком: параллельные задачи не обновляют один токен дважды.
        Сеть идёт без _flow_lock; результат сохраняется, только если подключение за это время не сменилось."""
        with self._token_lock:
            saved = self._store.get(SECRET)
            if not saved or not saved.get("refresh_token"):
                if self._registry.get("google")["status"] in (CONNECTED, "error"):
                    self._registry.set_status("google", REAUTH, "Сохранённый доступ Google не найден.")
                raise ToolError("Google не подключён или доступ потерян. Нужен вход в разделе «Интеграции» на ПК.")
            if not force and saved.get("access_token") and saved.get("expires_at", 0) > self._clock() + EARLY_REFRESH:
                return str(saved["access_token"])
            conn = str(saved.get("conn", ""))
            try:
                reply = self._http.request("POST", TOKEN_URL, data={
                    "client_id": self._client_id, "client_secret": self._client_secret,
                    "refresh_token": saved["refresh_token"], "grant_type": "refresh_token"}, timeout=20, retries=0)
            except ServiceError:
                raise
            except ToolError as exc:  # таймаут обновления: токен не выдан, ничего не изменилось
                raise ServiceError("Google не ответил при обновлении доступа.", "network") from exc
            data = reply.json() if reply.body else {}
            with self._flow_lock:
                current = self._store.get(SECRET)
                if not current or str(current.get("conn", "")) != conn:
                    raise ToolError("Подключение Google отключено или заменено, пока обновлялся доступ. Ответ не "
                                    "сохранён; повторите запрос.")
                if reply.status in (400, 401) and isinstance(data, dict) and data.get("error") in (
                        "invalid_grant", "unauthorized_client", "invalid_client"):
                    # Отозван, истёк (тестовый режим — 7 дней) или клиент удалён: бесконечно не пробуем.
                    self._store.delete(SECRET)
                    self._registry.set_status("google", REAUTH, "Доступ Google отозван или истёк.")
                    raise ToolError("Доступ Google отозван или истёк. Нужен повторный вход в разделе «Интеграции» на ПК.")
                if reply.status != 200 or not isinstance(data, dict) or not data.get("access_token"):
                    raise ServiceError("Google не обновил доступ. Повторите позже.", "provider", reply.status)
                current.update(access_token=data["access_token"],
                               expires_at=self._clock() + float(data.get("expires_in", 3600)))
                if data.get("refresh_token"):
                    current["refresh_token"] = data["refresh_token"]
                self._store.put(SECRET, current)
                return str(current["access_token"])

    def disconnect(self) -> dict[str, Any]:
        """Сначала локально (сразу, под замком): попытка входа отменяется, токены удаляются, подключение забывается —
        идущие обмен и обновление ничего не вернут. Затем отзыв у Google (по возможности) уже без замка."""
        with self._flow_lock:
            self._generation += 1
            if self._flow and self._flow.outcome == "waiting":
                self._finish(self._flow, "failed", "Подключение отменено.")
            self._close_flow()
            saved = self._store.get(SECRET) or {}
            self._store.delete(SECRET)
            self._registry.forget("google")
        token = saved.get("refresh_token") or saved.get("access_token")
        revoked = self._revoke(token) if token else False
        return {"revoked": revoked, "had_token": bool(token)}
