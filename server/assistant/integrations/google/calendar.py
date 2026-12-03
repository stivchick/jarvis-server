"""Google Календарь: календари, события на день/неделю, свободное время, создание, изменение и отмена события.

Время — местное время ПК, если не сказано иное. События на весь день — даты без времени. Повторяющиеся: отдельное
появление (экземпляр) можно изменить или отменить; серию целиком — нет (первая версия честно отказывает). Гостей Джарвис
сам не добавляет: только адреса из просьбы, а кнопка предупреждает, что Google пришлёт им приглашения."""

import re
from datetime import date, datetime, time as dtime, timedelta
from typing import Any
from urllib.parse import quote

from assistant.errors import ToolError
from assistant.integrations.google.client import GoogleApi, block, clean
from assistant.integrations.google.gmail import addresses

API = "https://www.googleapis.com/calendar/v3"
MAX_EVENTS = 25
MAX_DAYS = 31
MAX_GUESTS = 20
DESCRIPTION = 1500


def local_zone():
    return datetime.now().astimezone().tzinfo


def _cal(calendar_id: str) -> str:
    value = str(calendar_id or "primary").strip()
    if len(value) > 200 or any(c in value for c in "/?#\\") or not value.isprintable():
        raise ToolError("Неверный календарь.")
    return quote(value, safe="@.")


def _event_id(value: Any) -> str:
    value = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{3,1024}", value):
        raise ToolError("Неверный идентификатор события.")
    return value


def parse_moment(value: str, end: bool = False) -> tuple[datetime | date, bool]:
    """«ГГГГ-ММ-ДД» — весь день, «ГГГГ-ММ-ДДTЧЧ:ММ» — местное время ПК (или со смещением)."""
    value = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value), True
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ToolError("Время — в виде ГГГГ-ММ-ДДTЧЧ:ММ, день — ГГГГ-ММ-ДД.") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=local_zone())
    return moment, False


def window(day: str = "", start: str = "", end: str = "", now: datetime | None = None) -> tuple[datetime, datetime]:
    """Промежуток: today, tomorrow, week (7 дней с сегодня) или start/end датами."""
    now = now or datetime.now().astimezone()
    midnight = datetime.combine(now.date(), dtime(), now.tzinfo)
    if day == "tomorrow":
        return midnight + timedelta(days=1), midnight + timedelta(days=2)
    if day == "week":
        return midnight, midnight + timedelta(days=7)
    if start:
        first, whole = parse_moment(start)
        first_at = datetime.combine(first, dtime(), now.tzinfo) if whole else first
        if end:
            last, whole_end = parse_moment(end)
            last_at = datetime.combine(last, dtime(), now.tzinfo) + timedelta(days=1) if whole_end else last
        else:
            last_at = first_at + timedelta(days=1)
        if last_at <= first_at:
            raise ToolError("Конец промежутка раньше начала.")
        if last_at - first_at > timedelta(days=MAX_DAYS):
            raise ToolError(f"Промежуток не длиннее {MAX_DAYS} дней.")
        return first_at, last_at
    return midnight, midnight + timedelta(days=1)


def _when(point: dict[str, Any]) -> tuple[str, bool]:
    if "date" in point:
        return str(point["date"]), True
    raw = str(point.get("dateTime", ""))
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(local_zone()).strftime(
            "%Y-%m-%d %H:%M"), False
    except ValueError:
        return clean(raw, 40), False


def event_view(event: dict[str, Any], calendar: str = "") -> dict[str, Any]:
    start, all_day = _when(event.get("start", {}) or {})
    end, _ = _when(event.get("end", {}) or {})
    guests = event.get("attendees", []) or []
    return {"id": str(event.get("id", "")), "title": clean(event.get("summary"), 200) or "(без названия)",
            "start": start, "end": end, "all_day": all_day, "location": clean(event.get("location"), 200),
            "calendar": calendar, "status": str(event.get("status", "")),
            "recurring": bool(event.get("recurringEventId") or event.get("recurrence")),
            "series": bool(event.get("recurrence")),
            "guests": [clean(g.get("email"), 120) for g in guests[:MAX_GUESTS]],
            "organizer": clean((event.get("organizer") or {}).get("email"), 120)}


def _point(value: datetime | date, whole: bool) -> dict[str, str]:
    if whole:
        return {"date": value.isoformat()}  # type: ignore[union-attr]
    return {"dateTime": value.isoformat(timespec="seconds")}  # type: ignore[union-attr]


def event_body(summary: str = "", start: str = "", end: str = "", location: str = "", description: str = "",
               guests: Any = None, partial: bool = False) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if summary or not partial:
        title = clean(summary, 200)
        if not title:
            raise ToolError("Нужно название события.")
        body["summary"] = title
    if start or end or not partial:
        if not start:
            raise ToolError("Нужно начало события (start).")
        first, whole = parse_moment(start)
        if end:
            last, whole_end = parse_moment(end)
            if whole != whole_end:
                raise ToolError("Начало и конец — оба даты (весь день) или оба со временем.")
        else:
            last = first + timedelta(days=1) if whole else first + timedelta(hours=1)  # type: ignore[operator]
        if whole and last == first:
            last = first + timedelta(days=1)  # type: ignore[operator]
        if last <= first:  # type: ignore[operator]
            raise ToolError("Конец события раньше начала.")
        if last - first > timedelta(days=14):  # type: ignore[operator]
            raise ToolError("Событие длиннее 14 дней: проверьте даты.")
        body["start"], body["end"] = _point(first, whole), _point(last, whole)
    if location:
        body["location"] = clean(location, 300)
    if description:
        body["description"] = block(description, DESCRIPTION)
    if guests:
        found = addresses(guests)
        if len(found) > MAX_GUESTS:
            raise ToolError(f"Гостей больше {MAX_GUESTS}.")
        body["attendees"] = [{"email": address} for address in found]
    return body


