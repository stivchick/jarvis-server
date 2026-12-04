"""JARVIS Control для клиентов (server/COMPUTER.md): состояние Computer Use, кадры экрана, ручное управление.

- Кадры — только по запросу открытого экрана «Управление ПК» (право screen), в память: ни на диск, ни в Gemini.
- Ручной ввод — право remote_control и режим перехвата: пока пользователь управляет сам, Джарвис не действует, и
  наоборот (одновременного управления нет).
- Пауза, продолжение, остановка и перехват — кнопки пользователя; модели эти адреса недоступны."""

import asyncio
import hashlib
import io
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from assistant.api.deps import Services
from assistant.container import Container
from assistant.errors import ApiError, ToolError
from assistant.services import pointer, screen
from assistant.tools import win32

router = APIRouter()

# Клавиши с телефона: пользователь управляет сам, поэтому шире, чем у Джарвиса (переключение программ, Win).
REMOTE_KEYS = ("enter", "esc", "tab", "shift+tab", "backspace", "delete", "space", "up", "down", "left", "right",
               "home", "end", "pageup", "pagedown", "alt+tab", "alt+shift+tab", "win", "alt+f4", "ctrl+c", "ctrl+v",
               "ctrl+x", "ctrl+z", "ctrl+a", "ctrl+s", "ctrl+f", "ctrl+t", "ctrl+w", "ctrl+tab", "alt+left",
               "alt+right", "f5", "f11")
MAX_TEXT = 500
MIN_WIDTH, MAX_WIDTH = 320, 1920


class InputEvent(BaseModel):
    monitor: int = 1
    action: Literal["click", "double", "right", "move", "scroll", "drag", "key", "text"]
    x: float = Field(0.5, ge=0, le=1)   # доли монитора: телефон не знает пикселей и масштаба Windows
    y: float = Field(0.5, ge=0, le=1)
    x2: float = Field(0.5, ge=0, le=1)
    y2: float = Field(0.5, ge=0, le=1)
    amount: int = Field(0, ge=-20, le=20)  # прокрутка: > 0 — вниз
    horizontal: bool = False
    keys: str = ""
    text: str = Field("", max_length=MAX_TEXT)


def _computer(services: Container):
    if services.pc is None or services.computer is None:
        raise ApiError(400, "Управление ПК работает только с config.json на компьютере.")
    return services.computer


def _screen_allowed(services: Container) -> None:
    if not services.permissions.allowed("screen"):
        raise ApiError(400, "Показ экрана выключен в разрешениях (включается в окне на самом ПК).")


@router.get("/api/control")
def control_state(services: Services):
    computer = _computer(services)
    view = computer.view()
    view["screen"] = services.permissions.allowed("screen")
    if view["screen"]:
        try:
            view["monitors"] = [{"id": n, "width": m.right - m.left, "height": m.bottom - m.top,
                                 "primary": m.primary} for n, m in enumerate(screen.monitors(), 1)]
        except ToolError:
            view["monitors"] = []
    return view


def _frame(number: int, width: int, quality: int) -> tuple[bytes, str, int, int]:
    found = screen.monitors()
    if not 1 <= number <= len(found):
        raise ToolError("Такого монитора нет: выберите монитор ещё раз.")
    monitor = found[number - 1]
    picture = screen.grab(number).convert("RGB")
    try:  # курсора на снимке Windows нет: рисуем кольцо, чтобы было видно, куда попадёт нажатие
        cx, cy = pointer.cursor()
        if monitor.left <= cx < monitor.right and monitor.top <= cy < monitor.bottom:
            from PIL import ImageDraw

            draw = ImageDraw.Draw(picture)
            x, y, r = cx - monitor.left, cy - monitor.top, max(6, picture.width // 200)
            draw.ellipse((x - r, y - r, x + r, y + r), outline=(255, 255, 255), width=3)
            draw.ellipse((x - r + 3, y - r + 3, x + r - 3, y + r - 3), outline=(0, 0, 0), width=2)
    except ToolError:
        pass
    scale = min(1.0, width / picture.width)
    if scale < 1:
        picture = picture.resize((round(picture.width * scale), round(picture.height * scale)))
    tag = hashlib.sha1(picture.tobytes()).hexdigest()[:20]
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=quality)
    return out.getvalue(), tag, monitor.right - monitor.left, monitor.bottom - monitor.top


