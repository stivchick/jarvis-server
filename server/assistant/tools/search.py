"""Поиск видео YouTube и выбор результата (server/AUTONOMY.md).

Источники, по порядку: YouTube Data API v3 (если задан YOUTUBE_API_KEY), страница поиска youtube.com, видеопоиск
DuckDuckGo. Каждый результат — только из ответа источника: ссылки, длительность и просмотры не выдумываются, а
отсутствующее поле остаётся пустым. Не получилось ни у одного — честный отказ, и модель может открыть страницу
поиска в браузере. Найденное сохраняется в чате (storage/searches.py): «открой второе» — по этому списку."""

import json
import logging
import re
import time
from typing import Any
from urllib.parse import quote_plus

import httpx2

from assistant.core.tool import current_chat
from assistant.errors import ToolError
from assistant.storage.searches import SearchStore

log = logging.getLogger(__name__)

TIMEOUT = 10
FETCH = 15          # столько результатов берётся за один поиск: «покажи ещё» — без нового запроса
SHOW = 5
STALE_SECONDS = 6 * 3600
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
API = "https://www.googleapis.com/youtube/v3"
# Фильтры страницы поиска YouTube (параметр sp): только видео; с периодом, длительностью или сортировкой по дате.
PAGE_FILTERS = {"": "EgIQAQ%3D%3D", "day": "EgQIAhAB", "week": "EgQIAxAB", "month": "EgQIBBAB", "year": "EgQIBRAB",
                "short": "EgQQARgB", "medium": "EgQQARgD", "long": "EgQQARgC", "date": "CAISAhAB"}
PERIOD_SECONDS = {"day": 86400, "week": 7 * 86400, "month": 31 * 86400, "year": 366 * 86400}
SOURCES = {"youtube_api": "YouTube Data API", "youtube": "поиск YouTube", "duckduckgo": "DuckDuckGo (видео YouTube)"}


def _seconds(text: str) -> int:
    """«1:02:03», «12:34» или ISO 8601 «PT1H2M3S» — в секунды; 0, если неизвестно."""
    text = str(text or "").strip()
    if text.startswith("PT"):
        parts = re.findall(r"(\d+)([HMS])", text)
        return sum(int(n) * {"H": 3600, "M": 60, "S": 1}[u] for n, u in parts)
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", text):
        total = 0
        for part in text.split(":"):
            total = total * 60 + int(part)
        return total
    return 0


def _clock(seconds: int) -> str:
    if not seconds:
        return ""
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def _item(video: str, title: str, channel: str = "", seconds: int = 0, published: str = "", views: str = "",
          description: str = "", thumbnail: str = "") -> dict[str, Any]:
    return {"id": video, "title": title.strip(), "channel": channel.strip(), "duration": _clock(seconds),
            "seconds": seconds, "published": published.strip(), "views": views.strip(),
            "description": " ".join(description.split())[:200],
            "thumbnail": thumbnail or f"https://i.ytimg.com/vi/{video}/mqdefault.jpg",
            "url": f"https://www.youtube.com/watch?v={video}"}


def _client() -> httpx2.Client:
    return httpx2.Client(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT, "Accept-Language": "ru,en;q=0.8"},
                         follow_redirects=True, trust_env=False)


# ---------- источники ----------

