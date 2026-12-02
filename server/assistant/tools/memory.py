"""Долговременная память: запомнить, найти, забыть. Один слой для инструментов модели, вкладки «Память» и
подбора записей в контекст.

Кто вправе писать, решают Policy и Command (слова пользователя в последнем сообщении или кнопка), а не этот модуль:
здесь только запись с отметкой источника. Векторы — от той же локальной Ollama, что и поиск по файлам; без неё
работает поиск по словам."""

import logging
import math
import threading
import time
from collections.abc import Iterable
from typing import Any

from assistant.core.tool import by_button, current_chat
from assistant.errors import ToolError
from assistant.services.ollama import QUERY_TIMEOUT, OllamaEmbedder, OllamaError
from assistant.storage.context import ContextStore
from assistant.storage.memory import CATEGORIES, OUTDATED, MemoryStore, check_category, normalize

log = logging.getLogger(__name__)

# Записи этих категорий — как держаться в разговоре; остальные — сведения о человеке (личные данные).
STYLE = ("instructions", "preferences")
MAX_FOUND = 10
MAX_LISTED = 30
MAX_QUERY_CHARS = 500
SIMILAR_LIKENESS = 0.85   # почти то же самое другими словами — возможно, новое заменяет старое
SIMILAR_WORDS = 0.6
FIND_LIKENESS = 0.45      # по просьбе пользователя
CONTEXT_LIKENESS = 0.55   # сами, без просьбы: строже, чтобы не тащить в разговор лишнее
FIND_WORDS = 0.34
CONTEXT_WORDS = 0.5
BACKFILL = 32             # сколько недостающих векторов досчитать за раз
SLEEP_SECONDS = 300       # после сбоя Ollama не дёргаем её на каждом сообщении

ENDINGS = "аеиоуыэюяьй"
STOP_WORDS = {
    "что", "как", "мой", "моя", "мое", "мои", "моего", "моей", "моих", "мне", "меня", "мной", "это", "этот", "эта",
    "эти", "про", "для", "все", "всё", "его", "она", "они", "оно", "так", "там", "тут", "был", "была", "было", "были",
    "есть", "ещё", "еще", "уже", "или", "если", "чтобы", "когда", "где", "кто", "чем", "тебе", "тебя", "твой", "ты",
    "помнишь", "помню", "знаешь", "запомни", "запомнил", "забудь", "вспомни", "скажи", "расскажи", "напомни", "ли",
    "какой", "какая", "какое", "какие", "каком", "какую", "the", "and", "what", "about", "you", "remember",
}


def _stems(text: str) -> set[str]:
    stems = set()
    for word in normalize(text).split():
        if len(word) < 3 or word in STOP_WORDS:
            continue
        stem = word
        while len(stem) > max(3, len(word) - 2) and stem[-1] in ENDINGS:
            stem = stem[:-1]
        stems.add(stem[:6])  # «проект», «проекта», «проектом» — одна основа
    return stems


def _word_likeness(query: set[str], text: str) -> float:
    if not query:
        return 0.0
    words = _stems(text)
    return len(query & words) / len(query)


def _unit(vector: Iterable[float]) -> list[float]:
    vector = list(vector)
    size = math.sqrt(math.sumprod(vector, vector)) if vector else 0
    return [x / size for x in vector] if size and math.isfinite(size) else []


