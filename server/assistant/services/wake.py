"""Прослушивание микрофона ПК. Слово «Джарвис» ищется локально (Vosk);
в Gemini уходит только фраза после него. Работает, пока включено разрешение mic."""

import io
import logging
import os
import queue
import shutil
import threading
import time
import wave
import zipfile
from array import array
from collections import deque
from collections.abc import Callable
from pathlib import Path

from assistant.config import SERVER_DIR, Settings
from assistant.services.speech import Speaker, beep
from assistant.storage.permissions import Permissions

log = logging.getLogger(__name__)

RATE, BLOCK = 16000, 4000  # блок = 0,25 с
MODEL_NAME = "vosk-model-small-ru-0.22"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
DOWNLOAD_TIMEOUT = 60
RETRY_SECONDS = 15
PAUSE_SECONDS = 15      # пауза без продления истекает сама: окно могло упасть или потерять связь
PAUSE_WAIT = 2.0        # сколько ждать, пока освободится микрофон
MAX_PAUSES = 8          # окон с разговором
PAUSED = "на паузе: идёт разговор в окне"
RECORDING, EXECUTING = "записывает команду", "выполняет команду"

Handler = Callable[[bytes], str]


def models_dir() -> Path:
    path = SERVER_DIR / "models"
    if os.name == "nt" and not str(path).isascii():  # Vosk не открывает пути с русскими буквами
        path = Path(os.getenv("PROGRAMDATA", "C:/ProgramData")) / "jarvis-models"
    return path


def installed_model(settings: Settings) -> Path | None:
    path = Path(settings.vosk_model_path) if settings.vosk_model_path else models_dir() / MODEL_NAME
    return path if (path / "am").is_dir() else None


_models: dict[str, object] = {}
_models_lock = threading.Lock()


def load_model(path: Path):
    """Одна модель в памяти на всех: и для слова «Джарвис», и для конца фразы."""
    from vosk import Model, SetLogLevel

    with _models_lock:
        if str(path) not in _models:
            SetLogLevel(-1)
            _models[str(path)] = Model(str(path))
        return _models[str(path)]


def heard_wake(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text.lower() for word in words)


def loudness(block: bytes) -> float:
    samples = array("h", block)
    return (sum(s * s for s in samples) / len(samples)) ** 0.5 if samples else 0.0


def to_wav(blocks: list[bytes]) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(b"".join(blocks))
    return out.getvalue()


def record_command(next_block: Callable[[], bytes | None], preroll: list[bytes], threshold: float) -> list[bytes]:
    """Пишет до паузы 1,25 с после речи, до 4 с тишины сразу или максимум 15 с."""
    blocks, quiet, spoke = list(preroll), 0, False
    for index in range(60):
        block = next_block()
        if block is None:
            break
        blocks.append(block)
        if index < 2:  # 0,5 с: сигнал и хвост слова «Джарвис» не считаются началом команды
            continue
        if loudness(block) > threshold:
            spoke, quiet = True, 0
        else:
            quiet += 1
        if quiet >= (5 if spoke else 16):
            break
    return blocks


