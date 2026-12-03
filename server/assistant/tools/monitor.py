"""Мониторинг без модели: сравнение страницы, числа на ней и списка публикаций с прошлой проверкой.

Получение данных — те же инструменты read_page и web_search через Agent.execute (права, защита от локальных адресов
и перенаправлений, предел размера, таймауты — их). Здесь только чистые функции: нормализация, отпечаток, значимость
изменения, извлечение числа. Неоднозначное число — отказ, а не догадка: выдуманное значение хуже пропущенного."""

import difflib
import hashlib
import re
from typing import Any

from assistant.errors import ToolError

SOURCES = {"page": "страница", "search": "новые публикации по запросу", "gmail": "новые письма Gmail",
           "github": "репозиторий GitHub", "drive": "файл Google Диска", "calendar": "события Google Календаря"}
WATCHES = {"commits": "новые коммиты", "issues": "новые и обновлённые issues", "pulls": "новые и обновлённые pull "
           "requests", "runs": "запуски CI"}
SPANS = {"today": "сегодня", "tomorrow": "завтра", "week": "ближайшая неделя"}
REPO = re.compile(r"^[A-Za-z0-9_.\-]{1,100}/[A-Za-z0-9_.\-]{1,100}$")
REF = re.compile(r"^[A-Za-z0-9_.\-/]{1,200}$")
DRIVE_ID = re.compile(r"^[A-Za-z0-9_\-]{5,200}$")
MODES = {"change": "любое заметное изменение", "below": "число стало ниже порога", "above": "число стало выше порога"}
KEEP_CHARS = 20_000      # сколько текста страницы хранится для сравнения
MIN_CHANGED = 40         # меньше изменённых знаков — незначительно (счётчики, время)
MIN_SHARE = 0.01         # ...или меньше 1 % текста
MAX_KNOWN = 200          # адресов публикаций в памяти
NEAR = 80                # число ищется не дальше стольких знаков после ориентира
HYSTERESIS = 0.01        # порог «вернулся» — с запасом 1 %, чтобы колебание у порога не дёргало уведомления
SNIPPET = 200

# Что меняется на любой странице само по себе: время, даты, «5 минут назад», счётчики просмотров.
VOLATILE = re.compile(
    r"\b\d{1,2}:\d{2}(?::\d{2})?\b|\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b|"
    r"\b\d+\s*(?:сек|мин|час|дн|нед|seconds?|minutes?|hours?|days?)\w*\s*(?:назад|ago)\b|"
    r"\b\d[\d\s]*\s*(?:просмотр|views?|комментар|comments?)\w*", re.IGNORECASE)
NUMBER = re.compile(r"(?<![\w.,])(\d{1,3}(?:[   ]\d{3})+|\d+)(?:[.,](\d{1,4}))?\s*"
                    r"(₽|руб\.?|р\.|\$|€|%|°|usd|eur|rub|сом|тенге|₸)?", re.IGNORECASE)
UNITS = {"руб": "₽", "руб.": "₽", "р.": "₽", "rub": "₽", "usd": "$", "eur": "€", "тенге": "₸"}