class Calendar:
    def __init__(self, api: GoogleApi) -> None:
        self._api = api

    def calendars(self) -> list[dict[str, Any]]:
        found = self._api.json("GET", f"{API}/users/me/calendarList", params={"maxResults": 50})
        return [{"id": clean(c.get("id"), 200), "title": clean(c.get("summary"), 120), "primary": bool(c.get("primary")),
                 "access": str(c.get("accessRole", "")), "tz": str(c.get("timeZone", ""))}
                for c in found.get("items", []) or []]

    def events(self, day: str = "today", start: str = "", end: str = "", query: str = "",
               calendar_id: str = "primary", max_results: int = 15) -> dict[str, Any]:
        first, last = window(day, start, end)
        params: dict[str, Any] = {"timeMin": first.isoformat(), "timeMax": last.isoformat(), "singleEvents": "true",
                                  "orderBy": "startTime", "maxResults": max(1, min(int(max_results or 15), MAX_EVENTS))}
        if query:
            params["q"] = str(query)[:200]
        found = self._api.json("GET", f"{API}/calendars/{_cal(calendar_id)}/events", params=params)
        events = [event_view(e, calendar_id) for e in found.get("items", []) or [] if e.get("status") != "cancelled"]
        return {"from": first.strftime("%Y-%m-%d %H:%M"), "to": last.strftime("%Y-%m-%d %H:%M"), "events": events,
                "more": bool(found.get("nextPageToken"))}

    def event(self, event_id: str, calendar_id: str = "primary") -> dict[str, Any]:
        event = self._raw(event_id, calendar_id)
        view = event_view(event, calendar_id)
        view["description"] = block(event.get("description"), DESCRIPTION)
        return view

    def _raw(self, event_id: str, calendar_id: str) -> dict[str, Any]:
        return self._api.json("GET", f"{API}/calendars/{_cal(calendar_id)}/events/{_event_id(event_id)}")

    def busy(self, start: str = "", end: str = "", day: str = "today") -> dict[str, Any]:
        first, last = window(day, start, end)
        found = self._api.json("POST", f"{API}/freeBusy", json_body={
            "timeMin": first.isoformat(), "timeMax": last.isoformat(), "items": [{"id": "primary"}]})
        intervals = (found.get("calendars", {}).get("primary", {}) or {}).get("busy", []) or []
        busy = [f"{_when({'dateTime': b.get('start', '')})[0]} – {_when({'dateTime': b.get('end', '')})[0]}"
                for b in intervals[:50]]
        return {"from": first.strftime("%Y-%m-%d %H:%M"), "to": last.strftime("%Y-%m-%d %H:%M"), "busy": busy}

    def conflicts(self, body: dict[str, Any], skip: str = "") -> list[str]:
        """События, пересекающиеся с новым временем (для кнопки): только названия и время."""
        start, end = body.get("start", {}), body.get("end", {})
        if "dateTime" not in start:
            return []
        found = self._api.json("GET", f"{API}/calendars/primary/events", params={
            "timeMin": start["dateTime"], "timeMax": end["dateTime"], "singleEvents": "true", "maxResults": 10})
        return [f"{v['title']} ({v['start']}–{v['end'][-5:]})" for v in
                (event_view(e) for e in found.get("items", []) or [])
                if v["id"] != skip and not v["all_day"] and v["status"] != "cancelled"]

    def create(self, body: dict[str, Any], calendar_id: str = "primary") -> dict[str, Any]:
        updates = "all" if body.get("attendees") else "none"
        event = self._api.json("POST", f"{API}/calendars/{_cal(calendar_id)}/events", json_body=body,
                               params={"sendUpdates": updates})
        return {"status": "событие создано", **event_view(event, calendar_id),
                "invitations": "отправлены" if updates == "all" else "нет гостей"}

    def snapshot(self, event_id: str, calendar_id: str) -> dict[str, Any]:
        """Событие на момент показа кнопки: etag для защиты от чужих изменений; серию целиком не трогаем."""
        event = self._raw(event_id, calendar_id)
        if event.get("recurrence"):
            raise ToolError("Это повторяющаяся серия целиком. Изменять или отменять всю серию Джарвис пока не умеет — "
                            "можно одно конкретное появление (его id — из списка событий за нужный день).")
        return {"etag": str(event.get("etag", "")), "view": event_view(event, calendar_id),
                "guests": bool(event.get("attendees"))}

    def update(self, event_id: str, body: dict[str, Any], etag: str, calendar_id: str = "primary",
               guests: bool = False) -> dict[str, Any]:
        updates = "all" if guests or body.get("attendees") else "none"
        event = self._api.json("PATCH", f"{API}/calendars/{_cal(calendar_id)}/events/{_event_id(event_id)}",
                               json_body=body, params={"sendUpdates": updates}, headers={"If-Match": etag})
        return {"status": "событие изменено", **event_view(event, calendar_id)}

    def cancel(self, event_id: str, etag: str, calendar_id: str = "primary", guests: bool = False) -> dict[str, Any]:
        self._api.call("DELETE", f"{API}/calendars/{_cal(calendar_id)}/events/{_event_id(event_id)}",
                       params={"sendUpdates": "all" if guests else "none"}, headers={"If-Match": etag})
        return {"status": "событие отменено", "id": event_id}
