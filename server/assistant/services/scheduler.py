"""Фоновая проверка напоминаний (сигнал на ПК; клиенты забирают их опросом) и триггеров."""

import asyncio
import logging

from assistant.services.speech import alert
from assistant.services.triggers import Triggers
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


async def run_triggers(triggers: Triggers) -> None:
    """Отдельно от напоминаний: чтение датчиков занимает секунды и не должно их задерживать."""
    while True:
        try:
            await asyncio.to_thread(triggers.tick)
        except Exception:
            log.exception("Ошибка проверки триггеров")
        await asyncio.sleep(PERIOD_SECONDS)
