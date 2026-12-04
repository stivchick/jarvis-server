"""Studio: создание, версии, экспорт, карточки и передача готовых материалов (server/STUDIO.md).

Файлы сохраняются в папке Studio (предпочтение studio_folder: папка из folders или рабочий стол), всегда под
свободным именем: существующее не затирается. Правка — новая версия рядом («Имя (v2).pptx»), оригинал цел.
Модели отдаются номер материала, название, формат, размер и итог проверки, но не путь на диске."""

import io
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from assistant.core.tool import current_chat
from assistant.errors import ToolError
from assistant.storage.studio import StudioStore
from assistant.studio import charts, check, documents, pdf, presentations, spreadsheets, text, themes
from assistant.studio.spec import KINDS, TEMPLATES, count_label, normalize
from assistant.tools import guard
from assistant.tools.files import Folders, size_text
from assistant.tools.hub import clean_name, free_name

log = logging.getLogger(__name__)

FOLDER_NAME = "Jarvis Studio"
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}
MAX_IMAGE_BYTES = 15 * 1024 * 1024
EXT = {"docx": ".docx", "pdf": ".pdf", "pptx": ".pptx", "xlsx": ".xlsx", "csv": ".csv", "txt": ".txt", "md": ".md",
       "png": ".png", "svg": ".svg"}
TYPE_TITLES = {"docx": "Документ Word", "pdf": "PDF", "pptx": "Презентация PowerPoint", "xlsx": "Таблица Excel",
               "csv": "Таблица CSV", "txt": "Текст", "md": "Markdown", "png": "Изображение PNG",
               "svg": "Изображение SVG"}


