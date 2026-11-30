"""Запуск программой: сервер в фоновом потоке и отдельное окно (Edge в режиме приложения)."""

import ctypes
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from assistant import logs
from assistant.config import BROWSER_PROFILE_DIR, LOG_PATH, PROJECT_DIR, SERVER_DIR, load_port

log = logging.getLogger(__name__)

TITLE = "Ассистент"
ICON_ERROR, ICON_INFO = 0x10, 0x40
START_SECONDS = 10
DRAIN_SECONDS = 5   # сколько ждать незаконченные запросы
STOP_SECONDS = 20   # вся остановка: запросы, микрофон, cloudflared


def show_message(text: str, icon: int = ICON_ERROR) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, icon)


def _port_busy(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _edge_path() -> Path | None:
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        path = Path(os.getenv(var, "?")) / "Microsoft/Edge/Application/msedge.exe"
        if path.is_file():
            return path
    return None


class BackgroundServer:
    def __init__(self, port: int) -> None:
        import uvicorn

        from main import app  # здесь читаются настройки и собирается приложение

        self._server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                                     timeout_graceful_shutdown=DRAIN_SECONDS))
        self._thread = threading.Thread(target=self._server.run, name="server", daemon=True)

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + START_SECONDS
        while not self._server.started and self._thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.1)
        if not self._server.started:
            self.stop()
            raise RuntimeError("сервер не запустился, подробности в assistant.log")

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(STOP_SECONDS)
        if self._thread.is_alive():
            log.warning("Сервер не остановился за %s с", STOP_SECONDS)


def _page_url(port: int) -> str:
    """С версией страницы: прежнюю, сохранённую в кэше до обновления, Edge уже не покажет."""
    page = PROJECT_DIR / "fronted" / "index.html"
    return f"http://localhost:{port}/" + (f"?v={int(page.stat().st_mtime)}" if page.is_file() else "")


def _show_window(port: int) -> None:
    """Возвращается, когда окно закрыто."""
    url = _page_url(port)
    edge = _edge_path()
    if edge:
        subprocess.run([str(edge), f"--app={url}", f"--user-data-dir={BROWSER_PROFILE_DIR}",
                        "--no-first-run", "--disable-background-mode"])
    else:
        webbrowser.open(url)
        show_message("Ассистент работает. Нажмите ОК, чтобы выключить.", ICON_INFO)


def main() -> None:
    if ctypes.windll.shell32.IsUserAnAdmin():
        return show_message("Не запускайте ассистента от имени администратора.")
    try:
        port = load_port()
        if _port_busy(port):
            return show_message(f"Порт {port} занят. Возможно, ассистент уже запущен.")
        # У pythonw нет консоли: всё пишем в assistant.log.
        sys.stdout = sys.stderr = logs.open_log_file(LOG_PATH)
        logs.setup()
        os.chdir(SERVER_DIR)
        server = BackgroundServer(port)
        server.start()
    except Exception as exc:
        log.exception("Запуск не удался")
        return show_message(f"Не удалось запустить: {exc}")
    try:
        _show_window(port)
    except Exception as exc:
        log.exception("Окно не открылось")
        show_message(f"Не удалось открыть окно: {exc}")
    finally:
        server.stop()
