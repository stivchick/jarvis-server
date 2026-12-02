"""Вкладка «Память»: просмотр, поиск, добавление, правка и удаление записей долговременной памяти.

Только по действию пользователя в клиенте, тот же слой, что у инструментов модели (tools/memory.py). Добавленное
здесь — со слов пользователя (источник ui)."""

from fastapi import APIRouter
from pydantic import BaseModel

from assistant.api.deps import Services
from assistant.errors import ApiError, ToolError
from assistant.storage.memory import CATEGORIES, check_category

router = APIRouter()


class MemoryRequest(BaseModel):
    text: str
    category: str = "other"


class MemoryChange(BaseModel):
    text: str | None = None
    category: str | None = None


def _refused(exc: ToolError) -> ApiError:
    return ApiError(400, str(exc))


@router.get("/api/memory")
def listing(services: Services, query: str = "", category: str = ""):
    """Без query — все записи (новые первыми), с query — найденные по смыслу или по словам, лучшие первыми."""
    try:
        category = check_category(category) if category else ""
        if query.strip():
            items = services.memory.search(query[:500], category)
        else:
            items = services.memory.store.all(category)
    except ToolError as exc:
        raise _refused(exc) from exc
    return {"items": items, "categories": CATEGORIES, "total": services.memory.store.count()}


@router.get("/api/memory/{memory_id}")
def one(memory_id: int, services: Services):
    found = services.memory.store.get(memory_id)
    if found is None:
        raise ApiError(404, "Такой записи в памяти нет.")
    return found


@router.post("/api/memory")
def add(body: MemoryRequest, services: Services):
    try:
        result = services.memory.remember(body.text, body.category, source="ui", confidence="ui")
    except ToolError as exc:
        raise _refused(exc) from exc
    return {**result, "item": services.memory.store.get(result["id"])}


@router.put("/api/memory/{memory_id}")
def change(memory_id: int, body: MemoryChange, services: Services):
    if body.text is None and body.category is None:
        raise ApiError(400, "Нечего менять: нужны text или category.")
    try:
        return services.memory.store.update(memory_id, body.text, body.category)
    except ToolError as exc:
        raise ApiError(404 if services.memory.store.get(memory_id) is None else 400, str(exc)) from exc


@router.delete("/api/memory/{memory_id}")
def delete(memory_id: int, services: Services):
    if not services.memory.store.delete([memory_id]):
        raise ApiError(404, "Такой записи в памяти нет.")
    return {"deleted": 1}


@router.delete("/api/memory")
def delete_many(services: Services, category: str = "", confirm: bool = False):
    """Целая категория или вся память — только с confirm=true: клиент спрашивает пользователя до запроса."""
    if not confirm:
        raise ApiError(400, "Массовое удаление нужно подтвердить: confirm=true.")
    try:
        ids = services.memory.store.ids_in(check_category(category) if category else "")
    except ToolError as exc:
        raise _refused(exc) from exc
    return {"deleted": services.memory.store.delete(ids)}
