"""GitHub REST API: чтение выбранных пользователем репозиториев, коммиты, сравнение, issues, pull requests, CI, а также
issue и комментарий — только кнопкой.

Доступ — fine-grained token (PAT) с минимальными правами; хранится только в Диспетчере учётных данных Windows и вводится
в окне на самом ПК (не в чате и не с телефона). Список репозиториев задаёт пользователь: остальные недоступны, даже если
токен их видит. Push, merge, удаление веток, workflows, secrets, права и защита веток не реализованы намеренно.

Удалённый репозиторий — не папка ПК: локальный guard здесь не применяется, но секретные по названию пути (.env, ключи,
credentials) не читаются и не показываются в изменениях."""

import base64
import logging
import re
import time
from collections.abc import Callable
from typing import Any

from assistant.errors import ToolError
from assistant.integrations.credentials import SecretStore
from assistant.integrations.google.client import block, clean
from assistant.integrations.http import Http, Reply, ServiceError
from assistant.integrations.registry import IntegrationRegistry

log = logging.getLogger(__name__)

API = "https://api.github.com"
SECRET = "github"
MAX_REPOS = 30
PAGE = 20
FILE_BYTES = 200 * 1024
FILE_CHARS = 15000
PATCH_CHARS = 1500
DIFF_CHARS = 12000
MAX_FILES_LISTED = 50
BODY_CHARS = 4000
COMMENTS = 10
REPO = re.compile(r"^[A-Za-z0-9_.\-]{1,100}/[A-Za-z0-9_.\-]{1,100}$")
REF = re.compile(r"^[A-Za-z0-9_.\-/]{1,200}$")
# Пути, которые не читаются и чьи изменения не показываются: секреты, ключи, учётные данные.
SECRET_PATH = re.compile(
    r"(^|/)(\.env(\..+)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|\.docker/config\.json|id_(rsa|dsa|ecdsa|ed25519)"
    r"(\.pub)?|known_hosts|.*\.(pem|key|p12|pfx|jks|keystore|kdbx|ovpn|gpg|asc)|.*(secret|credential|password|passwd|"
    r"token|private[_-]?key|service[_-]?account).*|.*\.tfstate(\.backup)?|.*\.sqlite3?|.*\.db)$", re.IGNORECASE)
EXAMPLE = re.compile(r"\.(example|sample|template|dist)$", re.IGNORECASE)


def secret_path(path: str) -> bool:
    path = str(path or "").replace("\\", "/").strip("/")
    if EXAMPLE.search(path):
        return False
    return bool(SECRET_PATH.search(path))


def _repo(value: Any) -> str:
    value = str(value or "").strip().removeprefix("https://github.com/").strip("/")
    if value.endswith(".git"):
        value = value[:-4]
    if not REPO.match(value) or ".." in value:
        raise ToolError("Репозиторий — в виде владелец/имя.")
    return value


def _ref(value: Any) -> str:
    value = str(value or "").strip()
    if value and (not REF.match(value) or ".." in value):
        raise ToolError("Неверная ветка или коммит.")
    return value


def _path(value: Any) -> str:
    value = str(value or "").replace("\\", "/").strip().strip("/")
    if ".." in value.split("/") or len(value) > 400 or not value.isprintable():
        raise ToolError("Неверный путь в репозитории.")
    return value


