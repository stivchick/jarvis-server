"""Команда «стоп озвучка»."""

import asyncio

from fastapi import APIRouter

from assistant.api.deps import Services

router = APIRouter()

WAIT_SECONDS = 2.5  # недолго, чтобы не задерживать остановку сервера
STEP_SECONDS = 0.05


@router.post("/api/tts/stop")
async def stop(services: Services):
    """Обрывает озвучку на ПК сейчас же и велит клиентам замолчать. Генерацию и текст ответа не трогает."""
    services.speaker.stop()
    return {"ok": True, **services.speaker.state()}


@router.get("/api/tts/wait")
async def wait(services: Services, seen: int = 0):
    """Клиент, у которого сейчас звучит речь, узнаёт о «стоп» с другого устройства сразу, а не при опросе."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT_SECONDS
    # Не «==»: после перезапуска сервера номер начинается с нуля, и клиент спрашивал бы без пауз.
    while services.speaker.ticket() <= seen and loop.time() < deadline:
        await asyncio.sleep(STEP_SECONDS)
    return services.speaker.state()