def download_model(folder: Path) -> Path:
    """Готовая модель появляется на месте целиком: прерванная загрузка не оставит её испорченной."""
    import httpx2

    target, archive, unpacked = folder / MODEL_NAME, folder / "model.zip", folder / "unpacked"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with httpx2.stream("GET", MODEL_URL, timeout=DOWNLOAD_TIMEOUT, follow_redirects=True) as response:
            response.raise_for_status()
            with open(archive, "wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        shutil.rmtree(unpacked, ignore_errors=True)
        with zipfile.ZipFile(archive) as packed:
            packed.extractall(unpacked)
        shutil.rmtree(target, ignore_errors=True)
        (unpacked / MODEL_NAME).replace(target)
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(unpacked, ignore_errors=True)
    return target


class WakeListener:
    """handler(wav_bytes) -> текст ответа; вызывается из фонового потока."""

    def __init__(self, settings: Settings, permissions: Permissions, speaker: Speaker) -> None:
        self._words = settings.wake_words
        self._debug = settings.jarvis_debug
        self._custom_model = settings.vosk_model_path
        self._permissions = permissions
        self._speaker = speaker
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status = "выключен"
        self._pauses: dict[str, float] = {}  # окно с разговором -> до какого времени пауза
        self._pause_lock = threading.Lock()
        self._released = threading.Event()  # микрофон не открыт и команда не выполняется
        self._released.set()

    def start(self, handler: Handler) -> None:
        self._stop.clear()
        with self._pause_lock:
            self._pauses.clear()
        self._thread = threading.Thread(target=self._run, args=(handler,), name="wake", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def stop(self, timeout: float = 3) -> None:
        """Блокирует, пока не освободится микрофон, но не дольше timeout."""
        self.request_stop()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None

    # Пока в окне открыт голосовой разговор, «Джарвис» молчит: иначе одну фразу выполнили бы оба.
    def pause(self, name: str) -> bool:
        """Берёт или продлевает паузу. True, когда микрофон отпущен и начатая команда закончена."""
        with self._pause_lock:
            self._expire()
            if name not in self._pauses and len(self._pauses) >= MAX_PAUSES:
                return False
            self._pauses[name] = time.monotonic() + PAUSE_SECONDS
        return self._released.wait(PAUSE_WAIT)

    def resume(self, name: str) -> None:
        with self._pause_lock:
            self._pauses.pop(name, None)

    def paused(self, besides: str = "") -> bool:
        """besides — чью паузу не считать."""
        with self._pause_lock:
            self._expire()
            return any(name != besides for name in self._pauses)

    def busy(self) -> bool:
        """Сейчас записывается или выполняется команда: пауза оборвала бы её."""
        return self.status in (RECORDING, EXECUTING)

    def _expire(self) -> None:
        now = time.monotonic()
        self._pauses = {name: until for name, until in self._pauses.items() if until > now}

    def _claim(self) -> bool:
        """Занять микрофон. Под одной блокировкой с pause(): пауза либо уже видна, либо дождётся освобождения."""
        with self._pause_lock:
            self._expire()
            if self._pauses:
                return False
            self._released.clear()
            return True

    def _active(self) -> bool:
        return not self._stop.is_set() and self._permissions.allowed("mic") and not self.paused()

    def _model_path(self) -> Path:
        if self._custom_model:
            return Path(self._custom_model)
        target = models_dir() / MODEL_NAME
        if not (target / "am").is_dir():
            self.status = "скачивается модель распознавания (~45 МБ)"
            download_model(models_dir())
        return target

    def _run(self, handler: Handler) -> None:
        model = None
        while not self._stop.is_set():
            if not self._permissions.allowed("mic"):
                self.status = "выключен"
                self._stop.wait(1)
                continue
            try:
                if model is None:
                    path = self._model_path()
                    self.status = "загружается"
                    model = load_model(path)
                if not self._claim():
                    self.status = PAUSED
                    self._stop.wait(0.3)
                    continue
                try:
                    self._listen(model, handler)
                finally:
                    self._released.set()
            except Exception as exc:
                log.warning("Модуль «Джарвис»: %r", exc)
                self.status = f"ошибка: {exc}"[:200]
                self._stop.wait(RETRY_SECONDS)

    def _listen(self, model, handler: Handler) -> None:
        import sounddevice
        from vosk import KaldiRecognizer

        blocks: queue.Queue[bytes] = queue.Queue(maxsize=200)

        def on_audio(data, frames, when, status) -> None:
            try:
                blocks.put_nowait(bytes(data))
            except queue.Full:
                pass  # пока выполняется команда, лишний звук не нужен

        def next_block() -> bytes | None:
            if not self._active():
                return None
            try:
                return blocks.get(timeout=2)
            except queue.Empty:
                return None

        recognizer = KaldiRecognizer(model, RATE)
        recent: deque[bytes] = deque(maxlen=8)  # 2 с до активации: команда могла прозвучать слитно
        levels: deque[float] = deque(maxlen=40)
        with sounddevice.RawInputStream(samplerate=RATE, blocksize=BLOCK, dtype="int16", channels=1,
                                        callback=on_audio):
            self.status = "слушает"
            while (block := next_block()) is not None:
                recent.append(block)
                levels.append(loudness(block))
                if not self._recognized(recognizer, block):
                    continue
                self.status = RECORDING
                threshold = max(300.0, sorted(levels)[len(levels) // 5] * 3)
                threading.Thread(target=beep, daemon=True).start()
                command = record_command(next_block, list(recent), threshold)
                if not self._active():
                    break
                self.status = EXECUTING
                self._execute(handler, to_wav(command))
                while not blocks.empty():  # не слушать собственный ответ
                    blocks.get_nowait()
                recent.clear()
                recognizer.Reset()
                self.status = "слушает"

    def _recognized(self, recognizer, block: bytes) -> bool:
        if recognizer.AcceptWaveform(block):
            result = recognizer.Result()
            if self._debug:
                log.info("Услышано: %s", result)
        else:
            result = recognizer.PartialResult()
        return heard_wake(result, self._words)

    def _execute(self, handler: Handler, wav: bytes) -> None:
        ticket = self._speaker.ticket()  # «стоп», нажатый пока готовится ответ, отменит и его озвучку
        try:
            text = handler(wav)
        except Exception as exc:
            if self._stop.is_set():  # команда прервана остановкой ассистента
                return
            log.warning("Команда голосом не выполнена: %r", exc)
            text = str(getattr(exc, "detail", "Не получилось выполнить команду."))
        try:
            self._speaker.speak(text, ticket)
        except Exception as exc:  # ответ уже в чате: из-за голоса слушать не перестаём
            log.warning("Ответ не озвучен: %s", exc)
