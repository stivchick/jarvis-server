"""Значок ассистента в области уведомлений: «Открыть окно» и «Выход»."""

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

OPEN_TEXT, QUIT_TEXT = "Открыть окно", "Выход"
SIZE = 64


def _image():
    """Рисуется в коде, чтобы не держать в репозитории файл значка."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # Малая эмблема: тёмный круг, голубое кольцо, янтарная дуга.
    draw.ellipse((1, 1, SIZE - 2, SIZE - 2), fill=(15, 27, 51, 255))
    draw.arc((8, 8, SIZE - 9, SIZE - 9), 0, 360, fill=(92, 194, 242, 255), width=9)
    draw.arc((8, 8, SIZE - 9, SIZE - 9), 150, 205, fill=(245, 184, 61, 255), width=5)
    draw.ellipse((22, 22, SIZE - 23, SIZE - 23), fill=(255, 255, 255, 255))
    return image


def create(title: str, on_open: Callable[[], None], on_quit: Callable[[], None]) -> Any | None:
    """pystray.Icon, который показывает run(). None — значка не будет: например, после обновления
    ещё не запускали install.bat. on_open и on_quit не должны надолго занимать поток значка."""
    try:
        import pystray

        menu = pystray.Menu(
            pystray.MenuItem(OPEN_TEXT, lambda: on_open(), default=True),  # и по щелчку левой кнопкой
            pystray.MenuItem(QUIT_TEXT, lambda icon: (on_quit(), icon.stop())))
        return pystray.Icon("jarvis", _image(), title, menu)
    except Exception as exc:
        log.warning("Значок в трее недоступен (запустите install.bat): %s", exc)
        return None