class Studio:
    def __init__(self, store: StudioStore, folders: Folders, link: Callable[[Path], dict[str, Any]],
                 pref: Callable[[str], str] = lambda key: "", opener: Callable[[str], Any] | None = None,
                 safe_image: Callable[[str], Path] | None = None, vision: Any = None,
                 remember: Callable[[Path], None] = lambda file: None) -> None:
        self.store = store
        self.folders = folders
        self._link = link
        self._pref = pref
        self._opener = opener
        self._safe_image = safe_image
        self.vision = vision
        self._remember = remember  # во вкладку «Файлы» (оттуда телефон скачивает)
        self._lock = threading.Lock()  # свободное имя и запись файла — без гонки двух созданий
        # Источники исследования для списка литературы (core/research.py): по id задачи.
        self.research_refs: Callable[[str], list[dict[str, Any]]] | None = None

    # ---------- папка ----------

    def folder(self) -> Path:
        """Куда сохранять: предпочтение studio_folder (desktop или путь разрешённой папки), иначе «Jarvis Studio» в
        первой папке пользователя, иначе прямо на рабочем столе."""
        wanted = (self._pref("studio_folder") or "").strip()
        desktop = self.folders.desktop
        if wanted.lower() in ("desktop", "рабочий стол") and desktop is not None:
            return desktop
        if wanted and wanted.lower() not in ("desktop", "default"):
            try:
                place, _ = self.folders.locate(self.folders.absolute(wanted))
                if place.is_dir():
                    return guard.check_change(place)
            except (ToolError, OSError):
                log.warning("Папка Studio из настроек недоступна, беру папку по умолчанию")
        if self.folders.roots:
            place = guard.check_change(self.folders.roots[0] / FOLDER_NAME)
            place.mkdir(exist_ok=True)
            return place
        if desktop is not None:
            return desktop
        raise ToolError("Некуда сохранить: в config.json нет папок, рабочий стол недоступен.")

    def _target(self, title: str, fmt: str, suffix: str = "") -> Path:
        name = clean_name((title or "Материал")[:80] + suffix + EXT[fmt])
        guard.check_name(name)
        return guard.check_change(free_name(self.folder(), name))

    # ---------- изображения ----------

    def image(self, block: dict[str, Any]) -> bytes | None:
        """Картинка для документа: файл пользователя (только из разрешённых папок) или изображение этого чата
        (JARVIS Vision, по номеру). Всегда переводится в PNG; метаданные не переносятся."""
        data = b""
        try:
            if block.get("image") and self.vision is not None:
                chat = current_chat.get()
                wanted = str(block["image"]).strip().lstrip("№#")
                for item in self.vision.for_chat(chat) if chat else []:
                    if str(item.get("number")) == wanted or item.get("id") == wanted:
                        data = self.vision.read(item["id"], chat)
                        break
            elif block.get("path") and self._safe_image is not None:
                file = self._safe_image(block["path"])
                if file.suffix.lower() not in IMAGE_TYPES or file.stat().st_size > MAX_IMAGE_BYTES:
                    return None
                data = file.read_bytes()
            if not data:
                return None
            from PIL import Image

            with Image.open(io.BytesIO(data)) as picture:
                picture.load()
                if max(picture.size) > 2400:
                    picture.thumbnail((2400, 2400))
                out = io.BytesIO()
                picture.convert("RGBA" if picture.mode in ("RGBA", "LA", "P") else "RGB").save(out, "PNG")
                return out.getvalue()
        except (ToolError, OSError, ValueError, KeyError):
            return None
        except Exception:
            log.exception("Изображение для документа не подготовлено")
            return None

    # ---------- сборка ----------

    def _render(self, spec: dict[str, Any], out: Path) -> dict[str, Any]:
        fmt, t = spec["format"], themes.theme(spec["style"])
        if fmt == "docx":
            return documents.build(spec, out, t, self.image)
        if fmt == "pptx":
            return presentations.build(spec, out, t, self.image)
        if fmt == "xlsx":
            return spreadsheets.build(spec, out, t)
        if fmt == "csv":
            return spreadsheets.build_csv(spec, out)
        if fmt == "pdf":
            return pdf.build(spec, out, t, self.image)
        return text.build(spec, out, markdown=fmt == "md")

    def _write(self, spec: dict[str, Any], out: Path) -> tuple[dict[str, Any], int]:
        """Сборка во временный файл рядом и переименование: полузаписанного файла под настоящим именем не бывает."""
        temp = out.with_name(f".jarvis-{out.stem[:40]}.part{out.suffix}")  # расширение нужно проверке (openpyxl)
        try:
            built = self._render(spec, temp)
            result = check.check(temp, spec["format"], spec, built)
            if not result["ok"]:
                raise ToolError("Файл собран с ошибкой: " + "; ".join(result["problems"][:3]))
            temp.replace(out)
        finally:
            temp.unlink(missing_ok=True)
        return result, out.stat().st_size

    def _spec(self, raw: dict[str, Any], research: str = "") -> dict[str, Any]:
        default = self._pref("presentation_style") if str(raw.get("format", "")).lower() == "pptx" else ""
        if not raw.get("language") and self._pref("document_language") in ("ru", "en"):
            raw = {**raw, "language": self._pref("document_language")}
        spec = normalize(raw, default if default in themes.THEMES else "")
        if research and self.research_refs is not None:
            refs = self.research_refs(research)
            if refs:  # список источников — из сохранённых исследованием, а не со слов модели
                spec["references"] = refs
        return spec

    def create(self, spec: dict[str, Any], research: str = "", send: bool = False, parent: int = 0,
               chat: str = "") -> dict[str, Any]:
        """spec — уже проверенная спецификация. Возвращает материал (запись) и при send — карточку «Скачать»."""
        with self._lock:
            out = self._target(spec["title"], spec["format"])
            checks, size = self._write(spec, out)
        item = self.store.add(spec["title"], spec["format"], KINDS[spec["format"]], chat or current_chat.get(),
                              research, str(out), size, checks["count"], checks, spec, parent)
        self._remember(out)
        return self.result(item, send)

    def create_tool(self, **args: Any) -> dict[str, Any]:
        """create_material. С material — правка этого материала новой версией (update_tool)."""
        material = args.pop("material", None)
        if material:
            args.pop("research", None)
            return self.update_tool(material, str(args.pop("note", "") or ""), **args)
        args.pop("note", None)
        research = str(args.pop("research", "") or "").strip()
        send = bool(args.pop("send", False))
        spec = self._spec(args, research)
        return self.create(spec, research, send)

    def update_tool(self, material: int, note: str = "", **args: Any) -> dict[str, Any]:
        """Новая версия материала по новой спецификации: прежний файл остаётся."""
        item = self._item(material)
        args.setdefault("format", item["format"])
        if str(args.get("format")).lower() != item["format"]:
            raise ToolError("Формат при правке не меняется: для другого формата — export_material.")
        spec = self._spec(args, item["research"])
        with self._lock:
            out = self._target(spec["title"], spec["format"], f" (v{item['version'] + 1})")
            checks, size = self._write(spec, out)
        updated = self.store.new_version(item["id"], str(out), size, checks["count"], checks, spec,
                                         note or "изменён", spec["title"])
        self._remember(out)
        return self.result(updated, bool(args.get("send")))

    def export(self, material: int, fmt: str, send: bool = False) -> dict[str, Any]:
        """Тот же материал в другом формате — локально, без модели (отчёт → Word, PDF, презентация)."""
        item = self._item(material)
        fmt = fmt.lower().lstrip(".")
        if fmt == item["format"]:
            raise ToolError("Материал уже в этом формате.")
        spec = dict(item["spec"])
        spec["format"] = fmt
        if fmt == "pptx":
            spec["slides"] = []
            spec["style"] = self._pref("presentation_style") if self._pref("presentation_style") in themes.THEMES \
                else ("light" if themes.theme(spec.get("style")).dark is False else spec.get("style", "light"))
        if fmt in ("xlsx", "csv") and not spec.get("sheets"):
            spec["sheets"] = []
        spec = normalize(spec, spec.get("style", ""))
        if item["research"] and self.research_refs is not None:
            spec["references"] = self.research_refs(item["research"]) or spec["references"]
        return self.create(spec, item["research"], send, parent=item["id"], chat=item["chat_id"])

    def chart_tool(self, chart: dict[str, Any], format: str = "png", title: str = "", style: str = "",
                   send: bool = False) -> dict[str, Any]:
        """Отдельная картинка графика или схемы (PNG/SVG)."""
        from assistant.studio.spec import chart as check_chart, diagram as check_diagram

        fmt = "svg" if format == "svg" else "png"
        t = themes.theme(style or "business")
        if chart.get("items") or chart.get("steps"):
            found = check_diagram(chart)
            if not found:
                raise ToolError("Схеме нужны items — шаги {title, text, date}.")
            data, label = charts.render_diagram(found, t, fmt), found.get("title")
            spec = {"format": fmt, "title": title or label or "Схема", "diagram": found, "style": t.name}
        else:
            found = check_chart(chart)
            data, label = charts.render_chart(found, t, fmt), found.get("title")
            spec = {"format": fmt, "title": title or label or "График", "chart": found, "style": t.name}
        with self._lock:
            out = self._target(spec["title"], fmt)
            out.write_bytes(data)
        item = self.store.add(spec["title"], fmt, "image", current_chat.get(), "", str(out), len(data), 1,
                              {"ok": True, "count": 1, "problems": []}, spec)
        self._remember(out)
        return self.result(item, send)

    # ---------- редактирование файлов пользователя ----------

    def edit_docx(self, path: str, replacements: list[dict[str, str]] | None = None,
                  append: list[dict[str, Any]] | None = None, style: str = "") -> dict[str, Any]:
        """Правка DOCX пользователя — в копии «Имя (изменено).docx» рядом с материалами Studio; оригинал не трогается."""
        from assistant.studio.spec import block

        if self._safe_image is None:
            raise ToolError("Файлы недоступны.")
        source = self._safe_image(path)
        if source.suffix.lower() != ".docx":
            raise ToolError("Править можно только .docx (старый .doc — нет).")
        pairs = [{"find": str(r.get("find", ""))[:500], "replace": str(r.get("replace", ""))[:2000]}
                 for r in (replacements or [])[:50] if isinstance(r, dict)]
        blocks = [b for b in (block(x) for x in (append or [])[:100]) if b]
        if not pairs and not blocks:
            raise ToolError("Нечего менять: нужны replacements {find, replace} или append — блоки.")
        with self._lock:
            out = self._target(source.stem, "docx", " (изменено)")
            done = documents.edit_copy(source, out, pairs, blocks, themes.theme(style or "business"), self.image)
        spec = {"format": "docx", "title": source.stem, "edited_from": source.name, "replacements": pairs}
        checks = check.check(out, "docx", {"title": source.stem, "blocks": []}, {})
        item = self.store.add(out.stem, "docx", "document", current_chat.get(), "", str(out), out.stat().st_size,
                              checks["count"], checks, spec)
        self._remember(out)
        result = self.result(item)
        result["replaced"] = done["replaced"]
        if pairs and not done["replaced"]:
            result["note"] = "Заменяемый текст не найден: изменено только добавление (если было)."
        return result

    def pdf_tool(self, action: str, paths: list[str], pages: str = "", every: int = 1,
                 material: int = 0) -> dict[str, Any]:
        """merge, extract, reorder, split, text, append (дописать в конец PDF материал Studio). Результат — новый
        файл; исходные PDF не меняются."""
        if self._safe_image is None:
            raise ToolError("Файлы недоступны.")
        sources = [self._safe_image(p) for p in (paths or [])[:30]]
        if not sources or any(s.suffix.lower() != ".pdf" for s in sources):
            raise ToolError("Нужны пути к PDF-файлам.")
        if action == "text":
            return pdf.text(sources[0], pages)
        first = sources[0].stem
        made: list[Path] = []
        with self._lock:
            if action == "merge":
                if len(sources) < 2:
                    raise ToolError("Для объединения нужно хотя бы два PDF.")
                out = self._target(f"{first} (объединено)", "pdf")
                pdf.merge(sources, out)
                made = [out]
            elif action in ("extract", "reorder"):
                out = self._target(f"{first} (стр. {pages})" if action == "extract" else f"{first} (новый порядок)",
                                   "pdf")
                pdf.select(sources[0], out, pages)
                made = [out]
            elif action == "split":
                made = pdf.split(sources[0], self.folder(), first, every,
                                 lambda folder, name: guard.check_change(free_name(folder, clean_name(name))))
            elif action == "append":
                extra = self._item(material)
                if extra["format"] != "pdf":
                    raise ToolError("Дописать можно только материал Studio в формате PDF (export_material в pdf).")
                out = self._target(f"{first} (дополнено)", "pdf")
                pdf.append(sources[0], Path(extra["path"]), out)
                made = [out]
            else:
                raise ToolError("action: merge, extract, reorder, split, text или append.")
        results = []
        for out in made[:50]:
            checks = check.check(out, "pdf", {"title": "", "language": "ru"}, {})
            item = self.store.add(out.stem, "pdf", "pdf", current_chat.get(), "", str(out), out.stat().st_size,
                                  checks["count"], checks, {"format": "pdf", "title": out.stem, "derived": action})
            self._remember(out)
            results.append(self.result(item))
        if len(results) == 1:
            return results[0]
        return {"materials": [r["material"] for r in results], "files": len(results),
                "_studio": [r["_studio"][0] for r in results]}

    # ---------- чтение ----------

    def _item(self, material: Any) -> dict[str, Any]:
        try:
            number = int(str(material).strip().lstrip("№#"))
        except ValueError as exc:
            raise ToolError("material — номер материала Studio.") from exc
        item = self.store.get(number)
        if item is None:
            raise ToolError(f"Материала №{number} нет. Список — list_materials.")
        return item

    def file(self, material: Any) -> Path:
        item = self._item(material)
        path = Path(item["path"])
        if not path.is_file():
            raise ToolError("Файл материала перемещён или удалён.")
        return path

    def card(self, item: dict[str, Any]) -> dict[str, Any]:
        """Карточка для клиента: без пути на диске."""
        path = Path(item["path"])
        exists = path.is_file()
        checks = item.get("checks") or {}
        return {"id": item["id"], "title": item["title"], "name": path.name, "format": item["format"],
                "kind": item["kind"], "type": TYPE_TITLES.get(item["format"], item["format"]), "size": item["size"],
                "size_text": size_text(item["size"]), "count": item["count"],
                "count_text": count_label(item["format"], item["count"]) if item["format"] in
                ("pptx", "pdf", "xlsx", "csv", "docx") else "", "version": item["version"],
                "created": item["created"], "updated": item["updated"], "exists": exists,
                "research": item.get("research", ""), "checked": bool(checks.get("ok")),
                "problems": checks.get("problems", [])[:5],
                "exports": [f for f in ("docx", "pdf", "pptx", "md") if f != item["format"]]
                if item["format"] in ("docx", "pdf", "md", "txt", "pptx") and item["spec"].get("blocks") is not None
                and not item["spec"].get("derived") and not item["spec"].get("edited_from") else []}

    def result(self, item: dict[str, Any], send: bool = False) -> dict[str, Any]:
        """Модели — номер, название, формат, размер, итог проверки; клиенту — карточка (_studio) и, по просьбе
        отправить, карточка «Скачать» (_file)."""
        card = self.card(item)
        out: dict[str, Any] = {
            "material": item["id"], "title": item["title"], "format": item["format"], "size": card["size_text"],
            "version": item["version"], **({"contents": card["count_text"]} if card["count_text"] else {}),
            "checked": "файл открывается, структура проверена" if card["checked"] else "проверка не пройдена",
            **({"notes": card["problems"]} if card["problems"] else {}),
            "_studio": [card]}
        if item["format"] == "xlsx":
            out["formulas"] = "формулы записаны; Excel пересчитает их при открытии (здесь значения не вычислялись)"
        if send:
            out["_file"] = self.link(item["id"])
        return out

    def link(self, material: Any) -> dict[str, Any]:
        return self._link(self.file(material))

    def send_tool(self, material: int) -> dict[str, Any]:
        return self.link(material)

    def open_tool(self, material: int) -> str:
        if self._opener is None:
            raise ToolError("Открытие файлов недоступно.")
        self._opener(str(self.file(material)))
        return f"Открыт материал №{material}"

    def get_tool(self, material: int, version: int = 0) -> dict[str, Any]:
        """Текущая спецификация материала (для правки): модель меняет нужное и присылает create_material с material."""
        item = self._item(material)
        spec = item["spec"]
        if version:
            found = self.store.version(item["id"], version)
            if not found:
                raise ToolError("Такой версии нет.")
            spec = found["spec"]
        return {"material": item["id"], "title": item["title"], "format": item["format"], "version": item["version"],
                "spec": spec, "versions": [{"version": v["version"], "note": v["note"]}
                                           for v in self.store.versions(item["id"])][:10]}

    def list_tool(self, kind: str = "", limit: int = 10) -> dict[str, Any]:
        items = self.store.recent(kind, max(1, min(30, limit)))
        return {"materials": [{"material": i["id"], "title": i["title"], "format": i["format"],
                               "version": i["version"], "size": size_text(i["size"]),
                               "created": time.strftime("%d.%m.%Y %H:%M", time.localtime(i["created"]))}
                              for i in items]}

    @staticmethod
    def templates() -> dict[str, Any]:
        return {"templates": [{"id": key, "title": value["title"], "format": value["format"],
                               "style": value["style"], "hint": value["hint"]} for key, value in TEMPLATES.items()],
                "styles": [{"id": t.name, "title": t.title, "dark": t.dark} for t in themes.THEMES.values()]}

    def view(self, material: Any) -> dict[str, Any]:
        item = self._item(material)
        card = self.card(item)
        card["versions"] = [{"version": v["version"], "note": v["note"], "size": v["size"], "created": v["created"],
                             "name": Path(v["path"]).name, "exists": Path(v["path"]).is_file()}
                            for v in self.store.versions(item["id"])]
        card["preview"] = item["format"] in ("png", "svg")
        return card
