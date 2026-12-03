"""Google Диск: поиск, сведения о файле, чтение текста, сохранение на ПК, папка и загрузка файла с ПК.

Нативные документы Google (Документы, Таблицы, Презентации) — не двоичные файлы: читаются экспортом в текст или CSV.
Весь Диск не синхронизируется и не индексируется; доступ к файлам и их права не меняются никогда."""

import io
import json
import re
import uuid
from pathlib import Path
from typing import Any

from assistant.errors import ToolError
from assistant.integrations.google.client import GoogleApi, block, clean

API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FIELDS = "id,name,mimeType,size,modifiedTime,webViewLink,trashed,owners(displayName),version"
MAX_FILES = 20
READ_BYTES = 3 * 1024 * 1024
READ_CHARS = 12000
DOWNLOAD_BYTES = 25 * 1024 * 1024
UPLOAD_BYTES = 20 * 1024 * 1024
FOLDER = "application/vnd.google-apps.folder"
EXPORTS = {"application/vnd.google-apps.document": ("text/plain", ".txt"),
           "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
           "application/vnd.google-apps.presentation": ("text/plain", ".txt")}
DOWNLOAD_EXPORTS = {"application/vnd.google-apps.document": (
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
                    "application/vnd.google-apps.spreadsheet": (
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
                    "application/vnd.google-apps.presentation": ("application/pdf", ".pdf")}
TEXT_TYPES = ("text/", "application/json", "application/xml", "application/csv")


def check_id(value: Any) -> str:
    value = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{5,200}", value):
        raise ToolError("Неверный идентификатор файла Диска.")
    return value


def _quote(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace("'", "\\'")


def view(item: dict[str, Any]) -> dict[str, Any]:
    owners = item.get("owners") or [{}]
    link = str(item.get("webViewLink", ""))
    return {"id": str(item.get("id", "")), "name": clean(item.get("name"), 200), "type": str(item.get("mimeType", "")),
            "size": int(item.get("size", 0) or 0), "modified": str(item.get("modifiedTime", "")),
            "owner": clean(owners[0].get("displayName"), 80), "folder": item.get("mimeType") == FOLDER,
            "link": link if link.startswith("https://docs.google.com/") or link.startswith("https://drive.google.com/")
            else "", "version": str(item.get("version", ""))}


def extract(data: bytes, mime: str, name: str) -> str:
    """Текст из скачанного: обычный текст, PDF, DOCX. Остальное — отказ, а не догадка."""
    suffix = Path(name).suffix.lower()
    if mime.startswith(TEXT_TYPES) or suffix in (".txt", ".md", ".csv", ".json", ".xml"):
        return data.decode("utf-8", errors="replace")
    if mime == "application/pdf" or suffix == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages[:30])
    if suffix == ".docx" or mime.endswith("wordprocessingml.document"):
        from docx import Document

        return "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    raise ToolError("Такой формат прочитать нельзя: поддерживаются текст, PDF, DOCX и документы Google.")


class Drive:
    def __init__(self, api: GoogleApi) -> None:
        self._api = api

    def search(self, query: str = "", kind: str = "", max_results: int = 10) -> dict[str, Any]:
        parts = ["trashed = false"]
        if query:
            parts.append(f"name contains '{_quote(clean(query, 120))}'")
        kinds = {"folder": FOLDER, "document": "application/vnd.google-apps.document",
                 "spreadsheet": "application/vnd.google-apps.spreadsheet", "pdf": "application/pdf"}
        if kind:
            if kind not in kinds:
                raise ToolError("kind — folder, document, spreadsheet или pdf.")
            parts.append(f"mimeType = '{kinds[kind]}'")
        found = self._api.json("GET", f"{API}/files", params={
            "q": " and ".join(parts), "pageSize": max(1, min(int(max_results or 10), MAX_FILES)),
            "orderBy": "modifiedTime desc", "fields": f"files({FIELDS}),nextPageToken", "spaces": "drive"})
        return {"files": [view(item) for item in found.get("files", []) or []],
                "more": bool(found.get("nextPageToken"))}

    def metadata(self, file_id: str) -> dict[str, Any]:
        return view(self._api.json("GET", f"{API}/files/{check_id(file_id)}", params={"fields": FIELDS}))

    def read(self, file_id: str) -> dict[str, Any]:
        meta = self.metadata(file_id)
        if meta["folder"]:
            raise ToolError("Это папка: прочитать можно только файл.")
        mime = meta["type"]
        if mime in EXPORTS:
            target, _ = EXPORTS[mime]
            reply = self._api.call("GET", f"{API}/files/{meta['id']}/export", params={"mimeType": target},
                                   max_bytes=READ_BYTES)
            text = reply.body.decode("utf-8", errors="replace")
        elif mime.startswith("application/vnd.google-apps."):
            raise ToolError("Этот вид документа Google прочитать нельзя (поддерживаются Документы, Таблицы, "
                            "Презентации).")
        else:
            if meta["size"] > READ_BYTES:
                raise ToolError("Файл слишком большой для чтения (больше 3 МБ).")
            reply = self._api.call("GET", f"{API}/files/{meta['id']}", params={"alt": "media"}, max_bytes=READ_BYTES)
            text = extract(reply.body, mime, meta["name"])
        full = block(text, READ_CHARS * 4)
        return {**meta, "text": full[:READ_CHARS], "cut": len(full) > READ_CHARS}

    def content(self, file_id: str) -> tuple[dict[str, Any], bytes, str]:
        """(сведения, данные, MIME) для сохранения на ПК. Документы Google — экспортом в DOCX/XLSX/PDF."""
        meta = self.metadata(file_id)
        if meta["folder"]:
            raise ToolError("Это папка: сохранить можно только файл.")
        mime = meta["type"]
        if mime in DOWNLOAD_EXPORTS:
            target, suffix = DOWNLOAD_EXPORTS[mime]
            reply = self._api.call("GET", f"{API}/files/{meta['id']}/export", params={"mimeType": target},
                                   max_bytes=DOWNLOAD_BYTES)
            name = meta["name"] if meta["name"].lower().endswith(suffix) else meta["name"] + suffix
            return {**meta, "name": name}, reply.body, target
        if mime.startswith("application/vnd.google-apps."):
            raise ToolError("Этот вид документа Google сохранить нельзя.")
        if meta["size"] > DOWNLOAD_BYTES:
            raise ToolError("Файл больше 25 МБ: сохраните его из браузера.")
        reply = self._api.call("GET", f"{API}/files/{meta['id']}", params={"alt": "media"}, max_bytes=DOWNLOAD_BYTES)
        return meta, reply.body, mime

    def create_folder(self, name: str, parent: str = "") -> dict[str, Any]:
        body: dict[str, Any] = {"name": clean(name, 200), "mimeType": FOLDER}
        if not body["name"]:
            raise ToolError("Нужно название папки.")
        if parent:
            body["parents"] = [check_id(parent)]
        return {"status": "папка создана", **view(self._api.json("POST", f"{API}/files", json_body=body,
                                                                  params={"fields": FIELDS}))}

    def upload(self, file: Path, data: bytes, mime: str, parent: str = "") -> dict[str, Any]:
        if len(data) > UPLOAD_BYTES:
            raise ToolError("Файл больше 20 МБ: загрузите его через браузер.")
        meta: dict[str, Any] = {"name": file.name}
        if parent:
            meta["parents"] = [check_id(parent)]
        boundary = "jarvis-" + uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
                f"--{boundary}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
        created = self._api.json("POST", UPLOAD, params={"uploadType": "multipart", "fields": FIELDS}, content=body,
                                 headers={"Content-Type": f"multipart/related; boundary={boundary}"}, timeout=60)
        return {"status": "файл загружен (доступ — только у вас)", **view(created)}
