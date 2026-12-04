"""Персональный профиль (server/INTELLIGENCE.md): то, что код применяет сам, без модели, — значения по умолчанию,
алиасы, проекты, быстрые действия и счётчики собственных поручений. Свободные сведения и указания остаются
в долговременной памяти (storage/memory.py): здесь их нет, одно и то же не хранится дважды.

Пишется только инструментами под Policy (слова пользователя или кнопка) и действиями во вкладке «Память».
Права, разрешённые папки и программы профиль не расширяет: он лишь выбирает среди уже разрешённого."""

import json
import re
import secrets
import time
from typing import Any

from assistant.errors import ToolError
from assistant.storage.db import Database

# Значения по умолчанию: ключ -> (подпись, допустимые значения или None — свободный текст).
PREFS: dict[str, tuple[str, tuple[str, ...] | None]] = {
    "browser": ("Браузер для Джарвиса", None),
    "search_language": ("Язык поиска", ("ru", "en", "any")),
    "youtube_language": ("Язык поиска YouTube", ("ru", "en", "any")),
    "music_service": ("Музыкальный сервис", None),
    "video_service": ("Видеосервис", None),
    "receive_folder": ("Куда сохранять файлы с телефона", None),
    "send_device": ("Куда отправлять файлы", ("phone",)),
    "document_format": ("Формат новых документов", ("txt", "md", "docx", "pdf", "csv", "xlsx", "pptx")),
    "answer_style": ("Стиль ответов", ("short", "normal", "detailed")),
    "voice_brevity": ("Голосовые ответы", ("short", "normal", "detailed")),
    "voice_mode": ("Голосовой режим", ("standard", "live")),
    "language": ("Язык общения", ("ru", "en")),
    # JARVIS Studio (server/STUDIO.md): куда сохранять материалы и как их оформлять по умолчанию.
    "studio_folder": ("Куда сохранять материалы Studio", None),
    "presentation_style": ("Стиль презентаций", ("light", "dark", "academic", "business", "tech", "jarvis")),
    "document_language": ("Язык документов", ("ru", "en")),
}
VALUE_TITLES = {"ru": "русский", "en": "английский", "any": "любой", "short": "коротко", "normal": "обычно",
                "detailed": "подробно", "standard": "обычный голос", "live": "Live", "phone": "телефон",
                "desktop": "рабочий стол",
                "light": "светлый", "dark": "тёмный", "academic": "академический", "business": "деловой",
                "tech": "технологичный", "jarvis": "JARVIS"}
ALIAS_KINDS = {"app": "программа", "folder": "папка", "file": "файл", "site": "сайт", "project": "проект",
               "scenario": "сценарий"}
QUICK_ACTIONS = {  # что делает быстрое действие; всё — существующими инструментами и экранами клиентов
    "app": "Открыть программу", "scenario": "Запустить сценарий", "say": "Сказать Джарвису",
    "send_to_pc": "Отправить файл на ПК", "desktop": "Рабочий стол", "recent": "Недавние файлы",
    "project": "Продолжить проект", "url": "Открыть сайт",
}
PROJECT_FIELDS = ("description", "goal", "stage", "next", "repo", "folders", "files", "notes")
MAX_TEXT = 300
MAX_PROJECT_TEXT = 600
MAX_ALIASES = 200
MAX_QUICK = 12
MAX_PROJECTS = 30
MAX_USAGE = 300
_NOT_WORD = re.compile(r"[\W_]+")


def norm(text: str) -> str:
    return " ".join(_NOT_WORD.sub(" ", str(text).casefold().replace("ё", "е")).split())


def _clean(text: Any, limit: int = MAX_TEXT, what: str = "Значение") -> str:
    flat = " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())
    if len(flat) > limit:
        raise ToolError(f"{what}: слишком длинно (до {limit} символов).")
    return flat


class ProfileStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    # ---------- общее ----------

    def _rows(self, kind: str) -> list[tuple[str, Any, int, float]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT key, value, position, updated FROM profile WHERE kind = ? "
                              "ORDER BY position, updated", (kind,)).fetchall()
        return [(row["key"], json.loads(row["value"]), row["position"], row["updated"]) for row in rows]

    def _put(self, kind: str, key: str, value: Any, limit: int, position: int | None = None) -> None:
        with self._db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            exists = db.execute("SELECT position FROM profile WHERE kind = ? AND key = ?", (kind, key)).fetchone()
            if exists is None:
                if db.execute("SELECT COUNT(*) FROM profile WHERE kind = ?", (kind,)).fetchone()[0] >= limit:
                    raise ToolError(f"Слишком много записей этого вида (до {limit}). Удалите ненужные.")
                if position is None:
                    position = db.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM profile WHERE kind = ?",
                                          (kind,)).fetchone()[0]
            elif position is None:
                position = exists["position"]
            db.execute("INSERT INTO profile (kind, key, value, position, updated) VALUES (?, ?, ?, ?, ?) "
                       "ON CONFLICT(kind, key) DO UPDATE SET value = excluded.value, position = excluded.position, "
                       "updated = excluded.updated", (kind, key, json.dumps(value, ensure_ascii=False), position,
                                                      time.time()))

    def _delete(self, kind: str, key: str) -> bool:
        with self._db.connect() as db:
            return db.execute("DELETE FROM profile WHERE kind = ? AND key = ?", (kind, key)).rowcount > 0

    # ---------- значения по умолчанию ----------

    def prefs(self) -> dict[str, str]:
        return {key: value for key, value, _, _ in self._rows("pref") if key in PREFS}

    def pref(self, key: str) -> str:
        return self.prefs().get(key, "")

    def set_pref(self, key: str, value: str) -> dict[str, Any]:
        """Пустое значение — снова как без настройки."""
        key = str(key or "").strip()
        if key not in PREFS:
            raise ToolError(f"Такого предпочтения нет. Есть: {', '.join(PREFS)}.")
        value = _clean(value, 200)
        allowed = PREFS[key][1]
        if value and allowed is not None:
            value = value.casefold()
            if value not in allowed:
                raise ToolError(f"Для «{PREFS[key][0]}» можно: {', '.join(allowed)}.")
        if not value:
            self._delete("pref", key)
        else:
            self._put("pref", key, value, len(PREFS))
        return {"key": key, "title": PREFS[key][0], "value": value}

    # ---------- алиасы ----------

    def aliases(self, kind: str = "") -> list[dict[str, Any]]:
        found = [{"key": key, **value} for key, value, _, _ in self._rows("alias")]
        return [a for a in found if not kind or a["kind"] == kind]

    def alias_target(self, name: str, kind: str) -> str:
        key = norm(name)
        return next((a["target"] for a in self.aliases(kind) if a["key"] == key), "")

    def set_alias(self, alias: str, kind: str, target: str) -> dict[str, Any]:
        alias, target = _clean(alias, 60, "Название"), _clean(target, MAX_TEXT, "Цель")
        key = norm(alias)
        if not key or not target:
            raise ToolError("Нужны и само слово, и то, что оно означает.")
        if kind not in ALIAS_KINDS:
            raise ToolError(f"Вид алиаса: {', '.join(ALIAS_KINDS)}.")
        if norm(target) == key:
            raise ToolError("Алиас совпадает с целью.")
        value = {"alias": alias, "kind": kind, "target": target}
        self._put("alias", key, value, MAX_ALIASES)
        return {"key": key, **value}

    def remove_alias(self, alias: str) -> bool:
        return self._delete("alias", norm(alias))

    # ---------- проекты ----------

    def projects(self) -> list[dict[str, Any]]:
        return [{"key": key, **value, "updated": int(updated)} for key, value, _, updated in self._rows("project")]

    def project(self, name: str) -> dict[str, Any] | None:
        key = norm(name)
        alias = self.alias_target(name, "project")
        wanted = {key, norm(alias)} - {""}
        return next((p for p in self.projects() if p["key"] in wanted), None)

    def save_project(self, name: str, **fields: Any) -> dict[str, Any]:
        """Новое или дополнение: переданные поля заменяют прежние, остальные остаются."""
        name = _clean(name, 80, "Название")
        key = norm(name)
        if not key:
            raise ToolError("Нужно название проекта.")
        old = self.project(name) or {}
        value = {"name": old.get("name", name), **{f: old[f] for f in PROJECT_FIELDS if f in old}}
        for field, raw in fields.items():
            if field not in PROJECT_FIELDS or raw is None:
                continue
            if field in ("folders", "files"):
                items = raw if isinstance(raw, list) else [raw]
                value[field] = [_clean(i, MAX_TEXT, "Путь") for i in items if str(i).strip()][:10]
            else:
                value[field] = _clean(raw, MAX_PROJECT_TEXT, "Описание")
        self._put("project", old.get("key", key), value, MAX_PROJECTS)
        return {"key": old.get("key", key), **value}

    def remove_project(self, name: str) -> bool:
        found = self.project(name)
        return self._delete("project", found["key"]) if found else False

    # ---------- быстрые действия ----------

    def quick(self) -> list[dict[str, Any]]:
        return [{"id": key, **value} for key, value, _, _ in self._rows("quick")]

    def add_quick(self, label: str, action: str, target: str = "") -> dict[str, Any]:
        label, target = _clean(label, 40, "Название"), _clean(target, MAX_TEXT, "Цель")
        if not label:
            raise ToolError("Нужно название кнопки.")
        if action not in QUICK_ACTIONS:
            raise ToolError(f"Действие: {', '.join(QUICK_ACTIONS)}.")
        if action in ("app", "scenario", "say", "project", "url") and not target:
            raise ToolError("Для этого действия нужна цель: программа, сценарий, фраза, проект или адрес.")
        if action == "url" and not target.startswith("https://"):
            raise ToolError("Сайт — адрес https://.")
        key = secrets.token_hex(4)
        self._put("quick", key, {"label": label, "action": action, "target": target}, MAX_QUICK)
        return {"id": key, "label": label, "action": action, "target": target}

    def update_quick(self, key: str, label: str | None = None, target: str | None = None) -> dict[str, Any]:
        found = next((q for q in self.quick() if q["id"] == key), None)
        if found is None:
            raise ToolError("Такой кнопки нет.")
        value = {"label": _clean(label, 40, "Название") or found["label"] if label is not None else found["label"],
                 "action": found["action"],
                 "target": _clean(target, MAX_TEXT, "Цель") if target is not None else found["target"]}
        self._put("quick", key, value, MAX_QUICK)
        return {"id": key, **value}

    def order_quick(self, keys: list[str]) -> None:
        known = {q["id"]: q for q in self.quick()}
        ordered = [k for k in dict.fromkeys(keys) if k in known] + [k for k in known if k not in keys]
        for position, key in enumerate(ordered, 1):
            value = {f: known[key][f] for f in ("label", "action", "target")}
            self._put("quick", key, value, MAX_QUICK, position)

    def remove_quick(self, key: str) -> bool:
        return self._delete("quick", key)

    # ---------- привычки: только поручения самому Джарвису ----------

    def count(self, tool: str, target: str) -> None:
        target = _clean(target, 120)
        if not target:
            return
        with self._db.connect() as db:
            db.execute("INSERT INTO usage (tool, target, count, last) VALUES (?, ?, 1, ?) ON CONFLICT(tool, target) "
                       "DO UPDATE SET count = count + 1, last = excluded.last", (tool, norm(target), time.time()))
            db.execute("DELETE FROM usage WHERE rowid NOT IN (SELECT rowid FROM usage ORDER BY last DESC LIMIT ?)",
                       (MAX_USAGE,))

    def usage(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._db.connect() as db:
            rows = db.execute("SELECT tool, target, count, last FROM usage ORDER BY count DESC, last DESC LIMIT ?",
                              (limit,)).fetchall()
        return [{"tool": r["tool"], "target": r["target"], "count": r["count"], "last": int(r["last"])} for r in rows]

    def forget_usage(self) -> None:
        with self._db.connect() as db:
            db.execute("DELETE FROM usage")