def _from_api(key: str, query: str, order: str, duration: str, period: str, language: str) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"part": "snippet", "type": "video", "maxResults": FETCH, "q": query,
                              "order": {"date": "date", "views": "viewCount"}.get(order, "relevance")}
    if duration in ("short", "medium", "long"):
        params["videoDuration"] = duration
    if period in PERIOD_SECONDS:
        since = time.gmtime(time.time() - PERIOD_SECONDS[period])
        params["publishedAfter"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", since)
    if language:
        params["relevanceLanguage"] = language
    headers = {"X-goog-api-key": key}  # ключ — в заголовке, не в адресе
    with _client() as web:
        found = web.get(f"{API}/search", params=params, headers=headers)
        found.raise_for_status()
        snippets = {i["id"]["videoId"]: i["snippet"] for i in found.json().get("items", [])
                    if i.get("id", {}).get("videoId")}
        if not snippets:
            return []
        details = web.get(f"{API}/videos", params={"part": "contentDetails,statistics", "id": ",".join(snippets)},
                          headers=headers)
        details.raise_for_status()
        extra = {i["id"]: i for i in details.json().get("items", [])}
    items = []
    for video, snippet in snippets.items():
        info = extra.get(video, {})
        views = info.get("statistics", {}).get("viewCount", "")
        items.append(_item(video, snippet.get("title", ""), snippet.get("channelTitle", ""),
                           _seconds(info.get("contentDetails", {}).get("duration", "")),
                           snippet.get("publishedAt", "")[:10], f"{int(views):,}".replace(",", " ") if views else "",
                           snippet.get("description", ""),
                           snippet.get("thumbnails", {}).get("medium", {}).get("url", "")))
    return items


def _text(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    return node.get("simpleText") or "".join(run.get("text", "") for run in node.get("runs", []))


def _renderers(node: Any, found: list[dict[str, Any]]) -> None:
    if isinstance(node, dict):
        if "videoRenderer" in node and isinstance(node["videoRenderer"], dict):
            found.append(node["videoRenderer"])
            return
        for value in node.values():
            _renderers(value, found)
    elif isinstance(node, list):
        for value in node:
            _renderers(value, found)


def _from_page(query: str, order: str, duration: str, period: str, language: str) -> list[dict[str, Any]]:
    """Публичная страница поиска youtube.com: те же результаты, что видит человек. Данные — из ytInitialData."""
    wanted = period or duration or ("date" if order == "date" else "")
    url = (f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp={PAGE_FILTERS.get(wanted, '')}"
           f"&hl={language or 'ru'}")
    with _client() as web:
        page = web.get(url, cookies={"CONSENT": "YES+1", "SOCS": "CAI"})
        page.raise_for_status()
    match = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", page.text, re.DOTALL)
    if not match:
        raise ValueError("на странице нет данных поиска")
    renderers: list[dict[str, Any]] = []
    _renderers(json.loads(match.group(1)), renderers)
    items = []
    for video in renderers:
        video_id = video.get("videoId", "")
        if not VIDEO_ID.match(video_id):
            continue
        snippet = next(iter(video.get("detailedMetadataSnippets") or []), {}).get("snippetText")
        thumbs = video.get("thumbnail", {}).get("thumbnails") or [{}]
        items.append(_item(video_id, _text(video.get("title")), _text(video.get("ownerText")),
                           _seconds(_text(video.get("lengthText"))), _text(video.get("publishedTimeText")),
                           _text(video.get("viewCountText")), _text(snippet) or _text(video.get("descriptionSnippet")),
                           thumbs[-1].get("url", "").split("?")[0]))
    return items


def _from_ddg(query: str, duration: str, period: str) -> list[dict[str, Any]]:
    from ddgs import DDGS

    found = DDGS(timeout=TIMEOUT).videos(f"{query} site:youtube.com", region="ru-ru", max_results=FETCH * 2,
                                          timelimit={"day": "d", "week": "w", "month": "m"}.get(period),
                                          duration=duration if duration in ("short", "medium", "long") else None)
    items = []
    for r in found:
        video = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", r.get("content") or "")
        if video:
            views = (r.get("statistics") or {}).get("viewCount")
            items.append(_item(video.group(1), r.get("title") or "", r.get("uploader") or r.get("publisher") or "",
                               _seconds(r.get("duration") or ""), (r.get("published") or "")[:10],
                               f"{views:,}".replace(",", " ") if isinstance(views, int) else "",
                               r.get("description") or "", (r.get("images") or {}).get("medium") or ""))
    return items


# ---------- инструменты ----------

class SearchTools:
    def __init__(self, store: SearchStore, youtube_key: str = "", opener: Any = None) -> None:
        self._store = store
        self._key = youtube_key
        self.opener = opener  # AppTools.open_url (с выводом браузера на передний план); нет ПК — None
        self.language = lambda: ""  # язык поиска YouTube по умолчанию из профиля; язык в команде важнее

    def youtube_search(self, query: str, count: int = SHOW, order: str = "relevance", duration: str = "",
                       period: str = "", language: str = "", shorts: bool = False) -> dict[str, Any]:
        query = " ".join(str(query).split())[:200]
        if not query:
            raise ToolError("Пустой запрос.")
        if not language:
            preferred = self.language()
            language = preferred if preferred in ("ru", "en") else ""
        items, source, failures = [], "", []
        providers = ([("youtube_api", lambda: _from_api(self._key, query, order, duration, period, language))]
                     if self._key else [])
        providers += [("youtube", lambda: _from_page(query, order, duration, period, language)),
                      ("duckduckgo", lambda: _from_ddg(query, duration, period))]
        for name, provider in providers:
            try:
                items = provider()
            except Exception as exc:  # у каждого источника свои ошибки; следующий источник — не повтор того же
                log.warning("Поиск YouTube через %s не удался: %s", name, exc)
                failures.append(SOURCES[name])
                continue
            if items:
                source = name
                break
        if not source:
            raise ToolError("Поиск YouTube сейчас не удался" + (f" ({', '.join(failures)})" if failures else "")
                            + ". Если пользователь просил найти или открыть, открой страницу поиска YouTube в "
                              "браузере (browser_search, engine=youtube) и скажи, что это страница поиска.")
        items = self._clean(items, shorts)
        if not items:
            raise ToolError("Подходящих видео не нашлось. Скажи об этом; можно открыть страницу поиска YouTube.")
        count = max(1, min(int(count or SHOW), 10))
        for number, item in enumerate(items, 1):
            item["n"] = number
        search_id = self._store.add(current_chat.get(), "youtube", query, SOURCES[source], items, count)
        return self._view({"id": search_id, "kind": "youtube", "query": query, "source": SOURCES[source],
                           "items": items}, 0, count)

    @staticmethod
    def _clean(items: list[dict[str, Any]], shorts: bool) -> list[dict[str, Any]]:
        """Без повторов; без Shorts (до 60 с), если о них не просили: подробный гайд — не ролик на минуту."""
        seen, kept = set(), []
        for item in items:
            if item["id"] in seen or not item["title"]:
                continue
            seen.add(item["id"])
            if not shorts and 0 < item["seconds"] <= 60:
                continue
            kept.append(item)
        return kept[:FETCH]

    def remember_web(self, query: str, results: list[dict[str, Any]], source: str = "DuckDuckGo") -> dict[str, Any]:
        """Результаты web_search — тоже нумерованный список чата: «открой второй сайт»."""
        items = [{"n": n, "title": r.get("title") or "", "url": r.get("url") or "", "text": r.get("text") or "",
                  "date": r.get("date") or ""} for n, r in enumerate((r for r in results if r.get("url")), 1)]
        search_id = self._store.add(current_chat.get(), "web", query, source, items, len(items)) if items else ""
        return {"search_id": search_id, "source": source, "results": items}

    def show_results(self, which: str = "more", search_id: str = "") -> dict[str, Any]:
        """Сохранённые результаты без нового поиска: more — следующие, current — снова эти, previous — прошлый поиск."""
        found = self._find(search_id, previous=which == "previous")
        if which == "more":
            start = found["shown"]
            if start >= len(found["items"]):
                raise ToolError("Больше сохранённых результатов нет: можно поискать по-другому.")
        else:
            start = 0
        end = min(len(found["items"]), start + SHOW)
        self._store.set_shown(found["id"], max(found["shown"], end))
        return self._view(found, start, end)

    def open_result(self, number: int, search_id: str = "", device: str = "pc") -> dict[str, Any]:
        """Открыть результат по номеру из сохранённого списка этого чата. device: pc — браузер ПК на переднем плане,
        phone — ссылку получит телефон (открывает его клиент)."""
        found = self._find(search_id)
        if time.time() - found["created"] > STALE_SECONDS:
            raise ToolError("Эти результаты поиска устарели: найди заново.")
        item = next((i for i in found["items"] if i.get("n") == int(number)), None)
        if item is None:
            raise ToolError(f"В результатах нет номера {number}: всего {len(found['items'])}.")
        what = "видео" if found["kind"] == "youtube" else "страницу"
        label = f"«{item['title']}»" + (f" ({item['channel']})" if item.get("channel") else "")
        if device == "phone":
            return {"result": f"Открываю на телефоне {what} №{item['n']}: {label}.", "_phone_url": item["url"]}
        if self.opener is None:
            raise ToolError("Управление компьютером выключено: открыть можно только на телефоне.")
        status = self.opener(item["url"]).partition("; ")[2] or "открыто."
        played = " Воспроизведение не проверялось (браузер может не запустить его сам)." if found["kind"] == "youtube" \
            else ""
        return {"result": f"Открыл {what} №{item['n']}: {label}; {status}{played}"}

    def _find(self, search_id: str, previous: bool = False) -> dict[str, Any]:
        recent = self._store.recent(current_chat.get())
        if search_id:
            found = next((s for s in recent if s["id"] == search_id), None)
        elif previous:
            kind = recent[0]["kind"] if recent else ""
            found = next((s for s in recent[1:] if s["kind"] == kind), None) if recent else None
        else:
            found = recent[0] if recent else None
        if found is None:
            raise ToolError("В этом чате нет таких результатов поиска: сначала найди.")
        return found

    @staticmethod
    def _view(found: dict[str, Any], start: int, end: int) -> dict[str, Any]:
        """Модели — номера, названия, каналы и сведения без ссылок (открывает она через open_result); клиенту — карточки."""
        items = found["items"][start:end]
        model = [{k: item[k] for k in ("n", "title", "channel", "duration", "published", "views", "description")
                  if item.get(k)} for item in items]
        cards = {"search_id": found["id"], "kind": found["kind"], "query": found["query"], "source": found["source"],
                 "items": [{k: v for k, v in item.items() if k != "seconds"} for item in items],
                 "more": end < len(found["items"])}
        return {"results": model, "shown": f"{start + 1}–{end} из {len(found['items'])}", "source": found["source"],
                "search_id": found["id"],  # только для open_result по прошлому поиску; пользователю не называется
                "for_user": "Пользователь видит эти результаты карточками. Назови номера и суть названий, без ссылок.",
                "_cards": cards}
