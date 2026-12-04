"""Персональный профиль во вкладке «Память» (server/INTELLIGENCE.md): значения по умолчанию, алиасы, проекты,
быстрые кнопки и предложения по привычкам. Только действия пользователя; модель сюда не ходит.

Быстрая кнопка «программа» и «сайт» выполняется здесь через Agent.execute (права, общий ресурс рабочего стола), без
Gemini — как «Открыть на ПК» у карточки поиска. Остальные виды клиент выполняет сам: фраза уходит обычным сообщением
(сценарий, проект, «сказать»), экраны «Рабочий стол», «Недавние», «Отправить файл на ПК» открываются в клиенте."""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from assistant.api.deps import Services
from assistant.container import Container
from assistant.errors import ApiError, ToolError
from assistant.storage.profile import ALIAS_KINDS, PREFS, PROJECT_FIELDS, QUICK_ACTIONS, VALUE_TITLES
from assistant.tools.profile import ProfileTools

router = APIRouter()


class PrefChange(BaseModel):
    key: str = Field(max_length=40)
    value: str = Field(default="", max_length=300)


class AliasRequest(BaseModel):
    alias: str = Field(max_length=100)
    kind: str = Field(default="app", max_length=20)
    target: str = Field(default="", max_length=400)


class ProjectRequest(BaseModel):
    name: str = Field(max_length=100)
    description: str | None = Field(default=None, max_length=700)
    goal: str | None = Field(default=None, max_length=700)
    stage: str | None = Field(default=None, max_length=700)
    next: str | None = Field(default=None, max_length=700)
    repo: str | None = Field(default=None, max_length=400)
    folders: list[str] | None = None
    files: list[str] | None = None
    notes: str | None = Field(default=None, max_length=700)


class QuickRequest(BaseModel):
    label: str = Field(max_length=60)
    action: str = Field(max_length=20)
    target: str = Field(default="", max_length=400)


class QuickChange(BaseModel):
    label: str | None = Field(default=None, max_length=60)
    target: str | None = Field(default=None, max_length=400)


class QuickOrder(BaseModel):
    ids: list[str] = Field(max_length=50)


def _profile(services: Container) -> ProfileTools:
    if services.profile is None:
        raise ApiError(400, "Профиль недоступен.")
    return services.profile


def _done(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc


@router.get("/api/profile")
def profile(services: Services):
    tools = _profile(services)
    store = tools.store
    prefs = store.prefs()
    return {
        "prefs": [{"key": key, "title": title, "value": prefs.get(key, ""), "options": list(options or []),
                   "titles": {o: VALUE_TITLES.get(o, o) for o in options or []}}
                  for key, (title, options) in PREFS.items()],
        "aliases": store.aliases(), "alias_kinds": ALIAS_KINDS,
        "projects": store.projects(), "project_fields": list(PROJECT_FIELDS),
        "quick": store.quick(), "quick_actions": QUICK_ACTIONS,
        "suggestions": tools.suggestions(),
    }


@router.put("/api/profile/prefs")
def set_pref(body: PrefChange, services: Services):
    return _done(_profile(services).store.set_pref, body.key, body.value)


@router.post("/api/profile/aliases")
def add_alias(body: AliasRequest, services: Services):
    return _done(_profile(services).store.set_alias, body.alias, body.kind, body.target)


@router.post("/api/profile/aliases/delete")
def delete_alias(body: AliasRequest, services: Services):
    return {"ok": _profile(services).store.remove_alias(body.alias)}


@router.post("/api/profile/projects")
def save_project(body: ProjectRequest, services: Services):
    fields = body.model_dump(exclude={"name"})
    return _done(_profile(services).store.save_project, body.name, **fields)


@router.post("/api/profile/projects/delete")
def delete_project(body: ProjectRequest, services: Services):
    return {"ok": _profile(services).store.remove_project(body.name)}


@router.post("/api/profile/quick")
def add_quick(body: QuickRequest, services: Services):
    return _done(_profile(services).store.add_quick, body.label, body.action, body.target)


@router.put("/api/profile/quick/order")
def order_quick(body: QuickOrder, services: Services):
    _profile(services).store.order_quick(body.ids)
    return {"quick": _profile(services).store.quick()}


@router.put("/api/profile/quick/{key}")
def change_quick(key: str, body: QuickChange, services: Services):
    return _done(_profile(services).store.update_quick, key[:16], body.label, body.target)


@router.delete("/api/profile/quick/{key}")
def delete_quick(key: str, services: Services):
    return {"ok": _profile(services).store.remove_quick(key[:16])}


@router.post("/api/profile/quick/{key}/run")
async def run_quick(key: str, services: Services):
    """Кнопка «программа» или «сайт» — тот же инструмент через Agent.execute. Остальное клиент делает сам: ответ
    говорит, что именно (say — отправить фразу сообщением, screen — открыть экран)."""
    found = next((q for q in _profile(services).store.quick() if q["id"] == key), None)
    if found is None:
        raise ApiError(400, "Такой кнопки нет.")
    action, target = found["action"], found["target"]
    phrases = {"scenario": f"Запусти сценарий {target}", "project": f"Продолжим работу над проектом {target}",
               "say": target}
    if action in phrases:
        return {"say": phrases[action]}
    if action in ("send_to_pc", "desktop", "recent"):
        return {"screen": action}
    if services.pc is None:
        raise ApiError(400, "Управление компьютером выключено.")
    tool, args = ("open_app", {"name": target}) if action == "app" else ("open_url", {"url": target})
    try:
        output = await services.agent.execute(tool, args)
    except ToolError as exc:
        raise ApiError(400, str(exc)) from exc
    return {"text": output if isinstance(output, str) else "Готово."}


@router.post("/api/profile/usage/forget")
def forget_usage(services: Services):
    _profile(services).store.forget_usage()
    return {"ok": True}
