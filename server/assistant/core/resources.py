"""Общие ресурсы, которые меняют инструменты: рабочий стол и файлы в папках пользователя.

Одно действие над ресурсом за раз — для всех: обычного ответа, задачи, кнопки и шагов сценария (все они идут через
Agent.execute). Замок держит поток самого инструмента и отпускает, только когда функция действительно закончилась:
истечение ожидания у вызывающего (TimeoutError) замок не отпускает, и следующее действие не начнётся поверх
незаконченного. Ждущий не ставится в очередь «на потом»: не дождался — отказ, и действие не выполнится позже.

Ручные действия пользователя замок не останавливает: поэтому ввод с клавиатуры сам проверяет активное окно перед каждым
символом, а закрытие окна идёт по заголовку, замороженному на кнопке."""

import asyncio
import threading
import time

from assistant.errors import ToolError

DESKTOP, FILES = "desktop", "files"
TITLES = {DESKTOP: "управление компьютером", FILES: "изменение файлов"}
WAIT_SECONDS = 20  # сколько ждать занятый ресурс; дальше — отказ, а не очередь
POLL = 0.05


class Resources:
    def __init__(self, wait: float = WAIT_SECONDS) -> None:
        self._locks = {name: threading.Lock() for name in TITLES}
        self.wait = wait

    def busy(self, name: str) -> bool:
        return self._locks[name].locked()

    async def acquire(self, name: str) -> threading.Lock:
        """Опросом, а не потоком: отменённый ждущий ничего не захватит после отмены."""
        lock = self._locks[name]
        deadline = time.monotonic() + self.wait
        while not lock.acquire(blocking=False):
            if time.monotonic() >= deadline:
                raise ToolError(f"Сейчас идёт другое действие ({TITLES[name]}): это не выполнено, повторите позже.")
            await asyncio.sleep(POLL)
        return lock
