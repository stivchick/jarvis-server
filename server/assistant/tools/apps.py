"""Программы, игры и браузер. Только то, что разрешено в config.json; без командной строки."""

import logging
import os
import re
import subprocess
import time
import webbrowser
from typing import Any
from urllib.parse import quote_plus, urlsplit

from assistant.config import AppSpec, PcConfig
from assistant.errors import ToolError
from assistant.tools import activation, guard, web
from assistant.tools.guard import program_name

log = logging.getLogger(__name__)

BROWSERS = {"chrome", "msedge", "firefox", "opera", "brave", "browser", "vivaldi", "iexplore"}
BROWSER_APP = "браузер"  # особое название в config.json: в нём открываются сайты
APP_LINKS = ("tg:", "whatsapp:", "discord:", "spotify:", "ms-settings:")
STEAM_LINK = re.compile(r"steam://(rungameid/\d+|open/main)")
LINKS_ONLY = "Из ссылок разрешены только steam://rungameid/..., tg:, whatsapp:, discord:, spotify:, ms-settings:."
SEARCH_ENGINES = {
    "google": "https://www.google.com/search?q=",
    "youtube": "https://www.youtube.com/results?search_query=",
    "yandex": "https://yandex.ru/search/?text=",
}
TASKKILL_TIMEOUT = 15
BROWSER_WAIT = 8.0   # открытый адрес: сколько ждать окно браузера
BROWSER_SETTLE = 0.6
# Разговорные и русские названия. Сопоставляются с названием, псевдонимами, процессом и командой из config.json:
# так «телеграм» находит программу «telegram» (процесс Telegram.exe), даже если псевдоним не записан.
KNOWN = {
    "telegram": ("телеграм", "телеграмм", "телега", "тг", "telegram desktop"),
    "discord": ("дискорд", "дискорт"),
    "steam": ("стим",),
    "spotify": ("спотифай", "спотифи", "спотик"),
    "chrome": ("хром", "гугл хром", "google chrome", "хрома"),
    "msedge": ("эдж", "едж", "edge", "майкрософт эдж", "microsoft edge"),
    "firefox": ("фаерфокс", "файрфокс", "мозилла", "mozilla"),
    "opera": ("опера",),
    "yandex": ("яндекс браузер", "яндекс", "browser yandex"),
    "winword": ("ворд", "word", "microsoft word", "майкрософт ворд"),
    "excel": ("эксель", "ексель", "microsoft excel"),
    "powerpnt": ("пауэрпоинт", "повер поинт", "powerpoint", "презентации"),
    "code": ("вс код", "вскод", "vs code", "vscode", "visual studio code", "визуал студио код"),
    "explorer": ("проводник", "файловый менеджер"),
    "notepad": ("блокнот",),
    "calc": ("калькулятор", "calculator"),
    "ms-settings": ("настройки", "параметры", "настройки windows", "параметры windows", "settings"),
    "obs64": ("обс", "obs", "obs studio"),
    "whatsapp": ("ватсап", "вотсап", "воцап"),
    "vlc": ("влц", "vlc плеер"),
}
GENERIC = ("приложение", "программу", "программа", "прогу", "игру", "игра", "app", "the")