def clean(text: str, limit: int) -> str:
    """Одна строка без служебных знаков — для показа пользователю."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())[:limit]


def normalize(text: str) -> str:
    lines = (" ".join(VOLATILE.sub(" ", line).split()) for line in str(text or "").splitlines())
    return "\n".join(line for line in lines if line)[:KEEP_CHARS]


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def compare(old: str, new: str) -> tuple[bool, str]:
    """(значимо ли, что добавилось — коротко). Совпадение отпечатков проверяет вызывающий."""
    old_lines, new_lines = old.splitlines(), new.splitlines()
    added, changed = [], 0
    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        removed = "\n".join(old_lines[a1:a2])
        fresh = "\n".join(new_lines[b1:b2])
        same = sum(block.size for block in difflib.SequenceMatcher(None, removed, fresh, autojunk=False)
                   .get_matching_blocks()) if removed and fresh else 0
        changed += len(removed) + len(fresh) - 2 * same  # знаки, а не строки: правка в длинной строке мала
        added.extend(line for line in new_lines[b1:b2] if line.strip())
    significant = changed >= max(MIN_CHANGED, MIN_SHARE * max(len(old), len(new)))
    shown = "; ".join(clean(line, SNIPPET) for line in added[:3])
    return significant, shown


def number(text: str, anchor: str) -> tuple[float, str]:
    """Число сразу после ориентира (например «Цена»). Нет ориентира, нет числа или у разных упоминаний разные значения —
    отказ: тогда условие не оценивается."""
    anchor = " ".join(str(anchor or "").split())
    if not anchor:
        raise ToolError("Для числового условия нужен ориентир — слова рядом с числом на странице.")
    flat = " ".join(str(text or "").split())
    found: set[tuple[float, str]] = set()
    for place in re.finditer(re.escape(anchor), flat, re.IGNORECASE):
        match = NUMBER.search(flat, place.end(), place.end() + NEAR)
        if match:
            whole = re.sub(r"[   ]", "", match[1])
            value = float(f"{whole}.{match[2]}" if match[2] else whole)
            unit = (match[3] or "").lower()
            found.add((value, UNITS.get(unit, unit)))
    if not found:
        raise ToolError(f"На странице нет числа рядом с «{clean(anchor, 60)}».")
    if len({value for value, _ in found}) > 1:
        raise ToolError(f"Рядом с «{clean(anchor, 60)}» несколько разных чисел: какое из них нужно, неясно.")
    if len({unit for _, unit in found}) > 1:  # «100 $» и «100 сом» — не одно значение
        raise ToolError(f"Рядом с «{clean(anchor, 60)}» одно число с разными единицами: какое нужно, неясно.")
    return next(iter(found))


def unit_of(raw: Any) -> str:
    """Единица порога, как её распознаёт number(): «руб» и «₽» — одно, «$» и «usd» — одно. Пусто — без единицы."""
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    match = NUMBER.fullmatch("1 " + text)
    if not match or not match[3]:
        raise ToolError("Единица порога — ₽, $, €, %, °, сом или ₸.")
    return UNITS.get(match[3].lower(), match[3].lower())


def same_unit(expected: str, previous: str | None, unit: str) -> None:
    """Сравнивать можно только в одной единице: валюты и единицы не пересчитываются. Порог с единицей — только она;
    без неё — та, что была при прошлой проверке. Иначе условие не оценивается (отказ, а не догадка)."""
    if expected and unit != expected:
        raise ToolError(f"На странице значение в «{unit or 'без единицы'}», а порог задан в «{expected}»: "
                        "единицы не пересчитываются, условие не оценено.")
    if previous is not None and not expected and unit != previous:
        raise ToolError(f"Единица значения сменилась («{previous or 'без единицы'}» → «{unit or 'без единицы'}»): "
                        "сравнивать нельзя, условие не оценено. Измените автоматизацию, указав единицу порога.")


def crossed(mode: str, limit: float, value: float, met: bool) -> tuple[bool, bool]:
    """(выполнено ли условие сейчас, стоит ли уведомить). Уведомление — только при переходе в «выполнено»; обратно
    условие «сбрасывается» лишь с запасом HYSTERESIS."""
    margin = abs(limit) * HYSTERESIS
    if mode == "below":
        now_met = value < limit if not met else value < limit + margin
    else:
        now_met = value > limit if not met else value > limit - margin
    return now_met, now_met and not met


def publications(results: Any) -> list[dict[str, str]]:
    items = []
    for item in results if isinstance(results, list) else []:
        if isinstance(item, dict) and item.get("url"):
            items.append({"url": str(item["url"])[:500], "title": clean(item.get("title"), 150)})
    return items


def service_items(source: str, spec: dict[str, Any], found: Any) -> list[dict[str, str]]:
    """Ответ инструмента интеграции -> список {key, label}. Ключ меняется только при настоящем изменении объекта:
    письмо — id, коммит — sha, issue и pull request — номер и время обновления, запуск CI — id и состояние, файл Диска —
    время изменения и версия, событие — id, время и название. Подписи — чужой текст: только для уведомления."""
    found = found if isinstance(found, dict) else {}
    items: list[dict[str, str]] = []
    if source == "gmail":
        for item in found.get("messages", []) or []:
            items.append({"key": str(item.get("id", "")), "label": clean(f"{item.get('from', '')}: "
                                                                          f"{item.get('subject', '')}", 150)})
    elif source == "github":
        watch = spec["watch"]
        for item in found.get(watch, []) or []:
            if watch == "commits":
                key, label = item.get("sha", ""), f"{item.get('sha', '')[:7]} {item.get('message', '')}"
            elif watch == "runs":
                key = f"{item.get('id', '')}:{item.get('status', '')}:{item.get('result', '')}"
                label = f"{item.get('name', '')} ({item.get('branch', '')}): {item.get('result') or item.get('status')}"
            else:
                key, label = f"{item.get('number', '')}:{item.get('updated', '')}", \
                    f"#{item.get('number', '')} {item.get('title', '')}"
            items.append({"key": str(key), "label": clean(label, 150)})
    elif source == "drive":
        if found.get("id"):
            items.append({"key": f"{found.get('modified', '')}:{found.get('version', '')}",
                          "label": clean(found.get("name"), 150)})
    elif source == "calendar":
        for item in found.get("events", []) or []:
            items.append({"key": f"{item.get('id', '')}:{item.get('start', '')}:{item.get('end', '')}:"
                                 f"{item.get('title', '')}",
                          "label": clean(f"{item.get('start', '')} {item.get('title', '')}", 150)})
    return [item for item in items if item["key"].strip(":")]


def service_read(spec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Какой инструмент чтения и с какими аргументами проверяет источник интеграции."""
    source = spec["source"]
    if source == "gmail":
        return "gmail_search", {"query": spec["query"], "max_results": 10}
    if source == "drive":
        return "drive_get_metadata", {"file_id": spec["file"]}
    if source == "calendar":
        return "calendar_list_events", {"day": spec["span"], "max_results": 20}
    tool = {"commits": "github_list_commits", "issues": "github_list_issues", "pulls": "github_list_pull_requests",
            "runs": "github_get_workflow_runs"}[spec["watch"]]
    args: dict[str, Any] = {"repo": spec["repo"], "count": 10}
    if spec.get("ref"):
        args["branch" if spec["watch"] == "runs" else "ref"] = spec["ref"]
    if spec["watch"] in ("issues", "pulls"):
        args["state"] = "all"
    return tool, args


