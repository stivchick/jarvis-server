"""File Hub (server/FILES.md): файлы с телефона на ПК и история передач. Без Gemini и без модели: сюда ведут только
кнопки пользователя (api/hub.py), а модели достаются лишь метаданные полученного (received_files).

Загрузка частями: start -> put(offset, байты)... -> finish. До finish файл лежит в папке назначения под скрытым
временным именем `.jarvis-<номер>.part` (скрытое ассистент не показывает и не трогает); после проверки размера
и, если прислан, SHA-256 — переименование без замены: «Имя.pdf», «Имя (1).pdf»... Отмена, ошибка и брошенная
загрузка удаляют временный файл. Полученное не открывается и не запускается само."""

import hashlib
import logging
import os
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from assistant.errors import ToolError
from assistant.storage.transfers import TO_PC, TransferStore
from assistant.tools import guard
from assistant.tools.files import Folders, FileTools, kind_of, size_text

log = logging.getLogger(__name__)

CHUNK_BYTES = 8 * 1024 * 1024        # часть, которую советуем клиенту: туннель Cloudflare пропускает до 100 МБ
MAX_CHUNK_BYTES = 16 * 1024 * 1024   # больше одной частью не принимается
STALE_SECONDS = 6 * 3600             # брошенную загрузку можно продолжить столько времени
MAX_ACTIVE = 8
FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_NORMAL = 0x2, 0x80
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def clean_name(raw: str) -> str:
    """Имя от телефона: без папок (ни «..», ни «C:\\»), без запрещённых Windows знаков, не длиннее предела."""
    name = str(raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = _BAD.sub("_", name).strip(". ")
    if not name:
        name = "file"
    stem, suffix = os.path.splitext(name)
    if len(suffix) > 20:
        stem, suffix = name, ""
    stem = stem[:guard.MAX_NAME - len(suffix) - 6].rstrip(". ") or "file"
    name = stem + suffix
    if guard.RESERVED_NAMES.fullmatch(name) or guard.SHELL_FOLDER.search(name):
        name = "_" + name
    guard.check_name(name)
    if suffix.lower() in guard.SCRIPT_TYPES:
        raise ToolError(f"Файлы {suffix} (команды и сценарии) на компьютер не принимаются.")
    return name


def free_name(folder: Path, name: str) -> Path:
    """Первое свободное имя: «Документ.pdf», «Документ (1).pdf»..."""
    stem, suffix = os.path.splitext(name)
    for number in range(0, 1000):
        place = folder / (name if number == 0 else f"{stem} ({number}){suffix}")
        if not os.path.lexists(place):
            return place
    raise ToolError("Слишком много файлов с таким именем.")


def _set_hidden(path: Path, hidden: bool) -> None:
    if os.name != "nt":
        return
    import ctypes

    ctypes.windll.kernel32.SetFileAttributesW(str(path), FILE_ATTRIBUTE_HIDDEN if hidden else FILE_ATTRIBUTE_NORMAL)


class FileHub:
    """folder(root, path) — папка назначения по выбору клиента; preferred() — сохранённое предпочтение
    receive_folder; on_received(файл) — во вкладку «Файлы»; short(путь) — как показать путь без имени пользователя."""

    def __init__(self, store: TransferStore, folders: Folders, files: FileTools,
                 browse: Callable[[int, list[str]], Path], preferred: Callable[[], str],
                 on_received: Callable[[Path], None], short: Callable[[Path], str]) -> None:
        self.store = store
        self._folders = folders
        self._files = files
        self._browse = browse
        self._preferred = preferred
        self._on_received = on_received
        self._short = short
        self._lock = threading.Lock()
        self.sweep()

    # ---------- куда ----------

    def destination(self, root: int | None = None, path: str = "") -> Path:
        """Явный выбор клиента, иначе предпочтение пользователя, иначе рабочий стол (или первая папка)."""
        if root is not None:
            parts = [p for p in path.replace("\\", "/").split("/") if p]
            if root == -1 and not parts:
                folder = self._desktop()
            else:
                folder = self._browse(root, parts)
        else:
            folder = self._from_preference(self._preferred())
        if not folder.is_dir():
            raise ToolError("Папка назначения не найдена.")
        return guard.check_change(folder)

    def _desktop(self) -> Path:
        if self._folders.desktop is not None:
            return self._folders.desktop
        if self._folders.roots:
            return self._folders.roots[0]
        raise ToolError("Некуда сохранить: рабочий стол не найден, а папки в config.json не указаны.")

    def _from_preference(self, wanted: str) -> Path:
        if not wanted or wanted.casefold() in ("desktop", "рабочий стол"):
            return self._desktop()
        try:
            folder, _ = self._folders.locate(self._folders.absolute(wanted))
            if folder.is_dir():
                return folder
        except (ToolError, OSError, ValueError):
            pass
        log.info("Папка из предпочтения недоступна: сохраняю на рабочий стол")
        return self._desktop()

    def folder_title(self, folder: Path) -> str:
        if self._folders.desktop is not None and folder == self._folders.desktop:
            return "рабочий стол"
        return self._short(folder)

    # ---------- загрузка с телефона ----------

    def start(self, name: str, size: int, root: int | None = None, path: str = "") -> dict[str, Any]:
        name = clean_name(name)
        if size < 0:
            raise ToolError("Неверный размер файла.")
        if size > self._files.max_send:
            raise ToolError(f"Файл больше предела передачи ({size_text(self._files.max_send)}).")
        folder = self.destination(root, path)
        self.sweep()
        if sum(1 for t in self.store.all(TO_PC, 200) if t["status"] == "sending") >= MAX_ACTIVE:
            raise ToolError("Уже идёт слишком много передач. Дождитесь их или отмените.")
        with self._lock:
            temp = folder / f".jarvis-{os.urandom(6).hex()}.part"
            with open(temp, "xb"):
                pass
            _set_hidden(temp, True)
            transfer, upload = self.store.incoming(name, size, str(folder), str(temp))
        log.info("Приём файла начат: %s байт", size)
        return {"upload": upload, "transfer": transfer, "name": name, "size": size, "received": 0,
                "chunk": CHUNK_BYTES, "folder": self.folder_title(folder)}

    def _active(self, upload: str) -> dict[str, Any]:
        found = self.store.by_upload(upload)
        if found is None or found["status"] != "sending" or not found["temp"]:
            raise ToolError("Передача не найдена: она завершена, отменена или устарела.")
        return found

    def status(self, upload: str) -> dict[str, Any]:
        found = self._active(upload)
        received = os.path.getsize(found["temp"]) if os.path.exists(found["temp"]) else 0
        return {"transfer": found["id"], "name": found["name"], "size": found["size"], "received": received,
                "status": found["status"], "chunk": CHUNK_BYTES}

    def write(self, upload: str, offset: int, chunks: Any) -> int:
        """Часть с места offset (после обрыва клиент спрашивает status и продолжает). chunks — итератор байтов."""
        found = self._active(upload)
        temp = Path(found["temp"])
        with self._lock:
            current = temp.stat().st_size if temp.exists() else -1
        if current < 0:
            self._fail(found, "временный файл пропал")
            raise ToolError("Передача прервана: временный файл пропал. Начните заново.")
        if offset != current:
            raise ToolError(f"Неверное место продолжения: на ПК уже {current} байт.")
        written = 0
        with open(temp, "r+b") as out:
            out.seek(offset)
            for chunk in chunks:
                written += len(chunk)
                if written > MAX_CHUNK_BYTES or offset + written > found["size"]:
                    out.truncate(offset)
                    raise ToolError("Часть больше допустимого или файл длиннее заявленного.")
                out.write(chunk)
        received = offset + written
        self.store.progress(found["id"], received)
        return received

    def finish(self, upload: str, sha256: str = "") -> dict[str, Any]:
        found = self._active(upload)
        temp = Path(found["temp"])
        size = temp.stat().st_size
        if size != found["size"]:
            raise ToolError(f"Получено {size} байт из {found['size']}: продолжите передачу.")
        if sha256:
            digest = hashlib.sha256()
            with open(temp, "rb") as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest().casefold() != sha256.strip().casefold():
                self._fail(found, "контрольная сумма не совпала")
                raise ToolError("Файл повреждён при передаче (контрольная сумма не совпала). Отправьте ещё раз.")
        folder = Path(found["path"])
        with self._lock:
            for _ in range(5):
                final = free_name(folder, found["name"])
                try:
                    os.rename(temp, final)  # в Windows не заменяет существующий: занятое имя — следующая попытка
                    break
                except FileExistsError:
                    continue
            else:
                raise ToolError("Не удалось подобрать свободное имя.")
        _set_hidden(final, False)
        self.store.finish(found["id"], "done", str(final))
        try:
            self._on_received(final)
        except Exception:
            log.exception("Полученный файл не добавлен в список")
        log.info("Файл с телефона сохранён (%s байт)", size)
        return self.view(self.store.get(found["id"]) or {}) | {"message": self.message(final, size)}

    def message(self, final: Path, size: int) -> str:
        where = self.folder_title(final.parent)
        place = "на рабочем столе компьютера" if where == "рабочий стол" else f"в папке {where}"
        return f"Файл сохранён {place}: {final.name} — {size_text(size)}"

    def cancel(self, upload: str) -> None:
        found = self.store.by_upload(upload)
        if found is None or found["status"] != "sending":
            return
        self._remove(found["temp"])
        self.store.finish(found["id"], "cancelled")

    def _fail(self, found: dict[str, Any], why: str) -> None:
        self._remove(found["temp"])
        self.store.finish(found["id"], "error", error=why)

    @staticmethod
    def _remove(temp: str) -> None:
        name = os.path.basename(temp)
        if temp and name.startswith(".jarvis-") and name.endswith(".part"):
            try:
                os.remove(temp)
            except FileNotFoundError:
                pass
            except OSError as exc:
                log.warning("Временный файл не удалён: %s", exc)

    def sweep(self) -> None:
        """Брошенные загрузки: временный файл удаляется, запись — «ошибка»."""
        try:
            for found in self.store.stale(STALE_SECONDS):
                self._fail(found, "передача не завершилась")
        except Exception:
            log.exception("Очистка незавершённых передач не удалась")

    # ---------- история ----------

    def view(self, item: dict[str, Any]) -> dict[str, Any]:
        """Для клиентов: без полного пути (папка — коротко), есть ли файл сейчас."""
        if not item:
            return {}
        path = Path(item["path"]) if item["path"] else None
        shown = {k: item[k] for k in ("id", "direction", "name", "size", "received", "status", "created", "updated")}
        shown["kind"] = kind_of(item["name"])
        if item["direction"] == TO_PC and path is not None:
            folder = path.parent if item["status"] == "done" else path
            shown["folder"] = self.folder_title(folder)
            shown["saved_name"] = path.name if item["status"] == "done" else ""
            shown["exists"] = item["status"] == "done" and path.is_file()
        if item["error"]:
            shown["error"] = item["error"]
        return shown

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        return [self.view(item) for item in self.store.all(limit=limit)]

    def received_file(self, transfer: int) -> Path:
        """Настоящий путь полученного файла, если он на месте и всё ещё в разрешённом месте."""
        item = self.store.get(transfer)
        if not item or item["direction"] != TO_PC or item["status"] != "done":
            raise ToolError("Такого полученного файла нет.")
        try:
            return self._files.safe_file(item["path"], None)
        except ToolError as exc:
            raise ToolError("Файл перемещён или удалён: открыть его по прежнему пути нельзя.") from exc

    def received_files(self, limit: int = 5) -> dict[str, Any]:
        """Инструмент модели: последние файлы с телефона — имя, размер, когда, путь и на месте ли он."""
        found = []
        for item in self.store.all(TO_PC, max(1, min(int(limit or 5), 20)) * 3):
            if item["status"] != "done":
                continue
            entry = {"transfer": item["id"], "name": Path(item["path"]).name, "size": size_text(item["size"]),
                     "folder": self.folder_title(Path(item["path"]).parent)}
            try:
                entry["path"] = str(self.received_file(item["id"]))
            except ToolError as exc:
                entry["missing"] = str(exc)
            found.append(entry)
            if len(found) >= max(1, min(int(limit or 5), 20)):
                break
        if not found:
            return {"files": [], "note": "С телефона пока ничего не получено."}
        return {"files": found, "note": "Первый — последний полученный."}
