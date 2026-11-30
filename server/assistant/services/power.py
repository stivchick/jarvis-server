"""Выключение ПК по кнопке с телефона. У модели такого инструмента нет: только явный запрос с ключом."""

import os
import subprocess

from assistant.errors import ToolError

DELAY_SECONDS = 30
TIMEOUT = 15
ALREADY_PLANNED = 1190  # выключение уже запланировано
NOTHING_PLANNED = 1116  # отменять нечего


def _run(*args: str) -> int:
    if os.name != "nt":
        raise ToolError("Выключение работает только на Windows.")
    program = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "shutdown.exe")
    try:
        return subprocess.run([program, *args], capture_output=True, timeout=TIMEOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"Команда питания не выполнена: {exc}") from exc


def shutdown() -> int:
    """Полное выключение (S5, без быстрого запуска): после него карта ждёт Wake-on-LAN.
    Ненулевая задержка принудительно закрывает программы, иначе ПК завис бы на «Сохранить?»."""
    code = _run("/s", "/t", str(DELAY_SECONDS), "/c", "Выключение с телефона. Отмена: кнопка в приложении.")
    if code not in (0, ALREADY_PLANNED):
        raise ToolError(f"Windows отказалась выключаться (код {code}).")
    return DELAY_SECONDS


def cancel() -> None:
    code = _run("/a")
    if code not in (0, NOTHING_PLANNED):
        raise ToolError(f"Не удалось отменить выключение (код {code}).")
