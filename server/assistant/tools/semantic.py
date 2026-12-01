"""Поиск файлов по смыслу. Текст читается и сравнивается только на этом компьютере (Ollama).

Модель-собеседник получает одни пути. Отрывки показывает пользователю сам сервер, мимо неё: содержимое файлов
из-за поиска никуда не уходит. Каждый путь проверяется и при индексации, и ещё раз при выдаче."""

import logging
import math
import os
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from assistant.errors import ToolError
from assistant.services.ollama import QUERY_TIMEOUT, OllamaEmbedder, OllamaError
from assistant.storage.vectors import Chunk, VectorStore
from assistant.tools.browse import FolderBrowser
from assistant.tools.files import MAX_READ_BYTES, TEXT_TYPES, FileTools, Folders

log = logging.getLogger(__name__)

ASLEEP = "Модель поиска спит: запустите Ollama на компьютере и повторите."
CHUNK_CHARS, OVERLAP_CHARS = 1000, 150
MAX_FILE_CHUNKS = 120    # примерно 100 тысяч знаков одного файла
MAX_CHUNKS = 20_000      # во всём индексе
BATCH = 16
MAX_FILES = 5
FRAGMENT_CHARS = 280
MAX_QUERY_CHARS = 500
MIN_LIKENESS = 0.35
FIRST_DELAY, SCAN_SECONDS, RETRY_SECONDS = 20, 600, 60
IN_CLOUD = 0x1000 | 0x40000 | 0x400000  # файл только в облаке (OneDrive): чтение скачало бы его