@router.get("/api/control/frame")
async def control_frame(request: Request, services: Services, monitor: int = 1, width: int = 1280,
                        quality: int = 60):
    """Кадр монитора для экрана «Управление ПК»: JPEG в памяти; тот же кадр — 304 (телефон не качает зря)."""
    _computer(services)
    _screen_allowed(services)
    width = max(MIN_WIDTH, min(MAX_WIDTH, width))
    quality = max(30, min(85, quality))
    try:
        data, tag, real_width, real_height = await asyncio.to_thread(_frame, monitor, width, quality)
    except ToolError as exc:
        raise ApiError(500, str(exc)) from exc
    headers = {"Cache-Control": "no-store", "ETag": f'"{tag}"', "X-Monitor-Width": str(real_width),
               "X-Monitor-Height": str(real_height)}
    if request.headers.get("if-none-match", "").strip('"') == tag:
        return Response(status_code=304, headers=headers)
    return Response(data, media_type="image/jpeg", headers=headers)


def _apply(event: InputEvent) -> None:
    found = screen.monitors()
    if not 1 <= event.monitor <= len(found):
        raise ToolError("Такого монитора нет.")
    m = found[event.monitor - 1]

    def at(fx: float, fy: float) -> tuple[int, int]:
        return m.left + round(fx * (m.right - m.left - 1)), m.top + round(fy * (m.bottom - m.top - 1))

    x, y = at(event.x, event.y)
    if event.action == "click":
        pointer.click(x, y)
    elif event.action == "double":
        pointer.click(x, y, count=2)
    elif event.action == "right":
        pointer.click(x, y, "right")
    elif event.action == "move":
        pointer.move(x, y)
    elif event.action == "scroll":
        pointer.scroll(x, y, event.amount or 3, event.horizontal)
    elif event.action == "drag":
        pointer.drag(x, y, *at(event.x2, event.y2))
    elif event.action == "key":
        if event.keys not in REMOTE_KEYS:
            raise ToolError("Такой клавиши нет в списке.")
        win32.tap(event.keys)
    elif event.action == "text":
        if not event.text or any(ord(c) < 32 and c not in "\n\t" for c in event.text):
            raise ToolError("Пустой текст или служебные знаки.")
        for char in event.text:
            if char == "\n":
                win32.tap("enter")
            elif char == "\t":
                win32.tap("tab")
            else:
                win32.send_char(char)


@router.post("/api/control/input")
async def control_input(event: InputEvent, services: Services):
    """Ручное управление: только в режиме перехвата (Джарвис в это время не действует)."""
    computer = _computer(services)
    _screen_allowed(services)
    if not services.permissions.allowed("remote_control"):
        raise ApiError(400, "Управление с телефона выключено в разрешениях (включается в окне на самом ПК).")
    if not computer.manual:
        raise ApiError(409, "Сначала включите ручное управление («Управлять»): Джарвис и вы не управляете вместе.")
    try:
        await asyncio.to_thread(_apply, event)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    return {"ok": True}


@router.post("/api/control/{action}")
async def control_action(action: Literal["pause", "resume", "stop", "takeover", "release"], services: Services):
    """Кнопки пользователя. takeover — ручное управление: Джарвис на паузе (и его задача тоже)."""
    computer = _computer(services)
    if action == "takeover":
        if not services.permissions.allowed("remote_control"):
            raise ApiError(400, "Управление с телефона выключено в разрешениях (включается в окне на самом ПК).")
        computer.take_over()
        await asyncio.to_thread(computer.task_control, "pause")
    elif action == "release":
        computer.release()
    elif action == "pause":
        computer.halt()
        await asyncio.to_thread(computer.task_control, "pause")
    elif action == "stop":
        computer.halt()
        await asyncio.to_thread(computer.task_control, "cancel")
    else:
        computer.resume()
        await asyncio.to_thread(computer.task_control, "resume")
    return computer.view()
