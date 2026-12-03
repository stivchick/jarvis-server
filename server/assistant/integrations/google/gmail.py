"""Gmail: поиск и чтение писем, черновики, отправка черновика, отметки. Письма — чужой текст: HTML не выполняется,
внешние картинки (и пиксели слежения) не загружаются — из HTML берётся только текст. Весь ящик никуда не выгружается:
за вызов — не больше MAX_RESULTS писем и ограниченный объём текста."""

import base64
import hashlib
import re
from email.message import EmailMessage
from email.utils import getaddresses, make_msgid
from html.parser import HTMLParser
from typing import Any

from assistant.errors import ToolError, UnknownOutcome
from assistant.integrations.google.client import GoogleApi, block, clean
from assistant.integrations.http import ServiceError

API = "https://gmail.googleapis.com/gmail/v1/users/me"
MAX_RESULTS = 10
BODY_CHARS = 6000
THREAD_MESSAGES = 10
THREAD_CHARS = 12000
SNIPPET = 200
MAX_RECIPIENTS = 10
MAX_BODY = 20000
HEADERS = ("From", "To", "Cc", "Subject", "Date")
ADDRESS = re.compile(r"^[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+$")
ATTACHMENT_TEXT_TYPES = {".txt", ".csv", ".md", ".pdf", ".docx"}
ATTACHMENT_MAX = 5 * 1024 * 1024
SKIP_TAGS = {"script", "style", "head", "title", "noscript", "template", "svg"}


class _Text(HTMLParser):
    """HTML письма -> текст. Ничего не загружается и не выполняется: теги с кодом и стилями выбрасываются целиком."""

    BREAKS = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "table", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in SKIP_TAGS:
            self._skip += 1
        elif tag in self.BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIP_TAGS and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_text(markup: str) -> str:
    parser = _Text()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # битая разметка: лучше без текста, чем с сырым HTML
        return ""
    return "".join(parser.parts)


def _decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)) if data else b""


def _charset(part: dict[str, Any]) -> str:
    for header in part.get("headers", []) or []:
        if header.get("name", "").lower() == "content-type":
            found = re.search(r"charset=\"?([\w-]+)", header.get("value", ""), re.IGNORECASE)
            if found:
                return found[1]
    return "utf-8"


