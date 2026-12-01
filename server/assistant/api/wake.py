"""Пауза слова «Джарвис», пока в окне на этом ПК открыт голосовой разговор. Разрешение mic не меняется."""

from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, StringConstraints

from assistant.api.deps import Services
from assistant.api.local import require_local
from assistant.services.wake import PAUSE_SECONDS

router = APIRouter()


class PauseRequest(BaseModel):
    id: Annotated[str, StringConstraints(pattern=r"^[0-9a-zA-Z-]{8,64}$")]


@router.post("/api/wake/pause")
def pause(body: PauseRequest, request: Request, services: Services):
    """Взять или продлить паузу. ready — прослушивание уже отпустило микрофон и договорило."""
    require_local(request)
    return {"ready": services.wake.pause(body.id) and not services.triggers.speaking,
            "seconds": PAUSE_SECONDS}


@router.post("/api/wake/resume")
def resume(body: PauseRequest, request: Request, services: Services):
    require_local(request)
    services.wake.resume(body.id)
    return {"ok": True}
