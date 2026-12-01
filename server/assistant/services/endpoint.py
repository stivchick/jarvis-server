"""Закончил ли пользователь мысль: после вопроса долго ждать незачем, а после «потому что…» нужно подождать.

Слова распознаёт Vosk на этом ПК. В Gemini, чат, журнал и на диск ничего не попадает: наружу идёт только одно из трёх
слов, от которого зависит лишь длина паузы. Модель — та же, что у «Джарвиса»; сама она здесь не скачивается."""

import json
import logging
import threading
import wave
from io import BytesIO

from assistant.config import Settings
from assistant.core import command
from assistant.services import wake

log = logging.getLogger(__name__)

DONE, MORE, UNKNOWN = "done", "more", "unknown"
MAX_SECONDS = 4.5  # клиент присылает последние 4 с
MAX_BYTES = int(MAX_SECONDS * wake.RATE) * 2 + 1024

# На этих словах мысль не кончается (ё заменено на е).
UNFINISHED = frozenset("""
    и а но или либо что чтобы чтоб если потому поэтому когда пока хотя ли как где куда откуда
    который которая которое которые которую которого которой потом затем также еще типа короче значит вот ну э эм мм
    в во на с со к ко у о об от до из за по под над при про для без через между после перед около
    не ни мой моя мое мою твой этот эта какой какая какую какие чей очень самый самая and or the to of
""".split())
QUESTIONS = frozenset("""
    что кто где куда откуда когда почему зачем как какой какая какое какие какую каком какого сколько чей чья чье
    ли разве неужели можешь можно нужно чем кому кого what who where when why how which
""".split())
ORDERS = (*command.WINDOW, *command.WRITE, *command.FOLDER, *command.COPY, *command.MOVE, *command.DELETE,
          "переска", "расскаж", *command.DOWNLOAD, "скажи", "напомни", "найди", "поставь", "объясни", "помоги",
          "посчитай", "переведи", "останов")


def judge(text: str) -> str:
    words = command.WORD.findall(text.lower().replace("ё", "е"))
    if not words:
        return UNKNOWN
    if words[-1] in UNFINISHED:
        return MORE
    if len(words) < 2 or words[-1].startswith(ORDERS):  # «открой…», «а потом запиши…»: сейчас назовёт что
        return UNKNOWN
    if QUESTIONS.intersection(words) or any(word.startswith(ORDERS) for word in words):
        return DONE
    return UNKNOWN


class Endpoint:
    """Любая неудача — UNKNOWN: тогда разговор ждёт обычную паузу."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model = None
        self._loading: threading.Thread | None = None
        self._lock = threading.Lock()  # одна проверка за раз, лишние не копятся

    def check(self, wav: bytes) -> str:
        if not self._lock.acquire(blocking=False):
            return UNKNOWN
        try:
            pcm = _pcm(wav)
            if pcm is None or not self._ready():
                return UNKNOWN
            from vosk import KaldiRecognizer

            recognizer = KaldiRecognizer(self._model, wake.RATE)
            # Если внутри отрывка была пауза, прежняя часть отдаётся отдельно: судим по всему тексту.
            before = json.loads(recognizer.Result()) if recognizer.AcceptWaveform(pcm) else {}
            after = json.loads(recognizer.FinalResult())
            return judge(f"{before.get('text', '')} {after.get('text', '')}")
        except Exception as exc:
            log.warning("Конец фразы не определён: %s", type(exc).__name__)
            return UNKNOWN
        finally:
            self._lock.release()

    def _ready(self) -> bool:
        """Загрузка идёт несколько секунд, поэтому в фоне: первые паузы обойдутся без неё."""
        if self._model is None and self._loading is None:
            self._loading = threading.Thread(target=self._load, name="endpoint", daemon=True)
            self._loading.start()
        return self._model is not None

    def _load(self) -> None:
        try:
            path = wake.installed_model(self._settings)
            if path is None:
                log.info("Модели Vosk нет: конец фразы определяется только по паузе")
                return
            self._model = wake.load_model(path)
        except Exception as exc:
            log.warning("Модель для конца фразы не загружена: %r", exc)


def _pcm(wav: bytes) -> bytes | None:
    try:
        with wave.open(BytesIO(wav)) as file:
            if (file.getnchannels(), file.getsampwidth(), file.getframerate()) != (1, 2, wake.RATE):
                return None
            return file.readframes(int(MAX_SECONDS * wake.RATE))
    except (wave.Error, EOFError):
        return None
