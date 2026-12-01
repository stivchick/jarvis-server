"""Запрос сделан в окне на этом же компьютере? Решает сервер, а не клиент.

Запросы через туннель тоже приходят с 127.0.0.1, поэтому одного адреса мало: отличить их помогают заголовки
посредника и имя сервера в запросе. Любое сомнение — «не местный». Ключ доступа при этом нужен как всегда."""

from urllib.parse import urlsplit

from fastapi import Request

from assistant.errors import ApiError

LOOPBACK = ("127.0.0.1", "::1")
LOCAL_NAMES = (*LOOPBACK, "localhost")
PROXY_HEADERS = ("cf-", "cdn-loop", "x-forwarded", "forwarded", "x-real-ip", "via")


def is_local(request: Request) -> bool:
    if request.client is None or request.client.host not in LOOPBACK:
        return False
    if any(name.lower().startswith(PROXY_HEADERS) for name in request.headers):
        return False
    host = request.headers.get("host", "")
    try:
        if urlsplit(f"//{host}").hostname not in LOCAL_NAMES:
            return False
    except ValueError:
        return False
    # Чужая страница, открытая на этом же компьютере: её выдаёт Origin.
    return request.headers.get("origin", f"http://{host}") == f"http://{host}"


def require_local(request: Request) -> None:
    if not is_local(request):
        raise ApiError(400, "Это действие доступно только в окне на самом компьютере.")