def _text_of(raw: bytes, charset: str) -> str:
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def parse_payload(payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """(текст, вложения). text/plain предпочтительнее; HTML — только как текст."""
    plain: list[str] = []
    markup: list[str] = []
    files: list[dict[str, Any]] = []

    def walk(part: dict[str, Any], depth: int = 0) -> None:
        if depth > 8:
            return
        mime = str(part.get("mimeType", "")).lower()
        body = part.get("body", {}) or {}
        name = str(part.get("filename", "") or "")
        if name or body.get("attachmentId"):
            files.append({"name": clean(name, 120) or "без имени", "type": mime, "size": int(body.get("size", 0) or 0),
                          "attachment_id": str(body.get("attachmentId", ""))})
            return
        if mime == "text/plain" and body.get("data"):
            plain.append(_text_of(_decode(body["data"]), _charset(part)))
        elif mime == "text/html" and body.get("data"):
            markup.append(_text_of(_decode(body["data"]), _charset(part)))
        for child in part.get("parts", []) or []:
            walk(child, depth + 1)

    walk(payload or {})
    text = "\n".join(plain) if plain else "\n".join(html_text(m) for m in markup)
    return text, files


def _headers(payload: dict[str, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    for header in (payload or {}).get("headers", []) or []:
        name = str(header.get("name", ""))
        for wanted in (*HEADERS, "Message-ID", "References", "In-Reply-To"):
            if name.lower() == wanted.lower():
                found[wanted] = str(header.get("value", ""))
    return found


def summary(message: dict[str, Any]) -> dict[str, Any]:
    headers = _headers(message.get("payload", {}))
    labels = message.get("labelIds", []) or []
    return {"id": str(message.get("id", "")), "thread_id": str(message.get("threadId", "")),
            "from": clean(headers.get("From"), 200), "to": clean(headers.get("To"), 300),
            "subject": clean(headers.get("Subject"), 200), "date": clean(headers.get("Date"), 60),
            "unread": "UNREAD" in labels, "snippet": clean(message.get("snippet"), SNIPPET)}


def addresses(raw: Any) -> list[str]:
    """Адреса из строки или списка: только сами адреса, без имён; неверный адрес — отказ."""
    values = raw if isinstance(raw, list) else [raw] if raw else []
    found: list[str] = []
    for _, address in getaddresses([str(v) for v in values]):
        address = address.strip()
        if not address:
            continue
        if not ADDRESS.match(address):
            raise ToolError(f"Неверный адрес почты: {clean(address, 80)}")
        if address.lower() not in [a.lower() for a in found]:
            found.append(address)
    return found


class Gmail:
    def __init__(self, api: GoogleApi) -> None:
        self._api = api

    # ---------- чтение ----------

    def search(self, query: str = "", max_results: int = 5, page_token: str = "") -> dict[str, Any]:
        limit = max(1, min(int(max_results or 5), MAX_RESULTS))
        params: dict[str, Any] = {"maxResults": limit, "q": str(query or "")[:300]}
        if page_token:
            params["pageToken"] = str(page_token)[:200]
        found = self._api.json("GET", f"{API}/messages", params=params)
        messages = []
        for item in (found.get("messages") or [])[:limit]:
            message = self._api.json("GET", f"{API}/messages/{item['id']}", params={
                "format": "metadata", "metadataHeaders": list(HEADERS)})
            messages.append(summary(message))
        return {"messages": messages, "next_page": str(found.get("nextPageToken", "")),
                "estimate": int(found.get("resultSizeEstimate", 0) or 0)}

    def unread(self, max_results: int = 5) -> dict[str, Any]:
        return self.search("is:unread in:inbox", max_results)

    def message(self, message_id: str) -> dict[str, Any]:
        message = self._api.json("GET", f"{API}/messages/{_id(message_id)}", params={"format": "full"})
        text, files = parse_payload(message.get("payload", {}))
        return {**summary(message), "text": block(text, BODY_CHARS), "attachments": files}

    def thread(self, thread_id: str) -> dict[str, Any]:
        thread = self._api.json("GET", f"{API}/threads/{_id(thread_id)}", params={"format": "full"})
        items, used = [], 0
        messages = thread.get("messages", []) or []
        for message in messages[-THREAD_MESSAGES:]:
            text, files = parse_payload(message.get("payload", {}))
            room = max(500, min(2500, THREAD_CHARS - used))
            text = block(text, room)
            used += len(text)
            items.append({**summary(message), "text": text, "attachments": [f["name"] for f in files]})
        return {"thread_id": str(thread.get("id", "")), "total": len(messages), "messages": items}

    def labels(self) -> list[dict[str, str]]:
        found = self._api.json("GET", f"{API}/labels")
        return [{"id": str(l.get("id", "")), "name": clean(l.get("name"), 80), "type": str(l.get("type", ""))}
                for l in (found.get("labels") or [])[:100]]

    def attachment_bytes(self, message_id: str, attachment_id: str) -> tuple[dict[str, Any], bytes]:
        message = self._api.json("GET", f"{API}/messages/{_id(message_id)}", params={"format": "full"})
        _, files = parse_payload(message.get("payload", {}))
        meta = next((f for f in files if f["attachment_id"] == attachment_id), None)
        if meta is None:
            raise ToolError("Такого вложения в письме нет.")
        if meta["size"] > ATTACHMENT_MAX:
            raise ToolError("Вложение слишком большое (больше 5 МБ).")
        raw = self._api.json("GET", f"{API}/messages/{_id(message_id)}/attachments/{_id(attachment_id, 2000)}",
                             max_bytes=ATTACHMENT_MAX * 2)
        data = _decode(str(raw.get("data", "")))
        if len(data) > ATTACHMENT_MAX:
            raise ToolError("Вложение слишком большое (больше 5 МБ).")
        return meta, data

    # ---------- черновики и отправка ----------

    def _mime(self, to: Any, subject: str, body: str, cc: Any = None, bcc: Any = None,
              reply_to: str = "") -> tuple[EmailMessage, str]:
        to_list, cc_list, bcc_list = addresses(to), addresses(cc), addresses(bcc)
        if not to_list:
            raise ToolError("Нужен хотя бы один получатель (to).")
        if len(to_list) + len(cc_list) + len(bcc_list) > MAX_RECIPIENTS:
            raise ToolError(f"Больше {MAX_RECIPIENTS} получателей: массовые рассылки Джарвис не делает.")
        body = str(body or "")
        if len(body) > MAX_BODY:
            raise ToolError("Текст письма слишком длинный.")
        mail = EmailMessage()
        mail["To"] = ", ".join(to_list)
        if cc_list:
            mail["Cc"] = ", ".join(cc_list)
        if bcc_list:
            mail["Bcc"] = ", ".join(bcc_list)
        mail["Subject"] = clean(subject, 250)
        mail["Message-ID"] = make_msgid(domain="jarvis.local")
        thread = ""
        if reply_to:
            original = self._api.json("GET", f"{API}/messages/{_id(reply_to)}", params={
                "format": "metadata", "metadataHeaders": ["Message-ID", "References", "Subject"]})
            headers = _headers(original.get("payload", {}))
            if headers.get("Message-ID"):
                mail["In-Reply-To"] = headers["Message-ID"]
                mail["References"] = (headers.get("References", "") + " " + headers["Message-ID"]).strip()
            thread = str(original.get("threadId", ""))
        mail.set_content(body)
        return mail, thread

    def create_draft(self, to: Any, subject: str, body: str, cc: Any = None, bcc: Any = None,
                     reply_to: str = "") -> dict[str, Any]:
        mail, thread = self._mime(to, subject, body, cc, bcc, reply_to)
        message: dict[str, Any] = {"raw": base64.urlsafe_b64encode(mail.as_bytes()).decode()}
        if thread:
            message["threadId"] = thread
        draft = self._api.json("POST", f"{API}/drafts", json_body={"message": message})
        return {"draft_id": str(draft.get("id", "")), "status": "черновик создан, письмо НЕ отправлено"}

    def update_draft(self, draft_id: str, to: Any, subject: str, body: str, cc: Any = None, bcc: Any = None,
                     reply_to: str = "") -> dict[str, Any]:
        mail, thread = self._mime(to, subject, body, cc, bcc, reply_to)
        message: dict[str, Any] = {"raw": base64.urlsafe_b64encode(mail.as_bytes()).decode()}
        if thread:
            message["threadId"] = thread
        draft = self._api.json("PUT", f"{API}/drafts/{_id(draft_id)}", json_body={"message": message})
        return {"draft_id": str(draft.get("id", "")), "status": "черновик изменён, письмо НЕ отправлено"}

    def draft(self, draft_id: str) -> dict[str, Any]:
        """Черновик целиком, как он сейчас лежит в Gmail: получатели, тема, точный текст, вложения."""
        found = self._api.json("GET", f"{API}/drafts/{_id(draft_id)}", params={"format": "full"})
        message = found.get("message", {}) or {}
        payload = message.get("payload", {}) or {}
        headers = {k.lower(): v for k, v in _headers(payload).items()}
        for header in payload.get("headers", []) or []:  # Bcc виден только в черновике
            if str(header.get("name", "")).lower() == "bcc":
                headers["bcc"] = str(header.get("value", ""))
        text, files = parse_payload(payload)
        view = {"draft_id": str(found.get("id", draft_id)), "to": clean(headers.get("to"), 500),
                "cc": clean(headers.get("cc"), 500), "bcc": clean(headers.get("bcc"), 500),
                "subject": clean(headers.get("subject"), 250), "text": block(text, MAX_BODY),
                "attachments": [f"{f['name']} ({f['size']} Б)" for f in files],
                "thread_id": str(message.get("threadId", ""))}
        view["digest"] = hashlib.sha256(repr(sorted(view.items())).encode()).hexdigest()[:32]
        return view

    def send_draft(self, draft_id: str, digest: str) -> dict[str, Any]:
        """Отправляет ровно тот черновик, что был на кнопке: изменился — отказ. Таймаут — не повтор, а проверка."""
        current = self.draft(draft_id)
        if current["digest"] != digest:
            raise ToolError("Черновик изменился после показа кнопки: письмо НЕ отправлено. Попросите ещё раз — "
                            "кнопка покажет новый текст.")
        count = len(addresses(current["to"])) + len(addresses(current["cc"])) + len(addresses(current["bcc"]))
        if count > MAX_RECIPIENTS:
            raise ToolError(f"Больше {MAX_RECIPIENTS} получателей: массовые рассылки Джарвис не делает.")
        try:
            sent = self._api.json("POST", f"{API}/drafts/send", json_body={"id": _id(draft_id)}, timeout=30)
        except UnknownOutcome:
            raise UnknownOutcome(self._after_timeout(draft_id)) from None
        return {"status": "отправлено", "message_id": str(sent.get("id", "")), "thread_id": str(sent.get("threadId", ""))}

    def _after_timeout(self, draft_id: str) -> str:
        """Проверка без повтора: отправленный черновик из Gmail исчезает."""
        try:
            self._api.json("GET", f"{API}/drafts/{_id(draft_id)}", params={"format": "minimal"})
        except ServiceError as exc:
            if exc.kind == "gone":
                return ("Gmail не ответил вовремя, но черновика больше нет — письмо, скорее всего, отправлено. "
                        "Проверьте папку «Отправленные».")
            return "Gmail не ответил вовремя: отправлено ли письмо, неизвестно. Проверьте папку «Отправленные»."
        except ToolError:
            return "Gmail не ответил вовремя: отправлено ли письмо, неизвестно. Проверьте папку «Отправленные»."
        return ("Gmail не ответил вовремя, а черновик на месте — письмо, скорее всего, НЕ отправлено. Проверьте папку "
                "«Отправленные», прежде чем просить снова.")

    def set_state(self, message_id: str, action: str) -> dict[str, Any]:
        changes = {"read": {"removeLabelIds": ["UNREAD"]}, "unread": {"addLabelIds": ["UNREAD"]},
                   "archive": {"removeLabelIds": ["INBOX"]}, "unarchive": {"addLabelIds": ["INBOX"]}}
        if action not in changes:
            raise ToolError("action — read, unread, archive или unarchive. Удаление писем Джарвис не делает.")
        self._api.json("POST", f"{API}/messages/{_id(message_id)}/modify", json_body=changes[action])
        return {"status": "готово", "action": action}


def _id(value: Any, limit: int = 200) -> str:
    """id Gmail — только буквы, цифры, «-» и «_»: в адрес запроса не попадёт ничего лишнего."""
    value = str(value or "").strip()
    if not value or len(value) > limit or not re.fullmatch(r"[A-Za-z0-9_\-]+", value):
        raise ToolError("Неверный идентификатор Gmail.")
    return value