class Memory:
    def __init__(self, store: MemoryStore, embedder: OllamaEmbedder) -> None:
        self.store = store
        self._embedder = embedder
        self._asleep_until = 0.0
        self._lock = threading.Lock()

    # ---------- векторы ----------

    def _awake(self) -> bool:
        return self._embedder.enabled and time.monotonic() >= self._asleep_until

    def _embed(self, texts: list[str]) -> list[list[float]] | None:
        """None — Ollama недоступна: тогда поиск по словам."""
        if not texts or not self._awake():
            return None
        try:
            return [_unit(v) for v in self._embedder.embed(texts, QUERY_TIMEOUT)]
        except OllamaError as exc:
            log.info("Векторы памяти недоступны: %s", exc)
            self._asleep_until = time.monotonic() + SLEEP_SECONDS
            return None

    def _backfill(self) -> None:
        """Векторы записей, сохранённых, пока Ollama спала, или после смены модели."""
        if not self._awake() or not self._lock.acquire(blocking=False):
            return
        try:
            model = self._embedder.model
            self.store.forget_other_models(model)
            missing = self.store.missing_vectors(model, BACKFILL)
            vectors = self._embed([text for _, text in missing]) or []
            for (number, text), vector in zip(missing, vectors):
                if vector:
                    self.store.set_vector(number, text, model, vector)
        except Exception:
            log.exception("Векторы памяти не досчитаны")  # поиск по словам всё равно работает
        finally:
            self._lock.release()

    # ---------- поиск ----------

    def search(self, query: str, category: str = "", limit: int = MAX_FOUND, strict: bool = False,
               skip: Iterable[int] = ()) -> list[dict[str, Any]]:
        """Подходящие по смыслу, лучшие первыми; how — «по смыслу» или «по словам»."""
        query = " ".join(str(query).split())[:MAX_QUERY_CHARS]
        if not query or not self.store.count():
            return []
        skipped = set(skip)
        scores: dict[int, tuple[float, str, dict[str, Any]]] = {}
        self._backfill()
        wanted = self._embed([query])
        if wanted and wanted[0]:
            least = CONTEXT_LIKENESS if strict else FIND_LIKENESS
            for entry, vector in self.store.vectors(self._embedder.model):
                if len(vector) == len(wanted[0]):
                    likeness = math.sumprod(vector, wanted[0])
                    if likeness >= least:
                        scores[entry["id"]] = (likeness, "по смыслу", entry)
        words, least = _stems(query), (CONTEXT_WORDS if strict else FIND_WORDS)
        for entry in self.store.all():
            likeness = _word_likeness(words, entry["text"])
            if likeness >= least and likeness > scores.get(entry["id"], (0,))[0]:
                scores[entry["id"]] = (likeness, "по словам", entry)
        found = []
        for likeness, how, entry in sorted(scores.values(), key=lambda s: (-s[0], -s[2]["updated"])):
            if entry["id"] in skipped or (category and entry["category"] != category):
                continue
            found.append({**entry, "score": round(likeness, 2), "how": how})
            if len(found) == limit:
                break
        return found

    def relevant(self, text: str, limit: int = 5, budget: int = 2000) -> list[dict[str, Any]]:
        """Записи для контекста: свежие постоянные указания и предпочтения плюс подходящие к просьбе. Пусто, если
        память пуста: тогда к Ollama не обращаемся вовсе."""
        if not self.store.count():
            return []
        chosen = [entry for entry in self.store.all() if entry["category"] in STYLE and entry["status"] != OUTDATED]
        chosen = chosen[:limit]
        chosen += self.search(text, limit=limit, strict=True, skip=[entry["id"] for entry in chosen])
        kept, size = [], 0
        for entry in chosen:
            size += len(entry["text"]) + 60
            if size > budget:
                break
            kept.append(entry)
        return kept

    # ---------- запись ----------

    def remember(self, text: str, category: str = "other", source: str = "chat", chat: str = "",
                 confidence: str = "") -> dict[str, Any]:
        """Без молчаливой перезаписи: похожие прежние записи остаются и помечаются как, возможно, устаревшие."""
        entry, created = self.store.add(text, category, source, chat, confidence)
        if not created:
            return {"saved": False, "id": entry["id"], "message": f"Это уже есть в памяти: №{entry['id']}."}
        vector = self._embed([entry["text"]])
        similar = self._similar(entry, vector[0] if vector else [])
        if vector and vector[0]:
            try:
                self.store.set_vector(entry["id"], entry["text"], self._embedder.model, vector[0])
            except Exception:  # запись важнее вектора: досчитается при поиске
                log.exception("Вектор записи памяти не сохранён")
        result: dict[str, Any] = {"saved": True, "id": entry["id"], "category": entry["category"],
                                  "message": f"Запомнил: №{entry['id']}."}
        if similar:
            self.store.mark_outdated([s["id"] for s in similar], entry["id"])
            result["similar"] = [{"id": s["id"], "text": s["text"]} for s in similar]
            result["message"] += (" Похожие прежние записи не удалены, а помечены как, возможно, устаревшие: "
                                  f"{', '.join('№' + str(s['id']) for s in similar)}. Спроси пользователя, "
                                  "забыть ли их.")
        return result

    def _similar(self, entry: dict[str, Any], vector: list[float]) -> list[dict[str, Any]]:
        """Та же категория и почти тот же смысл. Ищется до сохранения вектора новой записи."""
        others = [o for o in self.store.all(entry["category"]) if o["id"] != entry["id"]]
        if not others:
            return []
        words = _stems(entry["text"])
        found = {o["id"]: o for o in others
                 if words and len(words & _stems(o["text"])) / len(words | _stems(o["text"])) >= SIMILAR_WORDS}
        if vector:
            for other, other_vector in self.store.vectors(self._embedder.model):
                if (other["category"] == entry["category"] and other["id"] != entry["id"]
                        and len(other_vector) == len(vector)
                        and math.sumprod(other_vector, vector) >= SIMILAR_LIKENESS):
                    found[other["id"]] = other
        return list(found.values())[:5]

    # ---------- инструменты модели ----------

    def remember_tool(self, text: str, category: str = "other") -> dict[str, Any]:
        source = "button" if by_button.get() else "chat"
        return self.remember(text, category, source, current_chat.get(), source)

    def recall_tool(self, query: str = "", category: str = "") -> dict[str, Any]:
        category = check_category(category) if category else ""
        if str(query).strip():
            found = self.search(query, category)
        else:
            found = [{**entry, "how": "список"} for entry in self.store.all(category)[:MAX_LISTED]]
        if not found:
            return {"found": [], "message": "В памяти об этом ничего нет."}
        return {"found": [{"id": e["id"], "text": e["text"], "category": e["category"], "source": e["source"],
                           "saved": time.strftime("%Y-%m-%d", time.localtime(e["created"])), "how": e["how"],
                           **({"outdated": True} if e["outdated"] else {})} for e in found],
                "note": "Это записи со слов пользователя; «я» в них — пользователь. Других сведений в памяти нет."}

    def forget_tool(self, memory_ids: list[int] | None = None, category: str = "", everything: bool = False) -> str:
        ids = self.chosen({"memory_ids": memory_ids or [], "category": category, "everything": everything})
        count = self.store.delete(ids)
        return f"Забыто записей: {count}."

    # ---------- для Policy и кнопки ----------

    def chosen(self, args: dict[str, Any]) -> list[int]:
        """Номера записей, которые затронет forget. Отказ, если затрагивать нечего."""
        if args.get("everything"):
            ids = self.store.ids_in()
        elif args.get("category"):
            ids = self.store.ids_in(check_category(args["category"]))
        else:
            try:
                wanted = [int(i) for i in args.get("memory_ids") or []]
            except (TypeError, ValueError) as exc:
                raise ToolError("Номера записей — целые числа.") from exc
            ids = [entry["id"] for entry in self.store.many(wanted)]
            if len(ids) != len(set(wanted)):
                raise ToolError("Таких записей в памяти нет. Сначала найди их через recall.")
        if not ids:
            raise ToolError("Забывать нечего: таких записей в памяти нет.")
        return ids

    def is_bulk(self, args: dict[str, Any]) -> bool:
        return bool(args.get("everything") or args.get("category") or len(set(args.get("memory_ids") or [])) > 1)

    def freeze(self, args: dict[str, Any]) -> dict[str, Any]:
        """На кнопке — ровно те записи, что будут удалены: добавленные после показа не затронутся."""
        return {"memory_ids": self.chosen(args)}

    def texts(self, args: dict[str, Any]) -> list[str]:
        """Что должно прозвучать в команде после чужого текста, чтобы забыть одну запись без кнопки."""
        if self.is_bulk(args):
            return []
        found = self.store.many(args.get("memory_ids") or [])
        return [found[0]["text"]] if found else []

    def describe_forget(self, args: dict[str, Any]) -> str:
        try:
            found = self.store.many(self.chosen(args))
        except ToolError as exc:
            return f"Забыть из памяти: {exc}"
        lines = [f"- №{e['id']} ({CATEGORIES.get(e['category'], e['category'])}): {e['text']}" for e in found[:20]]
        more = [f"…и ещё {len(found) - 20}"] if len(found) > 20 else []
        return "\n".join([f"Забыть из памяти записей: {len(found)}", *lines, *more])


class SavedResults:
    """Полный сохранённый результат инструмента — только из того же чата, с прежней отметкой о чужом тексте."""

    def __init__(self, store: ContextStore) -> None:
        self._store = store

    def get_saved_result(self, result_id: int) -> dict[str, Any]:
        chat = current_chat.get()
        found = self._store.result(chat, result_id) if chat else None
        if found is None:
            raise ToolError("В этом чате нет сохранённого результата с таким номером.")
        return {"id": found.id, "tool": found.tool, "args": found.about, "content": found.content,
                "cut": found.cut, "untrusted": found.untrusted}