class AppCatalog:
    """Поиск программы из config.json по названию или псевдониму."""

    def __init__(self, config: PcConfig) -> None:
        self.config = config
        # Персональный профиль (storage/profile.py): алиасы программ и браузер по умолчанию. Выбирает только среди
        # программ из config.json — нового не разрешает.
        self.profile: Any = None

    def names(self) -> list[str]:
        return list(self.config.apps)

    def matches(self, name: str) -> list[tuple[str, AppSpec]]:
        """Подходящие программы: точное название или псевдоним, иначе — по разговорному названию (KNOWN), основе слова
        («телегу») и имени процесса или команды. Несколько — значит, нужен выбор."""
        return self._matches(name, personal=True)

    def _matches(self, name: str, personal: bool) -> list[tuple[str, AppSpec]]:
        wanted = _norm(name)
        if not wanted:
            return []
        # Порядок: точное название из config.json, алиас пользователя («работа» — VS Code), браузер по умолчанию,
        # псевдонимы из config.json, разговорные названия. Явно названная программа всегда важнее предпочтения.
        named = [(key, app) for key, app in self.config.apps.items() if wanted == key]
        if named:
            return named[:1]
        if personal and self.profile is not None:
            target = self.profile.alias_target(name, "app")
            found = self._matches(target, personal=False) if target else []
            if len(found) == 1:
                return found
            if wanted in ("браузер", "browser"):
                preferred = self.preferred_browser()
                if preferred:
                    return [preferred]
        exact = [(key, app) for key, app in self.config.apps.items() if wanted in app.aliases]
        if exact:
            return exact[:1]
        tokens = {wanted}
        for canonical, variants in KNOWN.items():
            if wanted == canonical or any(wanted == v or _similar(v, wanted) for v in variants):
                tokens.add(canonical)
        if wanted in ("браузер", "browser"):
            return [(key, app) for key, app in self.config.apps.items() if self._browser(key, app)][:1] or []
        found = []
        for key, app in self.config.apps.items():
            identity = _identity(key, app)
            if any(token in identity for token in tokens) or any(_similar(n, wanted) for n in (key, *app.aliases)):
                found.append((key, app))
        return found

    def lookup(self, name: str) -> tuple[str, AppSpec] | None:
        found = self.matches(name)
        return found[0] if len(found) == 1 else None

    def titles(self, name: str) -> list[str]:
        """Все названия программы: по ним видно, назвал ли её пользователь сам (с разговорными из KNOWN)."""
        found = self.lookup(name)
        if not found:
            return []
        identity = _identity(*found)
        known = [v for canonical, variants in KNOWN.items() if canonical in identity for v in (canonical, *variants)]
        personal = []
        if self.profile is not None:  # пользователь мог назвать программу своим словом
            personal = [a["alias"] for a in self.profile.aliases("app")
                        if (self._matches(a["target"], personal=False) or [(None,)])[0][0] == found[0]]
            preferred = self.preferred_browser()
            if preferred and preferred[0] == found[0]:
                personal += ["браузер", "browser"]
        return [found[0], *found[1].aliases, *known, *personal]

    def preferred_browser(self) -> tuple[str, AppSpec] | None:
        """Браузер из предпочтений, если это разрешённая программа-браузер."""
        wanted = self.profile.pref("browser") if self.profile is not None else ""
        found = self._matches(wanted, personal=False) if wanted else []
        return found[0] if len(found) == 1 and self._browser(*found[0]) else None

    def get(self, name: str) -> AppSpec:
        """Разрешённая программа или отказ."""
        found = self.matches(name)
        if len(found) > 1:
            raise ToolError(f"Подходят несколько программ: {', '.join(k for k, _ in found)}. Спроси, какую открыть.")
        if not found:
            raise ToolError(f"Программа не разрешена. Разрешены: {', '.join(self.names()) or 'никакие'}.")
        app = found[0][1]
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
        return found is not None and self._browser(*found)

    @staticmethod
    def _browser(key: str, app: AppSpec) -> bool:
        return key == BROWSER_APP or any(program_name(p) in BROWSERS for p in (app.command, *app.processes))

    def browser_processes(self) -> set[str]:
        """Имена процессов браузеров: известных и заданного в config.json."""
        own = self.config.apps.get(BROWSER_APP, AppSpec())
        return BROWSERS | {program_name(p) for p in own.processes}


def _norm(name: str) -> str:
    words = str(name).strip().lower().replace("ё", "е").split()
    while len(words) > 1 and words[0] in GENERIC:
        words = words[1:]
    return " ".join(words)


def _similar(name: str, word: str) -> bool:
    """«телегу» и «телега», «дискорде» и «дискорд»: окончания разные, основа одна (у одного слова)."""
    name, word = name.lower(), word.lower()
    if name == word:
        return True
    if " " in name or " " in word or len(name) < 4:
        return False
    stem = name.rstrip("аеиоуыэюяьй") or name
    return len(stem) >= 3 and word.startswith(stem) and len(word) - len(stem) <= 3


def _identity(key: str, app: AppSpec) -> set[str]:
    """Под какими именами программа известна: название, псевдонимы, процессы и команда без .exe."""
    names = {key, *app.aliases, *(program_name(p) for p in app.processes)}
    command = os.path.expandvars(app.command)
    names.add(program_name(command) if "://" not in command else command)
    names.add(command.rstrip(":").lower())
    return {n.lower() for n in names if n} | {w for n in names for w in n.lower().split() if len(w) > 2}