class GitHub:
    def __init__(self, http: Http, store: SecretStore, registry: IntegrationRegistry,
                 clock: Callable[[], float] = time.time) -> None:
        self._http = http
        self._store = store
        self._registry = registry
        self._clock = clock

    # ---------- подключение ----------

    def connect(self, token: str, repos: list[str], allow_classic: bool = False) -> dict[str, Any]:
        """Проверить токен (GET /user), сохранить его только в хранилище Windows, записать список репозиториев.

        По умолчанию — только fine-grained token (github_pat_…): его права ограничены выбранными репозиториями.
        Классический (ghp_…) и токены OAuth/приложений (gho_, ghu_, ghs_) обычно дают доступ ко всем репозиториям
        аккаунта: принимаются только с отдельной отметкой пользователя (allow_classic) в окне на ПК."""
        token = str(token or "").strip()
        if not re.fullmatch(r"(github_pat_|ghp_|gho_|ghu_|ghs_)[A-Za-z0-9_]{20,255}", token):
            raise ToolError("Это не похоже на токен GitHub. Нужен fine-grained token (github_pat_…).")
        if not token.startswith("github_pat_") and not allow_classic:
            raise ToolError("Это классический токен GitHub: он обычно открывает все репозитории аккаунта. Создайте "
                            "fine-grained token (github_pat_…) с доступом только к нужным репозиториям или отдельно "
                            "отметьте, что принимаете широкий доступ.")
        if not self._store.available:
            raise ToolError("Защищённое хранилище Windows недоступно: токен не сохранён.")
        allowed = self._repos(repos)
        reply = self._send("GET", "/user", token)
        if reply.status == 401:
            raise ToolError("GitHub не принял токен.")
        self._check(reply)
        user = reply.json()
        self._store.put(SECRET, {"token": token})
        kind = "fine-grained" if token.startswith("github_pat_") else "classic"
        self._registry.connected("github", str(user.get("id", "")), clean(user.get("login"), 80),
                                 [], {"repos": allowed, "token_kind": kind})
        return {"account": clean(user.get("login"), 80), "repos": allowed, "token_kind": kind}

    @staticmethod
    def _repos(repos: Any) -> list[str]:
        values = repos if isinstance(repos, list) else str(repos or "").replace(",", " ").split()
        found = list(dict.fromkeys(_repo(v).lower() for v in values if str(v).strip()))
        if len(found) > MAX_REPOS:
            raise ToolError(f"Не больше {MAX_REPOS} репозиториев.")
        return found

    def set_repos(self, repos: Any) -> list[str]:
        allowed = self._repos(repos)
        self._registry.update_settings("github", {"repos": allowed})
        return allowed

    def disconnect(self) -> dict[str, Any]:
        """Токен удаляется здесь. Отозвать сам fine-grained token может только владелец на github.com (Settings ->
        Developer settings): REST API для этого нет."""
        had = self._store.get(SECRET) is not None
        self._store.delete(SECRET)
        self._registry.forget("github")
        return {"revoked": False, "had_token": had,
                "note": "Токен удалён из Джарвиса. Отзовите его на github.com: Settings → Developer settings → "
                        "Personal access tokens."}

    def allowed(self) -> list[str]:
        return list(self._registry.get("github")["settings"].get("repos", []))

    # ---------- запросы ----------

    def _send(self, method: str, path: str, token: str, params: dict[str, Any] | None = None,
              json_body: Any = None, max_bytes: int = 4 * 1024 * 1024) -> Reply:
        return self._http.request(method, API + path, params=params, json_body=json_body, max_bytes=max_bytes,
                                  headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                           "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "Jarvis-assistant"})

    def _call(self, method: str, path: str, repo: str = "", **kwargs: Any) -> Any:
        if repo and repo.lower() not in self.allowed():
            raise ToolError(f"Репозиторий {repo} не в списке разрешённых. Добавить его можно в разделе «Интеграции» "
                            "на ПК.")
        saved = self._store.get(SECRET) or {}
        if not saved.get("token"):
            self._registry.set_status("github", "reauth", "Токен GitHub не найден.")
            raise ToolError("Токен GitHub не найден. Подключите GitHub заново в разделе «Интеграции» на ПК.")
        with self._registry.call("github"):
            try:
                reply = self._check(self._send(method, path, saved["token"], **kwargs))
            except ServiceError as exc:
                if exc.kind == "auth":
                    self._registry.set_status("github", "reauth", "GitHub не принял токен: истёк или отозван.")
                elif exc.kind in ("network", "provider"):
                    self._registry.failed("github", str(exc))
                raise
        self._registry.recovered("github")
        return reply.json() if reply.body else {}

    def _check(self, reply: Reply) -> Reply:
        if 200 <= reply.status < 300:
            return reply
        status, headers = reply.status, reply.headers
        if status == 401:
            raise ServiceError("GitHub не принял токен: истёк или отозван. Подключите заново.", "auth", status)
        if status in (403, 429) and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers):
            reset = headers.get("x-ratelimit-reset", "")
            wait = ""
            if reset.isdigit():
                wait = f" Лимит восстановится в {time.strftime('%H:%M', time.localtime(int(reset)))}."
            raise ServiceError("GitHub ограничил частоту запросов." + wait, "rate", status,
                               float(headers.get("retry-after", "0") or 0))
        if status == 403:
            raise ServiceError("У токена нет прав на это действие (fine-grained token: проверьте выданные права).",
                               "forbidden", status)
        if status == 404:
            raise ServiceError("Не найдено: нет такого объекта или у токена нет к нему доступа.", "gone", status)
        if status in (409, 422):
            raise ServiceError("GitHub отклонил запрос: данные неверны или объект изменился.", "request", status)
        if status >= 500:
            raise ServiceError("GitHub временно недоступен.", "provider", status)
        raise ServiceError(f"GitHub ответил ошибкой {status}.", "request", status)

    # ---------- чтение ----------

    def repositories(self) -> list[dict[str, Any]]:
        return [{"repo": repo} for repo in self.allowed()]

    def repository(self, repo: str) -> dict[str, Any]:
        repo = _repo(repo)
        data = self._call("GET", f"/repos/{repo}", repo)
        return {"repo": clean(data.get("full_name"), 200), "about": clean(data.get("description"), 300),
                "private": bool(data.get("private")), "default_branch": clean(data.get("default_branch"), 100),
                "language": clean(data.get("language"), 40), "open_issues": int(data.get("open_issues_count", 0) or 0),
                "updated": str(data.get("pushed_at", "")), "stars": int(data.get("stargazers_count", 0) or 0)}

    def files(self, repo: str, path: str = "", ref: str = "") -> dict[str, Any]:
        repo, path, ref = _repo(repo), _path(path), _ref(ref)
        data = self._call("GET", f"/repos/{repo}/contents/{path}", repo, params={"ref": ref} if ref else None)
        items = data if isinstance(data, list) else [data]
        listed = [{"name": clean(i.get("name"), 200), "path": clean(i.get("path"), 400), "type": str(i.get("type", "")),
                   "size": int(i.get("size", 0) or 0), "hidden": secret_path(str(i.get("path", "")))}
                  for i in items[:200]]
        return {"repo": repo, "path": path or "/", "items": listed, "more": len(items) > 200}

    def read(self, repo: str, path: str, ref: str = "") -> dict[str, Any]:
        repo, path, ref = _repo(repo), _path(path), _ref(ref)
        if not path:
            raise ToolError("Нужен путь к файлу.")
        if secret_path(path):
            raise ToolError("Файл похож на секретный (ключи, токены, .env): Джарвис его не читает.")
        data = self._call("GET", f"/repos/{repo}/contents/{path}", repo, params={"ref": ref} if ref else None)
        if isinstance(data, list) or data.get("type") != "file":
            raise ToolError("Это папка, а не файл: список — github_list_files.")
        if int(data.get("size", 0) or 0) > FILE_BYTES:
            raise ToolError("Файл больше 200 КБ: целиком не читается.")
        raw = base64.b64decode(str(data.get("content", "")) or b"")
        if b"\x00" in raw[:4000]:
            raise ToolError("Это двоичный файл: читать можно только текст.")
        text = raw.decode("utf-8", errors="replace")
        return {"repo": repo, "path": path, "ref": ref or "", "sha": str(data.get("sha", ""))[:12],
                "text": block(text, FILE_CHARS) if len(text) > FILE_CHARS else text, "cut": len(text) > FILE_CHARS}

    @staticmethod
    def _commit(item: dict[str, Any]) -> dict[str, Any]:
        commit = item.get("commit", {}) or {}
        author = commit.get("author", {}) or {}
        return {"sha": str(item.get("sha", ""))[:12], "message": clean(commit.get("message"), 300),
                "author": clean(author.get("name"), 80), "date": str(author.get("date", ""))}

    def commits(self, repo: str, ref: str = "", path: str = "", count: int = 10) -> dict[str, Any]:
        repo, ref, path = _repo(repo), _ref(ref), _path(path)
        params: dict[str, Any] = {"per_page": max(1, min(int(count or 10), PAGE))}
        if ref:
            params["sha"] = ref
        if path:
            params["path"] = path
        data = self._call("GET", f"/repos/{repo}/commits", repo, params=params)
        return {"repo": repo, "commits": [self._commit(item) for item in data or []]}

    @staticmethod
    def _files(files: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
        listed, used = [], 0
        for item in (files or [])[:MAX_FILES_LISTED]:
            name = str(item.get("filename", ""))
            entry = {"file": clean(name, 300), "status": str(item.get("status", "")),
                     "added": int(item.get("additions", 0) or 0), "removed": int(item.get("deletions", 0) or 0)}
            if secret_path(name):
                entry["patch"] = "(изменения секретного по названию файла не показываются)"
            elif used < DIFF_CHARS and item.get("patch"):
                patch = str(item["patch"])[:PATCH_CHARS]
                used += len(patch)
                entry["patch"] = patch
            listed.append(entry)
        return listed, len(files or [])

    def commit(self, repo: str, sha: str) -> dict[str, Any]:
        repo, sha = _repo(repo), _ref(sha)
        if not sha:
            raise ToolError("Нужен коммит (sha).")
        data = self._call("GET", f"/repos/{repo}/commits/{sha}", repo)
        files, total = self._files(data.get("files", []))
        stats = data.get("stats", {}) or {}
        return {**self._commit(data), "repo": repo, "files": files, "files_total": total,
                "added": int(stats.get("additions", 0) or 0), "removed": int(stats.get("deletions", 0) or 0)}

    def compare(self, repo: str, base: str, head: str) -> dict[str, Any]:
        repo, base, head = _repo(repo), _ref(base), _ref(head)
        if not base or not head:
            raise ToolError("Нужны обе точки сравнения: base и head.")
        data = self._call("GET", f"/repos/{repo}/compare/{base}...{head}", repo)
        files, total = self._files(data.get("files", []))
        commits = [self._commit(c) for c in (data.get("commits") or [])[-PAGE:]]
        return {"repo": repo, "base": base, "head": head, "status": str(data.get("status", "")),
                "ahead": int(data.get("ahead_by", 0) or 0), "behind": int(data.get("behind_by", 0) or 0),
                "commits": commits, "files": files, "files_total": total}

    @staticmethod
    def _issue(item: dict[str, Any]) -> dict[str, Any]:
        return {"number": int(item.get("number", 0) or 0), "title": clean(item.get("title"), 200),
                "state": str(item.get("state", "")), "author": clean((item.get("user") or {}).get("login"), 80),
                "updated": str(item.get("updated_at", "")), "comments": int(item.get("comments", 0) or 0),
                "labels": [clean(l.get("name"), 40) for l in (item.get("labels") or [])[:8]]}

    def issues(self, repo: str, state: str = "open", count: int = 10) -> dict[str, Any]:
        repo = _repo(repo)
        state = state if state in ("open", "closed", "all") else "open"
        data = self._call("GET", f"/repos/{repo}/issues", repo, params={
            "state": state, "per_page": max(1, min(int(count or 10), PAGE)), "sort": "updated"})
        return {"repo": repo, "issues": [self._issue(i) for i in data or [] if "pull_request" not in i]}

    def issue(self, repo: str, number: int) -> dict[str, Any]:
        repo = _repo(repo)
        data = self._call("GET", f"/repos/{repo}/issues/{int(number)}", repo)
        comments = self._call("GET", f"/repos/{repo}/issues/{int(number)}/comments", repo,
                              params={"per_page": COMMENTS}) if data.get("comments") else []
        return {**self._issue(data), "repo": repo, "text": block(data.get("body"), BODY_CHARS),
                "discussion": [{"author": clean((c.get("user") or {}).get("login"), 80),
                                "text": block(c.get("body"), 1500)} for c in comments or []]}

    def pulls(self, repo: str, state: str = "open", count: int = 10) -> dict[str, Any]:
        repo = _repo(repo)
        state = state if state in ("open", "closed", "all") else "open"
        data = self._call("GET", f"/repos/{repo}/pulls", repo, params={
            "state": state, "per_page": max(1, min(int(count or 10), PAGE))})
        return {"repo": repo, "pulls": [{**self._issue(p), "draft": bool(p.get("draft")),
                                         "branch": clean((p.get("head") or {}).get("ref"), 100)} for p in data or []]}

    def pull(self, repo: str, number: int) -> dict[str, Any]:
        repo = _repo(repo)
        data = self._call("GET", f"/repos/{repo}/pulls/{int(number)}", repo)
        files = self._call("GET", f"/repos/{repo}/pulls/{int(number)}/files", repo, params={"per_page": 50})
        listed, total = self._files(files)
        return {**self._issue(data), "repo": repo, "text": block(data.get("body"), BODY_CHARS),
                "draft": bool(data.get("draft")), "merged": bool(data.get("merged")),
                "base": clean((data.get("base") or {}).get("ref"), 100),
                "head": clean((data.get("head") or {}).get("ref"), 100), "files": listed, "files_total": total}

    def runs(self, repo: str, branch: str = "", count: int = 5) -> dict[str, Any]:
        repo, branch = _repo(repo), _ref(branch)
        params: dict[str, Any] = {"per_page": max(1, min(int(count or 5), 10))}
        if branch:
            params["branch"] = branch
        data = self._call("GET", f"/repos/{repo}/actions/runs", repo, params=params)
        return {"repo": repo, "runs": [{"id": int(r.get("id", 0) or 0), "name": clean(r.get("name"), 120),
                                        "branch": clean(r.get("head_branch"), 100),
                                        "sha": str(r.get("head_sha", ""))[:12], "status": str(r.get("status", "")),
                                        "result": str(r.get("conclusion") or ""), "updated": str(r.get("updated_at", ""))}
                                       for r in (data.get("workflow_runs") or [])]}

    # ---------- изменения (только кнопкой) ----------

    def visibility(self, repo: str) -> str:
        return "приватный репозиторий" if self.repository(repo)["private"] else "ПУБЛИЧНЫЙ репозиторий: увидят все"

    def create_issue(self, repo: str, title: str, body: str = "") -> dict[str, Any]:
        repo, title = _repo(repo), clean(title, 250)
        if not title:
            raise ToolError("Нужен заголовок issue.")
        data = self._call("POST", f"/repos/{repo}/issues", repo,
                          json_body={"title": title, "body": str(body or "")[:20000]})
        return {"status": "issue создан", "number": int(data.get("number", 0) or 0),
                "link": str(data.get("html_url", ""))}

    def comment(self, repo: str, number: int, body: str) -> dict[str, Any]:
        repo, text = _repo(repo), str(body or "").strip()
        if not text:
            raise ToolError("Пустой комментарий.")
        data = self._call("POST", f"/repos/{repo}/issues/{int(number)}/comments", repo,
                          json_body={"body": text[:20000]})
        return {"status": "комментарий добавлен", "link": str(data.get("html_url", ""))}
