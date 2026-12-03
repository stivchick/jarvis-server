"""Google Документы: чтение, создание, дописывание в конец и замена фрагмента.

Модель не передаёт произвольный batchUpdate: Джарвис сам собирает один из трёх видов запроса. Изменение идёт с
writeControl.requiredRevisionId — версией документа на момент показа кнопки: если документ успели изменить, Google
отклонит запрос, и чужие правки не затрутся. «Добавь текст» только дописывает: удалить содержимое так нельзя."""

import re
from typing import Any

from assistant.errors import ToolError
from assistant.integrations.google.client import GoogleApi, block, clean

API = "https://docs.googleapis.com/v1/documents"
READ_CHARS = 12000
MAX_INSERT = 20000


def doc_id(value: Any) -> str:
    value = str(value or "").strip()
    found = re.search(r"/document/d/([A-Za-z0-9_\-]+)", value)
    if found:
        value = found[1]
    if not re.fullmatch(r"[A-Za-z0-9_\-]{10,200}", value):
        raise ToolError("Неверный идентификатор документа Google.")
    return value


def _text(elements: list[dict[str, Any]], depth: int = 0) -> list[str]:
    lines: list[str] = []
    for element in elements or []:
        if "paragraph" in element:
            runs = [(r.get("textRun") or {}).get("content", "") for r in element["paragraph"].get("elements", [])]
            lines.append("".join(runs))
        elif "table" in element and depth < 3:
            for row in element["table"].get("tableRows", []):
                cells = [" ".join(_text(c.get("content", []), depth + 1)).strip() for c in row.get("tableCells", [])]
                lines.append(" | ".join(cells) + "\n")
    return lines


def _end(document: dict[str, Any]) -> int:
    content = (document.get("body") or {}).get("content") or [{}]
    return max(1, int(content[-1].get("endIndex", 2)) - 1)


class Docs:
    def __init__(self, api: GoogleApi) -> None:
        self._api = api

    def get(self, document: str) -> dict[str, Any]:
        found = self._api.json("GET", f"{API}/{doc_id(document)}")
        text = block("".join(_text((found.get("body") or {}).get("content", []))), READ_CHARS * 4)
        return {"id": str(found.get("documentId", "")), "title": clean(found.get("title"), 200),
                "revision": str(found.get("revisionId", "")), "text": text[:READ_CHARS],
                "cut": len(text) > READ_CHARS}

    def snapshot(self, document: str) -> dict[str, Any]:
        """Название и версия на момент показа кнопки."""
        found = self._api.json("GET", f"{API}/{doc_id(document)}", params={"fields": "documentId,title,revisionId"})
        return {"title": clean(found.get("title"), 200), "revision": str(found.get("revisionId", ""))}

    def create(self, title: str, text: str = "") -> dict[str, Any]:
        name = clean(title, 200)
        if not name:
            raise ToolError("Нужно название документа.")
        created = self._api.json("POST", API, json_body={"title": name})
        document = str(created.get("documentId", ""))
        if text:
            body = str(text)[:MAX_INSERT]
            self._api.json("POST", f"{API}/{document}:batchUpdate", json_body={
                "requests": [{"insertText": {"location": {"index": 1}, "text": body}}]})
        return {"status": "документ создан (доступ — только у вас)", "id": document, "title": name,
                "link": f"https://docs.google.com/document/d/{document}/edit"}

    def append(self, document: str, text: str, revision: str) -> dict[str, Any]:
        body = str(text or "")
        if not body.strip():
            raise ToolError("Нечего добавлять: текст пустой.")
        if len(body) > MAX_INSERT:
            raise ToolError("Текст слишком длинный для одного добавления.")
        current = self._api.json("GET", f"{API}/{doc_id(document)}")
        end = _end(current)
        self._api.json("POST", f"{API}/{doc_id(document)}:batchUpdate", json_body={
            "requests": [{"insertText": {"location": {"index": end}, "text": "\n" + body}}],
            "writeControl": {"requiredRevisionId": revision}})
        return {"status": "текст добавлен в конец", "id": doc_id(document)}

    def replace(self, document: str, find: str, replace: str, revision: str) -> dict[str, Any]:
        find = str(find or "")
        if len(find.strip()) < 3:
            raise ToolError("Что заменить — не короче 3 знаков: иначе замена заденет лишнее.")
        if len(find) > 500 or len(str(replace or "")) > MAX_INSERT:
            raise ToolError("Слишком длинный фрагмент для замены.")
        done = self._api.json("POST", f"{API}/{doc_id(document)}:batchUpdate", json_body={
            "requests": [{"replaceAllText": {"containsText": {"text": find, "matchCase": True},
                                             "replaceText": str(replace or "")}}],
            "writeControl": {"requiredRevisionId": revision}})
        changed = 0
        for item in done.get("replies", []) or []:
            changed += int((item.get("replaceAllText") or {}).get("occurrencesChanged", 0) or 0)
        return {"status": f"заменено мест: {changed}", "id": doc_id(document), "replaced": changed}
