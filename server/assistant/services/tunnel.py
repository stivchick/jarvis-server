"""Запускает cloudflared и публикует выданный адрес в secret gist, чтобы телефон нашёл его сам.

Запись подписана API_ACCESS_KEY: даже получив доступ к gist, чужой не сможет подменить адрес
и выманить у телефона ключ.
"""

import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx2

from assistant.config import Settings
from assistant.services import child_process

log = logging.getLogger(__name__)

GISTS_URL = "https://api.github.com/gists"
GIST_FILE = "jarvis-server.json"
GIST_TIMEOUT = 20
GIST_ID_PATTERN = re.compile(r"[0-9a-fA-F]{16,64}")
URL_PATTERN = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
FIRST_DELAY, MAX_DELAY = 5, 300
STABLE_SECONDS = 600  # проработал столько — следующая пауза перед перезапуском снова короткая


def record(url: str, key: str, stamp: int) -> dict[str, Any]:
    signature = hmac.new(key.encode(), f"{url}\n{stamp}".encode(), hashlib.sha256).hexdigest()
    return {"url": url, "updated": stamp, "signature": signature}


class GistPublisher:
    def __init__(self, token: str, key: str, gist_id: str, id_path: Path) -> None:
        self._token = token
        self._key = key
        self._configured_id = gist_id
        self._id_path = id_path
        self._created_id = ""

    @property
    def enabled(self) -> bool:
        return bool(self._token)

    def gist_id(self) -> str:
        value = self._configured_id
        if not value and self._id_path.is_file():
            value = self._id_path.read_text(encoding="utf-8").strip()
        return value if GIST_ID_PATTERN.fullmatch(value) else self._created_id

    def publish(self, url: str) -> str:
        """Возвращает ID gist, в который записан адрес."""
        files = {GIST_FILE: {"content": json.dumps(record(url, self._key, int(time.time())))}}
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/vnd.github+json"}
        gist_id = self.gist_id()
        if gist_id:
            response = httpx2.patch(f"{GISTS_URL}/{gist_id}", headers=headers,
                                    json={"files": files}, timeout=GIST_TIMEOUT)
        else:
            response = httpx2.post(GISTS_URL, headers=headers, timeout=GIST_TIMEOUT,
                                   json={"description": "Jarvis server address", "public": False, "files": files})
        if response.status_code not in (200, 201):
            raise RuntimeError(f"GitHub ответил {response.status_code}. Проверьте токен (право gist) и GIST_ID.")
        self._created_id = response.json()["id"]  # не создавать второй, если файл ниже не запишется
        self._id_path.write_text(self._created_id, encoding="utf-8")
        return self._created_id


class Tunnel:
    def __init__(self, settings: Settings) -> None:
        self.enabled = settings.tunnel_enabled
        self._port = settings.port
        self._cloudflared_path = settings.cloudflared_path
        self._publisher = GistPublisher(settings.github_gist_token, settings.api_access_key,
                                        settings.gist_id, settings.gist_id_path)
        self._state = {"url": "", "gist_id": "", "error": ""}
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def state(self) -> dict[str, Any]:
        return {**self._state, "enabled": self.enabled}

    def start(self) -> None:
        if not self.enabled:
            return
        self._stop.clear()
        self._state["gist_id"] = self._publisher.gist_id()
        self._thread = threading.Thread(target=self._run, name="tunnel", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Блокирует, пока cloudflared не закроется."""
        with self._lock:  # после этого новый процесс уже не запустится
            self._stop.set()
            process = self._process
        if process:
            child_process.stop(process)
        if self._thread:
            self._thread.join(2)
            self._thread = None

    def _find_cloudflared(self) -> str:
        candidates = [self._cloudflared_path, shutil.which("cloudflared") or ""]
        for variable in ("ProgramFiles(x86)", "ProgramFiles"):
            candidates.append(os.path.join(os.getenv(variable, ""), "cloudflared", "cloudflared.exe"))
        return next((c for c in candidates if c and os.path.isfile(c)), "")

    def _launch(self, program: str) -> subprocess.Popen | None:
        with self._lock:
            if self._stop.is_set():
                return None
            self._process = subprocess.Popen(
                [program, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self._port}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        child_process.bind_to_parent(self._process)
        return self._process

    def _run(self) -> None:
        program = self._find_cloudflared()
        if not program:
            self._state["error"] = "cloudflared не найден: winget install --id Cloudflare.cloudflared"
            log.warning(self._state["error"])
            return
        delay = FIRST_DELAY
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                process = self._launch(program)
                if process is None:
                    break
                with process.stderr:
                    for line in process.stderr:
                        self._on_line(line)
                process.wait()
            except Exception as exc:  # поток должен жить: он поднимает туннель заново
                self._state["error"] = f"cloudflared не запускается: {exc}"
                log.warning(self._state["error"])
            self._state["url"] = ""
            if self._stop.is_set():
                break
            log.warning("Туннель остановился, перезапуск через %s с", delay)
            self._stop.wait(delay)
            delay = FIRST_DELAY if time.monotonic() - started > STABLE_SECONDS else min(delay * 2, MAX_DELAY)

    def _on_line(self, line: str) -> None:
        match = URL_PATTERN.search(line)
        if match and match.group() != self._state["url"]:
            self._state["url"] = match.group()
            log.info("Туннель: %s", match.group())
            threading.Thread(target=self._publish, args=(match.group(),), name="gist", daemon=True).start()

    def _publish(self, url: str) -> None:
        if not self._publisher.enabled:
            self._state["error"] = "Нет GITHUB_GIST_TOKEN: адрес на телефон придётся вводить вручную."
            return
        delay = FIRST_DELAY
        while not self._stop.is_set() and self._state["url"] == url:
            try:
                self._state.update(gist_id=self._publisher.publish(url), error="")
                log.info("Адрес опубликован. ID для телефона: %s", self._state["gist_id"])
                return
            except Exception as exc:  # сеть, GitHub, запись файла: повторяем, пока адрес актуален
                self._state["error"] = str(exc)
                log.warning("Не удалось опубликовать адрес: %s", exc)
            self._stop.wait(delay)
            delay = min(delay * 2, MAX_DELAY)
