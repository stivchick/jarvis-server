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
    draw.ellipse((2, 2, SIZE - 3, SIZE - 3), fill=(37, 99, 235, 255))
    draw.ellipse((18, 18, SIZE - 19, SIZE - 19), fill=(255, 255, 255, 255))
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
