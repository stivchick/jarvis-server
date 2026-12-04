"""JARVIS Live: состояние, настройки, учёт, одноразовый билет и WebSocket разговора (server/LIVE.md).

HTTP-маршруты защищает общий ключ X-API-Key (api/app.py). WebSocket ключа в заголовке не получает (браузер его не
передаст): вход — одноразовый билет на TICKET_SECONDS из POST /api/live/ticket. Постоянный ключ в URL не уходит."""

import json
import logging
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, WebSocket
from pydantic import BaseModel

from assistant.api.deps import Services
from assistant.api.local import LOCAL_NAMES, is_local
from assistant.core.live import TEXT_MAX
from assistant.errors import ApiError
from assistant.services import screen as screen_service

log = logging.getLogger(__name__)
router = APIRouter()
BINARY_MAX = 64 * 1024


class LiveSettings(BaseModel):
    model: str | None = None
    voice: str | None = None
    max_session_minutes: int | None = None
    max_daily_minutes: int | None = None
    idle_timeout_seconds: int | None = None


def _live(services: Services):
    if services.live is None:
        raise ApiError(400, "Live недоступен на этом сервере.")
    return services.live


@router.get("/api/live/status")
def live_status(request: Request, services: Services):
    status = _live(services).status()
    status["monitors"] = 0
    if is_local(request):  # число мониторов — только окну на самом ПК
        try:
            status["monitors"] = len(screen_service.monitors())
        except Exception:
            pass
    return status


@router.get("/api/live/settings")
def live_settings(services: Services):
    return _live(services).config()


@router.patch("/api/live/settings")
def live_update(body: LiveSettings, services: Services):
    return _live(services).update(body.model_dump(exclude_none=True))


@router.get("/api/live/usage")
def live_usage(services: Services):
    live = _live(services)
    return {"today": live.usage.today(), "days": live.usage.days(7),
            "daily_left_seconds": None if live.daily_left() == float("inf") else max(0, int(live.daily_left())),
            "note": "Секунды и токены — учёт Джарвиса, а не счёт Google: точную стоимость показывает Google AI Studio."}


@router.post("/api/live/ticket")
def live_ticket(services: Services):
    return _live(services).issue_ticket()


def _origin_ok(ws: WebSocket) -> bool:
    """Браузер присылает Origin: годится только своё окно (тот же хост) или localhost. Android Origin не шлёт."""
    origin = ws.headers.get("origin")
    if not origin:
        return True
    host = (urlsplit(origin).hostname or "").lower()
    own = (ws.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
    return host == own or host in LOCAL_NAMES


class _Peer:
    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws

    async def receive(self) -> dict[str, Any] | bytes | None:
        while True:
            message = await self.ws.receive()
            if message["type"] == "websocket.disconnect":
                return None
            data, text = message.get("bytes"), message.get("text")
            if data is not None:
                if len(data) <= BINARY_MAX:
                    return data
                continue
            if text is not None and len(text) <= TEXT_MAX:
                try:
                    parsed = json.loads(text)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    return parsed

    async def send_json(self, data: dict[str, Any]) -> None:
        await self.ws.send_text(json.dumps(data, ensure_ascii=False))

    async def send_bytes(self, data: bytes) -> None:
        await self.ws.send_bytes(data)


@router.websocket("/api/live/ws")
async def live_socket(ws: WebSocket):
    live = ws.app.state.container.live
    ticket = ws.query_params.get("ticket", "")
    if live is None or not _origin_ok(ws) or not live.take_ticket(ticket):
        await ws.close(code=4401)  # без принятия: ни звука, ни расхода
        return
    await ws.accept()
    try:
        await live.serve(_Peer(ws), is_local(ws))  # type: ignore[arg-type]
    except Exception:
        log.exception("Сессия Live оборвалась")
    finally:
        try:
            await ws.close()
        except Exception:
            pass