def split_text(text: str) -> list[tuple[int, int]]:
    """Границы отрывков с перекрытием; конец по возможности на границе слова."""
    parts: list[tuple[int, int]] = []
    start = 0
    while start < len(text) and len(parts) < MAX_FILE_CHUNKS:
        end = min(len(text), start + CHUNK_CHARS)
        if end < len(text):
            space = max(text.rfind(mark, start + CHUNK_CHARS // 2, end) for mark in " \n")
            end = space if space > 0 else end
        if text[start:end].strip():
            parts.append((start, end))
        if end == len(text):
            break
        start = end - OVERLAP_CHARS
    return parts


def _unit(vector: list[float]) -> list[float]:
    size = math.sqrt(math.sumprod(vector, vector))
    return [x / size for x in vector] if size and math.isfinite(size) else []


def fragment(text: str) -> str:
    """Одна строка без знаков разметки: чужой текст не изобразит заголовок или список."""
    flat = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    for mark in "`*#":
        flat = flat.replace(mark, "")
    return flat[:FRAGMENT_CHARS].rstrip() + ("…" if len(flat) > FRAGMENT_CHARS else "")


class SemanticSearch:
    """allowed() — включено ли право «Файлы»: без него файлы и не индексируются."""

    def __init__(self, folders: Folders, browser: FolderBrowser, files: FileTools, store: VectorStore,
                 embedder: OllamaEmbedder, allowed: Callable[[], bool]) -> None:
        self._folders = folders
        self._browser = browser
        self._files = files
        self._store = store
        self._embedder = embedder
        self._allowed = allowed
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------- фоновая индексация ----------

    def start(self) -> None:
        if not self._embedder.enabled:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="file-index", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None

    def _run(self) -> None:
        pause = FIRST_DELAY
        while not self._stop.wait(pause):
            try:
                pause = SCAN_SECONDS if self.refresh() else RETRY_SECONDS
            except Exception:
                log.exception("Сбой индексации файлов")
                pause = SCAN_SECONDS

    def refresh(self) -> bool:
        """Один обход: новое и изменившееся индексируется, пропавшее и закрытое забывается. False — Ollama спит."""
        if not self._allowed():
            return True
        if not self._embedder.ready():
            return False
        model = self._embedder.model
        self._store.forget_other_models(model)
        known, seen = self._store.known(model), set()
        for file, mtime in self._documents():
            if self._stop.is_set() or not self._allowed():
                return True
            path = str(file)
            seen.add(path)
            if known.get(path) == mtime:
                continue
            if path in known:  # прежние отрывки больше не про этот текст
                self._store.remove([path])
            if self._store.count() >= MAX_CHUNKS:
                continue
            try:
                self._index(file, mtime, model)
            except OllamaError as exc:
                log.info("Индексация остановлена: Ollama недоступна (%s)", exc)
                return False
        if not self._stop.is_set():
            self._store.remove([path for path in known if path not in seen])
        return True

    def _documents(self) -> Iterator[tuple[Path, float]]:
        for number, root in enumerate(self._folders.roots):
            for folder, dirs, names in os.walk(root):
                if self._stop.is_set():
                    return
                parts = list(Path(folder).relative_to(root).parts)
                dirs[:] = [d for d in dirs if self._open(number, [*parts, d])]
                for name in names:
                    if Path(name).suffix.lower() not in TEXT_TYPES:
                        continue
                    found = self._open(number, [*parts, name])
                    info = self._document(found) if found else None
                    if info:
                        yield found, info.st_mtime

    def _open(self, number: int, parts: list[str]) -> Path | None:
        """Те же проверки, что у проводника: Folders.locate, guard, скрытое и секретное в каждой части пути."""
        try:
            return self._browser.reachable(number, parts)
        except (ToolError, OSError, ValueError):
            return None

    def _document(self, file: Path) -> os.stat_result | None:
        try:
            info = self._files.safe_file(str(file), TEXT_TYPES).stat()
        except (ToolError, OSError):
            return None
        cloud = getattr(info, "st_file_attributes", 0) & IN_CLOUD
        return None if cloud or info.st_size > MAX_READ_BYTES else info

    def _index(self, file: Path, mtime: float, model: str) -> None:
        try:
            text = self._files.text(file)
        except ToolError as exc:
            log.debug("Не проиндексирован: %s", exc)
            text = ""
        parts = split_text(text)[:MAX_CHUNKS - self._store.count()]
        done: list[tuple[int, int, list[float]]] = []
        for at in range(0, len(parts), BATCH):
            if self._stop.is_set():
                return  # файл проиндексируется в следующий раз целиком
            group = parts[at:at + BATCH]
            vectors = self._embedder.embed([text[start:stop] for start, stop in group])
            for (start, stop), vector in zip(group, vectors):
                if unit := _unit(vector):
                    done.append((start, stop, unit))
        self._store.replace(str(file), mtime, model, done)

    # ---------- инструмент ----------

    def search_files_by_meaning(self, query: str) -> dict[str, Any]:
        """files — пути для модели; shown — отрывки, которые увидит только пользователь."""
        query = " ".join(str(query).split())[:MAX_QUERY_CHARS]
        if not query:
            raise ToolError("Не сказано, что искать.")
        try:
            wanted = _unit(self._embedder.embed([query], QUERY_TIMEOUT)[0])
        except OllamaError as exc:
            log.info("Поиск по смыслу недоступен: %s", exc)
            raise ToolError(ASLEEP) from exc
        if not self._store.count():
            raise ToolError("Индекс файлов ещё не построен. Подождите несколько минут и повторите.")
        best: dict[str, tuple[float, Chunk]] = {}
        for chunk in self._store.chunks(self._embedder.model):
            if len(chunk.vector) != len(wanted):
                continue
            likeness = math.sumprod(chunk.vector, wanted)
            if likeness >= MIN_LIKENESS and (chunk.path not in best or likeness > best[chunk.path][0]):
                best[chunk.path] = (likeness, chunk)
        found: list[str] = []
        lines: list[str] = []
        for path, (_, chunk) in sorted(best.items(), key=lambda item: -item[1][0]):
            if not self._still_open(path):
                continue
            found.append(path)
            lines.append(f"- **{fragment(Path(path).name)}** — {self._quote(chunk)}")
            if len(found) == MAX_FILES:
                break
        head = "Отрывки найденного. Видны только вам: в Gemini они не отправлялись."
        return {"files": found, "shown": "\n".join([head, *lines]) if lines else ""}

    def _still_open(self, path: str) -> bool:
        """Папки и сам файл могли измениться после индексации: путь проверяется заново с самого начала."""
        file = Path(path)
        for number, root in enumerate(self._folders.roots):
            if file.is_relative_to(root):
                found = self._open(number, list(file.relative_to(root).parts))
                return found is not None and str(found) == path and self._document(found) is not None
        return False

    def _quote(self, chunk: Chunk) -> str:
        try:
            file = Path(chunk.path)
            if file.stat().st_mtime != chunk.mtime:
                return "файл изменился, отрывок обновится позже."
            return fragment(self._files.text(file)[chunk.start:chunk.stop]) or "без текста."
        except (ToolError, OSError):
            return "отрывок прочитать не удалось."
