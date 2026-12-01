"""Векторы текста от Ollama на этом же компьютере. Наружу текст не уходит: адрес — только локальный."""

import logging
from typing import Any
from urllib.parse import urlsplit

import httpx2

log = logging.getLogger(__name__)

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
CONNECT_TIMEOUT = 2
EMBED_TIMEOUT = 60
QUERY_TIMEOUT = 20  # модель могла выгрузиться из памяти, и загрузка идёт несколько секунд


class OllamaError(Exception):
    """Ollama выключена, модели нет или ответ непонятен."""


def _local(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return parts.scheme == "http" and parts.hostname in LOCAL_HOSTS and not parts.username and parts.port != 0
    except ValueError:
        return False


class OllamaEmbedder:
    def __init__(self, url: str, model: str) -> None:
        self.model = model
        self._url = url.rstrip("/")
        wanted = bool(model) and model.lower() != "off"
        # Облачные модели Ollama выполняет на своих серверах: содержимое файлов ушло бы в интернет.
        self.enabled = wanted and "cloud" not in model.lower() and _local(url)
        if wanted and not self.enabled:
            log.warning("Поиск по смыслу выключен: OLLAMA_URL должен вести на этот компьютер, а модель — не быть "
                        "облачной.")

    def ready(self) -> bool:
        """Запущена ли Ollama и скачана ли модель. Сама ничего не запускает и не скачивает."""
        if not self.enabled:
            return False
        try:
            names = [item["name"] for item in self._send("GET", "/api/tags", None, CONNECT_TIMEOUT)["models"]]
        except (OllamaError, KeyError, TypeError):
            return False
        return self.model in names or f"{self.model}:latest" in names

    def embed(self, texts: list[str], timeout: float = EMBED_TIMEOUT) -> list[list[float]]:
        if not self.enabled:
            raise OllamaError("поиск выключен")
        data = self._send("POST", "/api/embed", {"model": self.model, "input": texts, "truncate": True}, timeout)
        vectors = data.get("embeddings") if isinstance(data, dict) else None
        if not isinstance(vectors, list) or len(vectors) != len(texts) or not all(
                isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v) for v in vectors):
            raise OllamaError("непонятный ответ")
        return vectors

    def _send(self, method: str, path: str, body: dict[str, Any] | None, timeout: float) -> Any:
        try:
            # trust_env=False и без переадресаций: ни прокси, ни ответ не уведут текст на другой адрес.
            response = httpx2.request(method, self._url + path, json=body, trust_env=False, follow_redirects=False,
                                      timeout=httpx2.Timeout(timeout, connect=CONNECT_TIMEOUT))
            response.raise_for_status()
            return response.json()
        except (httpx2.HTTPError, httpx2.InvalidURL, ValueError) as exc:
            raise OllamaError(type(exc).__name__) from exc