def _report(name: str, shown: activation.Shown, launched: bool) -> str:
    if shown.ok:
        return f"{name} открыт: окно на переднем плане." if not launched else f"{name} запущен, окно на переднем плане."
    return (f"{name}: окно есть, но Windows не дала вывести его на передний план (оно подсвечено на панели "
            "задач). Так и скажи пользователю.")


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

    def open_app(self, name: str, background: bool = False, new_window: bool = False) -> str:
        """Показать программу: уже открытое окно — активировать (свёрнутое — восстановить); нет окна — запустить
        (программа из трея на повторный запуск обычно показывает своё окно), дождаться окна и активировать.
        background — запустить, не переключаясь; new_window — запустить ещё раз, даже если окно уже есть."""
        app = self._catalog.get(name)
        processes = activation.processes_of(app.processes, app.command, app.args)
        if processes and not new_window:
            found = activation.windows_of(processes)
            if found:
                if background:
                    return f"{name} уже открыт; переключаться не стал."
                return _report(name, activation.show(found[0]), launched=False)
        before = activation.snapshot()
        self._launch(app, name, background)
        if background:
            return f"{name}: запуск начат в фоне."
        window = activation.wait_for(processes, before)
        if window is None:
            return (f"{name}: запуск начат, но окно не появилось за {int(activation.WAIT_SECONDS)} с (программа ещё "
                    "загружается, свёрнута в трей или работает без окна). Не говори, что окно открыто.")
        return _report(name, activation.show(window), launched=True)

    def _launch(self, app: AppSpec, name: str, background: bool = False) -> None:
        command = os.path.expandvars(app.command)
        try:
            if command in APP_LINKS or STEAM_LINK.fullmatch(command):
                os.startfile(command)  # ссылка из config.json, а не от модели
            elif "://" in command or command.lower().startswith((*APP_LINKS, "steam:")):
                raise ToolError(LINKS_ONLY)
            else:
                self._check_launch(app)
                args = [os.path.expandvars(a) for a in app.args]
                extra = {}
                if background and os.name == "nt":  # просьба «в фоне»: окно свёрнутым и без фокуса
                    startup = subprocess.STARTUPINFO()
                    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE
                    extra["startupinfo"] = startup
                # Без shell и без аргументов от модели; игры часто требуют свою рабочую папку.
                # Программа живёт отдельно от ассистента и при его остановке не закрывается.
                subprocess.Popen([command, *args], cwd=os.path.dirname(command) or None, **extra)
        except OSError as exc:
            raise ToolError(f"Не удалось запустить {name}: проверьте путь в config.json ({exc}).") from exc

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
        preferred = self._catalog.preferred_browser()  # браузер по умолчанию для Джарвиса, если задан
        key = preferred[0] if preferred else BROWSER_APP
        browser = self._catalog.config.apps.get(key)
        if browser and browser.command:
            self._catalog.get(key)  # проверка на запрещённые программы
            self._check_launch(browser)
            try:
                subprocess.Popen([os.path.expandvars(browser.command), url])
            except OSError as exc:
                raise ToolError(f"Не удалось запустить браузер из config.json: {exc}") from exc
        elif not webbrowser.open(url):
            raise ToolError("Не удалось открыть браузер.")
        return "Страница открыта в браузере; " + self.show_browser(wait=True)

    def browser_processes(self) -> set[str]:
        return {name + ".exe" for name in self._catalog.browser_processes()}

    def show_browser(self, wait: bool = False) -> str:
        """Вывести браузер на передний план (последнее его окно — то, где открылась вкладка). Итог — как есть."""
        if os.name != "nt":
            return "браузер на переднем плане не проверен."
        processes = self.browser_processes()
        if wait:
            time.sleep(BROWSER_SETTLE)  # браузер сначала обрабатывает адрес и выбирает окно для вкладки
            window = activation.wait_for(processes, set(), BROWSER_WAIT)
        else:
            window = next(iter(activation.windows_of(processes)), None)
        if window is None:
            return "окно браузера не найдено."
        if activation.show(window).ok:
            return "браузер на переднем плане."
        return "Windows не дала вывести браузер на передний план (он подсвечен на панели задач)."

    def browser_search(self, query: str, engine: str = "google") -> str:
        if engine not in SEARCH_ENGINES:
            raise ToolError("Поисковики: google, youtube, yandex.")
        shown = self.open_url(SEARCH_ENGINES[engine] + quote_plus(query.strip()))
        return f"Открыт поиск {engine}: {query}. " + shown.partition("; ")[2]
