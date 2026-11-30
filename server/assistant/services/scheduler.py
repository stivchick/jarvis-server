"""Фоновая проверка напоминаний: сигнал на ПК. Клиенты забирают их опросом."""

import asyncio
import logging

from assistant.services.speech import alert
from assistant.storage.notes import ReminderStore

log = logging.getLogger(__name__)

PERIOD_SECONDS = 5


async def run(reminders: ReminderStore) -> None:
    while True:
        try:
            for item in await asyncio.to_thread(reminders.take_new_due):
                log.info("Наступило напоминание №%s", item["id"])
                alert()
        except Exception:
            log.exception("Ошибка планировщика напоминаний")
        await asyncio.sleep(PERIOD_SECONDS)
