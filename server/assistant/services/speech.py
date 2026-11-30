"""Звуки и голос Windows. На других системах ничего не делает, кроме учёта команды «стоп»."""

import logging
import math
import os
import re
import threading
import time
from typing import Any

log = logging.getLogger(__name__)

MAX_SPOKEN_CHARS = 1500
RUSSIAN = "Language=419"
ASYNC, PURGE, NOT_XML = 1, 2, 16  # говорить в фоне; выбросить очередь; без XML-команд в тексте
POLL_MS = 20
RULE = re.compile(r"\s*[-─━═_*]{3,}\s*")
HEADING = re.compile(r"^\s*#{1,6}\s+")
BULLET = re.compile(r"^\s*[-*•]\s+")


def beep() -> None:
    """Сигнал «слушаю команду»."""
    if os.name == "nt":
        import winsound

        winsound.Beep(880, 180)


def alert() -> None:
    """Сигнал напоминания."""
    if os.name == "nt":
        import winsound

        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)


def plain_speech(text: str) -> str:
    """Текст для голоса: без значков разметки (core/style.py). Схемы и разделители не читаются."""
    spoken, code = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            code = not code
            if code:
                spoken.append("Схема на экране.")
            continue
        if code or RULE.fullmatch(line):
            continue
        line = BULLET.sub("", HEADING.sub("", line))
        spoken.append(line.replace("**", "").replace("`", "").replace("→", ", "))
    return "\n".join(line for line in spoken if line.strip())


def sapi_rate(speed: float) -> int:
    """Во сколько раз быстрее -> шкала SAPI от -10 до 10, где 10 — втрое быстрее обычного."""
    return max(-10, min(10, round(10 * math.log(speed, 3))))


class Speaker:
    """Голос ассистента на ПК и общая команда «стоп озвучка» для всех устройств.

    stop() обрывает звук и отменяет всё, что было запрошено до неё, в том числе ответ, который ещё
    генерируется: он придёт текстом, но не прозвучит. Генерацию и текст stop() не трогает."""

    def __init__(self, speed: float) -> None:
        self.speed = speed
        self._lock = threading.Lock()  # говорит кто-то один
        self._stop_id = 0
        self._stopped_at = 0.0

    def ticket(self) -> int:
        """Берётся в начале запроса: если до озвучки нажмут «стоп», ответ не прозвучит."""
        return self._stop_id

    def stop(self) -> None:
        # Растёт и после перезапуска: клиенты узнают новую команду по номеру больше прежнего.
        self._stop_id = max(self._stop_id + 1, int(time.time() * 1000))
        self._stopped_at = time.monotonic()

    def state(self) -> dict[str, Any]:
        """Для клиентов: скорость речи и последняя команда «стоп» (номер и сколько секунд назад)."""
        ago = round(time.monotonic() - self._stopped_at, 2) if self._stop_id else None
        return {"rate": self.speed, "stop_id": self._stop_id, "stopped_ago": ago}

    def speak(self, text: str, ticket: int) -> None:
        """Говорит, пока не закончит или пока не нажмут «стоп»."""
        text = plain_speech(text)
        if os.name != "nt" or not text:
            return
        import comtypes

        problem = ""
        with self._lock:
            if ticket != self._stop_id:
                return
            comtypes.CoInitialize()
            try:
                self._play(self._voice(), text[:MAX_SPOKEN_CHARS], ticket)
            except Exception as exc:  # исключение держит голос: отпустить его нужно до CoUninitialize
                problem = repr(exc)
            finally:
                comtypes.CoUninitialize()
        if problem:
            raise RuntimeError(f"Голос Windows недоступен: {problem}")

    def _voice(self):
        """Системный голос; русский, если установлен."""
        import comtypes.client

        voice = comtypes.client.CreateObject("SAPI.SpVoice")
        russian = voice.GetVoices(RUSSIAN)
        if russian.Count:
            voice.Voice = russian.Item(0)
        voice.Rate = sapi_rate(self.speed)
        return voice

    def _play(self, voice, text: str, ticket: int) -> None:
        voice.Speak(text, ASYNC | NOT_XML)
        # Запас с избытком: предел нужен, только если звуковое устройство пропало и конца не будет.
        deadline = time.monotonic() + 30 + len(text) / 4
        while not voice.WaitUntilDone(POLL_MS):
            if ticket != self._stop_id or time.monotonic() > deadline:
                voice.Speak("", ASYNC | PURGE)
                return
