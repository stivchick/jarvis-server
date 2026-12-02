"""Действия, ждущие кнопки пользователя."""

import secrets
import time
from dataclasses import dataclass

from assistant.core.tool import Args

CONFIRM_SECONDS = 300
# Устаревшие хранятся сутки: нажавший старую кнопку увидит объяснение в том же чате.
KEEP_SECONDS = 24 * 3600


@dataclass(frozen=True)
class PendingAction:
    expires: float
    tool: str
    args: Args
    chat: str = ""
    task: str = ""  # кнопка задачи: после решения задача продолжается

    @property
    def expired(self) -> bool:
        return self.expires < time.time()


class PendingActions:
    def __init__(self) -> None:
        self._items: dict[str, PendingAction] = {}

    def add(self, tool: str, args: Args, chat: str, task: str = "") -> str:
        now = time.time()
        for key, action in list(self._items.items()):
            if action.expires + KEEP_SECONDS < now:
                self._items.pop(key, None)
        key = secrets.token_urlsafe(16)
        self._items[key] = PendingAction(now + CONFIRM_SECONDS, tool, args, chat, task)
        return key

    def active(self, key: str) -> bool:
        action = self._items.get(key)
        return action is not None and action.expires > time.time()

    def take(self, key: str) -> PendingAction | None:
        """Однократно: второй нажавший ту же кнопку получит None."""
        return self._items.pop(key, None)

    def put_back(self, key: str, action: PendingAction) -> None:
        """Кнопка, которую задача пока не может принять: остаётся в силе с прежним сроком."""
        self._items.setdefault(key, action)

    def drop(self, keys: list[str]) -> None:
        """Кнопки, которые больше не действуют (задачу продолжили или отменили без них)."""
        for key in keys:
            self._items.pop(key, None)

    def clear(self) -> None:
        self._items.clear()
