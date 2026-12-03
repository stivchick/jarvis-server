"""Переключатели прав. Читаются из файла перед каждым действием, меняются из клиентов.
У модели нет инструмента, который менял бы права."""

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

TITLES = {
    "browser": "Браузер и сайты",
    "apps": "Программы, окна, игры, громкость",
    "files": "Файлы: поиск, чтение, изменение, отправка, скачивание",
    "mic": "Микрофон ПК: «Джарвис»",
    "power": "Выключение ПК с телефона",
    "screen": "Показ экрана ПК на телефоне",
    # JARVIS Vision (server/VISION.md). Отдельно от «screen»: показать экран пользователю — не то же, что отправить
    # снимок в Gemini. Все выключены, пока пользователь не включит сам (первое использование объясняет, что
    # изображение уходит в Gemini API).
    "vision": "Анализ изображений: выбранные фото и снимки уходят в Gemini",
    "vision_screen": "Анализ экрана ПК: снимок монитора по просьбе уходит в Gemini",
    "vision_keep": "Хранить отправленные изображения до срока (для вопросов по ним)",
    # Внешние сервисы (server/INTEGRATIONS.md). Доступ, выданный сервисом при подключении, ещё не разрешает Джарвису
    # пользоваться им: нужен и этот переключатель. Все выключены, пока пользователь не включит сам.
    "gmail_read": "Gmail: чтение писем",
    "gmail_draft": "Gmail: черновики",
    "gmail_send": "Gmail: отправка писем (всегда кнопкой)",
    "gmail_modify": "Gmail: отметки прочтения и архив",
    "calendar_read": "Календарь: просмотр",
    "calendar_write": "Календарь: создание и изменение событий",
    "drive_read": "Google Диск: поиск и чтение",
    "drive_write": "Google Диск: создание и загрузка",
    "docs_read": "Google Документы: чтение",
    "docs_write": "Google Документы: создание и изменение",
    "github_read": "GitHub: чтение репозиториев",
    "github_write": "GitHub: issues и комментарии",
    "mcp": "MCP: инструменты подключённых серверов",
    # JARVIS Live (server/LIVE.md): голос, камера и экран в реальном времени уходят в Gemini Live API. Голос не
    # разрешает видео, анализ изображений не разрешает непрерывное наблюдение. Все выключены.
    "live_audio": "Live: разговор в реальном времени (голос уходит в Gemini)",
    "live_camera": "Live: кадры камеры телефона во время разговора",
    "live_screen": "Live: кадры экрана ПК во время разговора",
}
VISION_PERMISSIONS = ("vision", "vision_screen", "vision_keep")
LIVE_PERMISSIONS = ("live_audio", "live_camera", "live_screen")
INTEGRATION_PERMISSIONS = tuple(name for name in TITLES if ("_" in name or name == "mcp")
                                and name not in VISION_PERMISSIONS + LIVE_PERMISSIONS)
DEFAULTS = {"browser": True, "apps": True, "files": True, "mic": False, "power": True, "screen": False,
            **{name: False for name in VISION_PERMISSIONS + LIVE_PERMISSIONS}, **{name: False for name in INTEGRATION_PERMISSIONS}}


class Permissions:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._broken = False

    def get_all(self) -> dict[str, bool]:
        try:
            with self._lock:  # Windows не даёт заменить файл, пока его читают
                text = self.path.read_text(encoding="utf-8-sig")
            saved = json.loads(text)
            values = {name: saved.get(name, default) is True for name, default in DEFAULTS.items()}
        except FileNotFoundError:
            values = dict(DEFAULTS)
        except (OSError, ValueError, AttributeError) as exc:
            if not self._broken:  # читается постоянно: предупреждаем один раз
                log.warning("%s не прочитан, всё запрещено: %s", self.path.name, exc)
            self._broken = True
            return {name: False for name in DEFAULTS}
        self._broken = False
        return values

    def allowed(self, name: str) -> bool:
        return self.get_all().get(name, False)

    def update(self, changes: dict[str, Any]) -> dict[str, bool]:
        with self._lock:
            values = self.get_all()
            values.update({k: v is True for k, v in changes.items() if k in DEFAULTS})
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(values, indent=2), encoding="utf-8")
            for attempt in range(10):
                try:
                    temp.replace(self.path)
                    break
                except PermissionError:  # файл на миг занят антивирусом или редактором
                    if attempt == 9:
                        raise
                    time.sleep(0.05)
            return values
