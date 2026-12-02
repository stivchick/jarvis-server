"""Программы, игры и браузер. Только то, что разрешено в config.json; без командной строки."""

import logging
import os
import re
import subprocess
import webbrowser
from urllib.parse import quote_plus, urlsplit

from assistant.config import AppSpec, PcConfig
from assistant.errors import ToolError
from assistant.tools import guard, web
from assistant.tools.guard import program_name

log = logging.getLogger(__name__)

BROWSERS = {"chrome", "msedge", "firefox", "opera", "brave", "browser", "vivaldi", "iexplore"}
BROWSER_APP = "браузер"  # особое название в config.json: в нём открываются сайты
APP_LINKS = ("tg:", "whatsapp:", "discord:")
STEAM_LINK = re.compile(r"steam://(rungameid/\d+|open/main)")
LINKS_ONLY = "Из ссылок разрешены только steam://rungameid/..., tg:, whatsapp:, discord:."
SEARCH_ENGINES = {
    "google": "https://www.google.com/search?q=",
    "youtube": "https://www.youtube.com/results?search_query=",
    "yandex": "https://yandex.ru/search/?text=",
}
TASKKILL_TIMEOUT = 15


class AppCatalog:
    """Поиск программы из config.json по названию или псевдониму."""

    def __init__(self, config: PcConfig) -> None:
        self.config = config

    def names(self) -> list[str]:
        return list(self.config.apps)

    def lookup(self, name: str) -> tuple[str, AppSpec] | None:
        wanted = str(name).strip().lower()
        for key, app in self.config.apps.items():
            if wanted == key or wanted in app.aliases:
                return key, app
        return None

    def titles(self, name: str) -> list[str]:
        """Все названия программы: по ним видно, назвал ли её пользователь сам."""
        found = self.lookup(name)
        return [found[0], *found[1].aliases] if found else []

    def get(self, name: str) -> AppSpec:
        """Разрешённая программа или отказ."""
        found = self.lookup(name)
        if found is None:
            raise ToolError(f"Программа не разрешена. Разрешены: {', '.join(self.names()) or 'никакие'}.")
        app = found[1]
        # Проверяется и раскрытый вид: запрет не должен обходиться через %COMSPEC%.
        if any(guard.is_blocked(v) for v in (app.command, os.path.expandvars(app.command), *app.processes)):
            raise ToolError(guard.FORBIDDEN_PROGRAM)
        return app

    def owns_process(self, process: str) -> bool:
        """Принадлежит ли процесс одной из разрешённых программ."""
        return not guard.is_blocked(process) and any(
            process.lower() == p.lower() for app in self.config.apps.values() for p in app.processes)

    def is_browser(self, name: str) -> bool:
        found = self.lookup(name)
        if found is None:
            return False
        key, app = found
        return key == BROWSER_APP or any(program_name(p) in BROWSERS for p in (app.command, *app.processes))

    def browser_processes(self) -> set[str]:
        """Имена процессов браузеров: известных и заданного в config.json."""
        own = self.config.apps.get(BROWSER_APP, AppSpec())
        return BROWSERS | {program_name(p) for p in own.processes}


class AppTools:
    def __init__(self, catalog: AppCatalog) -> None:
        self._catalog = catalog

    def _check_launch(self, app: AppSpec) -> None:
        guard.check_program(app.command, app.args, self._catalog.config.folders)

    def check_open(self, name: str) -> None:
        """Можно ли это запускать: те же проверки, что у open_app, без запуска."""
        app = self._catalog.get(name)
        command = os.path.expandvars(app.command)
        if not (command in APP_LINKS or STEAM_LINK.fullmatch(command)):
            if "://" in command or command.lower().startswith((*APP_LINKS, "steam:")):
                raise ToolError(LINKS_ONLY)
            self._check_launch(app)

    def open_app(self, name: str) -> str:
        app = self._catalog.get(name)
        command = os.path.expandvars(app.command)
        try:
            if command in APP_LINKS or STEAM_LINK.fullmatch(command):
                os.startfile(command)  # ссылка из config.json, а не от модели
            elif "://" in command or command.lower().startswith((*APP_LINKS, "steam:")):
                raise ToolError(LINKS_ONLY)
            else:
                self._check_launch(app)
                args = [os.path.expandvars(a) for a in app.args]
                # Без shell и без аргументов от модели; игры часто требуют свою рабочую папку.
                # Программа живёт отдельно от ассистента и при его остановке не закрывается.
                subprocess.Popen([command, *args], cwd=os.path.dirname(command) or None)
        except OSError as exc:
            raise ToolError(f"Не удалось запустить: проверьте путь в config.json ({exc}).") from exc
        return f"Запущено: {name}"

    def close_app(self, name: str) -> str:
        app = self._catalog.get(name)
        if not app.processes:
            raise ToolError("Для этой программы в config.json не указан process.")
        for process in app.processes:
            guard.check_process(process)
        # /F только если так явно задано в config.json: иначе программа может предложить сохраниться.
        force = ["/F"] if app.force_close else []
        if 0 not in [self._taskkill(process, force) for process in app.processes]:
            raise ToolError("Программа не запущена или не даёт себя закрыть.")
        return f"Отправлена команда закрытия: {name}"

    @staticmethod
    def _taskkill(process: str, force: list[str]) -> int:
        try:
            return subprocess.run(["taskkill", "/IM", process, *force], capture_output=True,
                                  timeout=TASKKILL_TIMEOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
        except subprocess.TimeoutExpired:
            log.warning("taskkill не ответил за %s с: %s", TASKKILL_TIMEOUT, process)
            return -1

    def open_url(self, url: str) -> str:
        url = url.strip()
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc or any(c.isspace() for c in url):
            raise ToolError("Можно открывать только адреса http и https.")
        web.check_public_name(url)  # браузер пользователя — с его входами в роутер и домашние сервисы
        browser =self._catalog.config.apps.get(BROWSER_APP)
        if browser and browser.command:
            self._catalog.get(BROWSER_APP)  # проверка на запрещённые программы
            self._check_launch(browser)
            try:
                subprocess.Popen([os.path.expandvars(browser.command), url])
            except OSError as exc:
                raise ToolError(f"Не удалось запустить браузер из config.json: {exc}") from exc
        elif not webbrowser.open(url):
            raise ToolError("Не удалось открыть браузер.")
        return "Страница открыта в браузере."

    def browser_search(self, query: str, engine: str = "google") -> str:
        if engine not in SEARCH_ENGINES:
            raise ToolError("Поисковики: google, youtube, yandex.")
        self.open_url(SEARCH_ENGINES[engine] + quote_plus(query))
        return f"Открыт поиск {engine}: {query}"
