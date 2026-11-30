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
}
DEFAULTS = {"browser": True, "apps": True, "files": True, "mic": False, "power": True, "screen": False}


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
