"""Запуск программой: сервер в фоновом потоке, отдельное окно (Edge в режиме приложения) и значок в трее.

Закрытие окна сервер не останавливает: выключает «Выход» в трее. Без значка (не установлен
pystray) ассистент, как раньше, работает, пока открыто окно."""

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

from assistant import logs, tray
from assistant.config import BROWSER_PROFILE_DIR, LOG_PATH, PROJECT_DIR, SERVER_DIR, load_port
from assistant.instance import SingleInstance, default_name
from assistant.tools import win32

log = logging.getLogger(__name__)

TITLE = "Ассистент"
ICON_ERROR, ICON_INFO = 0x10, 0x40
START_SECONDS = 10
DRAIN_SECONDS = 5   # сколько ждать незаконченные запросы
STOP_SECONDS = 20   # вся остановка: запросы, микрофон, cloudflared
OPENING_SECONDS = 10    # столько окну дано появиться, прежде чем открывать ещё одно
STILL_STOPPING = "Ассистент ещё выключается. Запустите его снова через несколько секунд."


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


class AppWindow:
    """Окно ассистента. Методы вызываются из разных потоков: меню трея и повторный запуск."""

    def __init__(self, port: int) -> None:
        self._port = port
        self._edge = _edge_path()
        self._process: subprocess.Popen | None = None
        self._launched = 0.0
        self._shown = False
        self._lock = threading.Lock()

    @property
    def has_edge(self) -> bool:
        return self._edge is not None

    def _running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _handles(self) -> list[int]:
        """Окна нашего Edge: у него свой профиль, поэтому обычный браузер сюда не попадает."""
        if not self._running():
            return []
        return [handle for handle, _ in win32.windows() if win32.pid_of(handle) == self._process.pid]

    def open(self) -> None:
        """Открывает окно, а уже открытое выводит вперёд. Не ждёт, пока его закроют."""
        with self._lock:
            if self._edge is None:
                webbrowser.open(_page_url(self._port))
                return
            if handles := self._handles():
                self._shown = True
                win32.activate(handles[0])
                return
            running = self._running()
            if running and not self._shown and time.monotonic() - self._launched < OPENING_SECONDS:
                return  # окно ещё открывается: второе не нужно
            process = subprocess.Popen(
                [str(self._edge), f"--app={_page_url(self._port)}", f"--user-data-dir={BROWSER_PROFILE_DIR}",
                 "--no-first-run", "--disable-background-mode",
                 # Закрытое другим окном — ещё не свёрнутое: иначе разговор обрывался бы, открыв программу.
                 "--disable-features=CalculateNativeWinOcclusion"])
            if not running:  # при работающем Edge новый процесс лишь передаёт ему окно и выходит
                self._process, self._launched, self._shown = process, time.monotonic(), False

    def wait(self) -> None:
        """Возвращается, когда окно Edge закрыто."""
        if self._process:
            self._process.wait()

    def close(self) -> None:
        """Просит окно закрыться: без сервера оно бесполезно. Обычный браузер не трогается."""
        with self._lock:
            for handle in self._handles():
                win32.close(handle)


def _open_window(window: AppWindow) -> None:
    try:
        window.open()
    except Exception as exc:
        log.exception("Окно не открылось")
        show_message(f"Не удалось открыть окно: {exc}")


def _run_until_quit(window: AppWindow, instance: SingleInstance) -> None:
    """Возвращается, когда пользователь выключил ассистента."""
    icon = tray.create(TITLE, on_open=lambda: _open_window(window), on_quit=instance.announce_quit)
    _open_window(window)
    instance.listen(lambda: _open_window(window))
    if icon is not None:
        try:
            icon.run()
            return
        except Exception:
            log.exception("Значок в трее не работает: ассистент выключится вместе с окном")
    # Без значка выключить можно только закрытием окна.
    if window.has_edge:
        window.wait()
    else:
        show_message("Ассистент работает. Нажмите ОК, чтобы выключить.", ICON_INFO)


def _serve(instance: SingleInstance) -> str | None:
    """Работает до выключения. Возвращает текст ошибки, если запуститься не вышло."""
    try:
        port = load_port()
        if _port_busy(port):
            return f"Порт {port} занят. Возможно, ассистент уже запущен."
        # У pythonw нет консоли: всё пишем в assistant.log.
        sys.stdout = sys.stderr = logs.open_log_file(LOG_PATH)
        logs.setup()
        os.chdir(SERVER_DIR)
        server = BackgroundServer(port)
        server.start()
    except Exception as exc:
        log.exception("Запуск не удался")
        return f"Не удалось запустить: {exc}"
    window = None
    try:
        window = AppWindow(port)
        _run_until_quit(window, instance)
    finally:
        try:
            instance.announce_quit()
            instance.stop_listening()  # повторный запуск не должен открыть окно выключающемуся серверу
            if window:
                window.close()
        except Exception:
            log.exception("Ошибка при закрытии")
        finally:
            server.stop()
    return None


def main() -> None:
    if ctypes.windll.shell32.IsUserAnAdmin():
        return show_message("Не запускайте ассистента от имени администратора.")
    try:
        instance = SingleInstance(default_name())
    except OSError as exc:
        return show_message(f"Не удалось запустить: {exc}")
    try:
        if instance.first:
            error = _serve(instance)
        else:  # второй сервер не поднимается
            error = None if instance.ask_to_show() else STILL_STOPPING
    finally:
        instance.close()  # до сообщения: пока оно на экране, новый запуск не должен считаться повторным
    if error:
        show_message(error)
