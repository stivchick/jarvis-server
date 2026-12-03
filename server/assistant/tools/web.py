"""Поиск в интернете и чтение веб-страниц. Адреса домашней сети закрыты."""

import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx2

from assistant.errors import ToolError

MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_PAGE_CHARS = 12000
MAX_REDIRECTS = 5
PAGE_TIMEOUT = 15
SEARCH_TIMEOUT = 10
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) VoiceAssistant"


def web_search(query: str, news: bool = False, period: str = "") -> list[dict[str, Any]]:
    from ddgs import DDGS

    limit = period if period in ("d", "w", "m", "y") else None
    try:
        engine = DDGS(timeout=SEARCH_TIMEOUT)
        search = engine.news if news else engine.text
        found = search(query, region="ru-ru", timelimit=limit, max_results=6)
    except Exception as exc:  # библиотека бросает разные типы
        raise ToolError(f"Поиск не удался: {exc}") from exc
    return [{"title": r.get("title"), "url": r.get("href") or r.get("url"),
             "text": r.get("body"), "date": r.get("date")} for r in found]


def found_urls(results: Any) -> set[str]:
    rows = results.get("results", []) if isinstance(results, dict) else results
    return {r["url"] for r in rows if r.get("url")}


def _is_public(address: str) -> bool:
    return ipaddress.ip_address(address.split("%")[0]).is_global


def check_public(url: str) -> None:
    """Не даёт читать сам компьютер, роутер и другие адреса домашней сети."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ToolError("Можно читать только адреса http и https.")
    try:
        addresses = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except (OSError, ValueError) as exc:
        raise ToolError("Адрес сайта не найден.") from exc
    if not all(_is_public(address[4][0]) for address in addresses):
        raise ToolError("Локальные и внутренние адреса читать нельзя.")


LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".home", ".internal", ".intranet", ".corp", ".home.arpa")
NUMBER_LABEL = re.compile(r"(0x[0-9a-f]*|\d+)", re.IGNORECASE)


def check_public_name(url: str) -> None:
    """Без обращения к DNS: адрес в браузере пользователя не ведёт на сам компьютер, роутер и домашнюю сеть.
    Браузер понимает и «короткие» записи IP (127.1, 0x7f.1, 2130706433), поэтому числовой адрес принимается
    только в обычном виде и только публичный. Имя без точки и домашние зоны — тоже сеть дома."""
    try:
        host = urlsplit(url).hostname or ""
        if ":" not in host:  # как браузер: «ｌｏｃａｌｈｏｓｔ» и «１２７。０。０。１» — тот же адрес
            host = host.encode("idna").decode("ascii")
        host = host.rstrip(".").lower()
    except (ValueError, UnicodeError) as exc:
        raise ToolError("Неверный адрес.") from exc
    if ":" in host:  # IPv6
        try:
            public = ipaddress.ip_address(host.split("%")[0]).is_global
        except ValueError:
            public = False
    elif NUMBER_LABEL.fullmatch(host.rsplit(".", 1)[-1]):  # браузер прочтёт это как IPv4
        try:
            public = ipaddress.IPv4Address(host).is_global
        except ValueError:
            public = False
    else:
        public = "." in host and host != "localhost" and not host.endswith(LOCAL_SUFFIXES)
    if not public:
        raise ToolError("Локальные и внутренние адреса открывать нельзя.")


def check_peer(response: httpx2.Response) -> None:
    """Куда соединились на самом деле: ответ DNS мог смениться после проверки."""
    stream = response.extensions.get("network_stream")
    peer = stream.get_extra_info("server_addr") if stream else None
    if not peer or not _is_public(peer[0]):
        raise ToolError("Локальные и внутренние адреса читать нельзя.")


def _download(url: str) -> tuple[str, bytes, str]:
    """Конечный адрес, тело и content-type."""
    try:
        with httpx2.Client(timeout=PAGE_TIMEOUT, headers={"User-Agent": USER_AGENT},
                           follow_redirects=False, trust_env=False) as web:
            for _ in range(MAX_REDIRECTS):
                check_public(url)  # проверяется и каждое перенаправление
                with web.stream("GET", url) as response:
                    check_peer(response)
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    kind = response.headers.get("content-type", "")
                    if response.status_code != 200 or not ("html" in kind or kind.startswith("text/")):
                        raise ToolError(f"Страницу прочитать нельзя (код {response.status_code}).")
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > MAX_PAGE_BYTES:
                            break
                    return url, bytes(body), kind
    except httpx2.HTTPError as exc:
        raise ToolError(f"Сайт не отвечает: {exc}") from exc
    raise ToolError("Слишком много перенаправлений.")


def read_page(url: str) -> dict[str, Any]:
    from lxml import etree, html

    final, body, kind = _download(url.strip())
    charset = kind.partition("charset=")[2].split(";")[0].strip(' "') or None
    if "html" not in kind:
        return {"url": final, "text": body.decode(charset or "utf-8", "replace")[:MAX_PAGE_CHARS], "links": []}
    if not charset and b"charset" not in body[:4000].lower():
        charset = "utf-8"
    try:
        root = html.fromstring(body, parser=html.HTMLParser(encoding=charset))
    except (etree.ParserError, LookupError, ValueError) as exc:
        raise ToolError("Не удалось разобрать страницу.") from exc
    etree.strip_elements(root, "script", "style", "noscript", "svg", etree.Comment, with_tail=False)
    links = []
    for a in root.iter("a"):
        label, href = " ".join(a.text_content().split()), a.get("href", "")
        if len(label) > 15 and href and not href.startswith("#"):
            target = urljoin(final, href)
            if target.startswith(("http://", "https://")):
                links.append({"text": label[:100], "url": target})
    title = root.findtext(".//title") or ""
    lines = (" ".join(line.split()) for line in root.text_content().splitlines())
    return {"url": final, "title": title.strip(), "text": "\n".join(l for l in lines if l)[:MAX_PAGE_CHARS],
            "links": links[:25]}
