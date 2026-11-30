"""Настройка журнала. В модулях: log = logging.getLogger(__name__)."""

import logging
from pathlib import Path
from typing import TextIO

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MAX_LOG_BYTES = 5 * 1024 * 1024


def setup() -> None:
    logging.basicConfig(level=logging.INFO, format=FORMAT)


def open_log_file(path: Path) -> TextIO:
    """Журнал для запуска без консоли. Разросшийся файл сохраняется рядом как .1."""
    try:
        if path.is_file() and path.stat().st_size > MAX_LOG_BYTES:
            path.replace(path.with_name(path.name + ".1"))
    except OSError:
        pass  # файл занят: продолжаем писать в него же
    return open(path, "a", encoding="utf-8", buffering=1)