def _service_spec(source: str, raw: dict[str, Any]) -> dict[str, Any]:
    if source == "gmail":
        return {"source": "gmail", "query": clean(raw.get("query"), 200) or "in:inbox"}
    if source == "drive":
        file = str(raw.get("file") or "").strip()
        if match := re.search(r"/d/([A-Za-z0-9_\-]{5,200})", file):
            file = match.group(1)
        if not DRIVE_ID.match(file):
            raise ToolError("Для слежения за файлом Диска нужен его id или ссылка (file).")
        return {"source": "drive", "file": file}
    if source == "calendar":
        span = str(raw.get("span") or "week").strip()
        if span not in SPANS:
            raise ToolError("Период календаря (span) — today, tomorrow или week.")
        return {"source": "calendar", "span": span}
    repo = str(raw.get("repo") or "").strip().removeprefix("https://github.com/").strip("/").removesuffix(".git")
    if not REPO.match(repo) or ".." in repo:
        raise ToolError("Репозиторий (repo) — в виде владелец/имя.")
    watch = str(raw.get("watch") or "commits").strip()
    if watch not in WATCHES:
        raise ToolError("За чем следить в репозитории (watch) — commits, issues, pulls или runs.")
    ref = str(raw.get("ref") or "").strip()
    if ref and (not REF.match(ref) or ".." in ref):
        raise ToolError("Неверная ветка (ref).")
    return {"source": "github", "repo": repo, "watch": watch, **({"ref": ref} if ref else {})}


def check_spec(raw: dict[str, Any]) -> dict[str, Any]:
    """Проверенный источник мониторинга. Адрес — только http(s) с публичным именем (саму сеть проверяет read_page).
    Источники интеграций проверяются тем же инструментом чтения через Agent.execute: выключено право — проверка
    не выполнится (и источник будет «недоступен»), а не обойдёт его."""
    from assistant.tools.web import check_public_name  # без сети: только вид адреса

    source = str(raw.get("source") or "page").strip()
    if source not in SOURCES:
        raise ToolError("Источник мониторинга — " + ", ".join(SOURCES) + ".")
    if source in ("gmail", "github", "drive", "calendar"):
        return _service_spec(source, raw)
    if source == "search":
        query = clean(raw.get("query"), 200)
        if not query:
            raise ToolError("Для поиска публикаций нужен запрос (query).")
        return {"source": "search", "query": query, "news": raw.get("news") is not False}
    url = str(raw.get("url") or "").strip()
    if not re.match(r"^https?://", url, re.IGNORECASE) or len(url) > 500:
        raise ToolError("Нужен адрес страницы http или https.")
    check_public_name(url)
    mode = str(raw.get("mode") or "change").strip()
    if mode not in MODES:
        raise ToolError("Условие — change, below или above.")
    spec: dict[str, Any] = {"source": "page", "url": url, "mode": mode}
    if mode != "change":
        try:
            limit = float(raw.get("value"))  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ToolError("Для числового условия нужен порог (value).") from exc
        if limit != limit or abs(limit) > 1e12:
            raise ToolError("Неверный порог.")
        anchor = clean(raw.get("anchor"), 60)
        if not anchor:
            raise ToolError("Для числового условия нужен ориентир (anchor) — слова рядом с числом, например «Цена».")
        spec.update(value=limit, anchor=anchor, initial=raw.get("initial") is not False)
        if unit := unit_of(raw.get("unit")):
            spec["unit"] = unit
    return spec


def describe(spec: dict[str, Any]) -> str:
    if spec["source"] == "gmail":
        return f"новые письма Gmail по запросу «{spec['query']}»"
    if spec["source"] == "github":
        return f"{WATCHES[spec['watch']]} в {spec['repo']}" + (f" (ветка {spec['ref']})" if spec.get("ref") else "")
    if spec["source"] == "drive":
        return f"изменения файла Google Диска {spec['file']}"
    if spec["source"] == "calendar":
        return f"изменения в Google Календаре: {SPANS[spec['span']]}"
    if spec["source"] == "search":
        return f"новые публикации по запросу «{spec['query']}»" + (" (новости)" if spec.get("news") else "")
    if spec["mode"] == "change":
        return f"изменения страницы {spec['url']}"
    sign = "ниже" if spec["mode"] == "below" else "выше"
    unit = f" {spec['unit']}" if spec.get("unit") else ""
    return f"число после «{spec['anchor']}» на {spec['url']} станет {sign} {spec['value']:g}{unit}"
