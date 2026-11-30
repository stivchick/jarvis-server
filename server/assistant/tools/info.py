"""Время и погода (Open-Meteo)."""

import logging
import time
from datetime import datetime
from typing import Any

import httpx2

from assistant.errors import ToolError

log = logging.getLogger(__name__)

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = 15
ATTEMPTS = 2  # запрос только читает, повтор безопасен
DAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
WEATHER_CODES = {
    0: "ясно", 1: "преимущественно ясно", 2: "переменная облачность", 3: "пасмурно", 45: "туман",
    48: "изморозь", 51: "слабая морось", 53: "морось", 55: "сильная морось", 56: "ледяная морось",
    57: "ледяная морось", 61: "небольшой дождь", 63: "дождь", 65: "сильный дождь", 66: "ледяной дождь",
    67: "ледяной дождь", 71: "небольшой снег", 73: "снег", 75: "сильный снег", 77: "снежная крупа",
    80: "ливень", 81: "ливень", 82: "сильный ливень", 85: "снегопад", 86: "сильный снегопад",
    95: "гроза", 96: "гроза с градом", 99: "гроза с градом",
}


def get_time() -> dict[str, str]:
    now = datetime.now().astimezone()
    return {"date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M:%S"),
            "weekday": DAYS[now.weekday()], "utc_offset": now.strftime("%z")}


def _fetch(url: str, params: dict[str, Any]) -> httpx2.Response:
    for attempt in range(1, ATTEMPTS + 1):
        last = attempt == ATTEMPTS
        try:
            response = httpx2.get(url, params=params, timeout=TIMEOUT)
            if response.status_code < 500 or last:
                return response
            problem = f"код {response.status_code}"
        except httpx2.TransportError as exc:
            if last:
                raise
            problem = repr(exc)
        log.warning("Сервис погоды: %s, повтор", problem)
        time.sleep(0.5)
    raise AssertionError("недостижимо")


def _json(url: str, params: dict[str, Any]) -> dict[str, Any]:
    try:
        response = _fetch(url, params)
        data = response.json()
    except (httpx2.HTTPError, ValueError) as exc:
        raise ToolError(f"Сервис погоды недоступен: {exc}") from exc
    if response.status_code != 200:
        raise ToolError(f"Сервис погоды: {data.get('reason', response.status_code)}")
    return data


class WeatherTool:
    def __init__(self, default_city: str = "") -> None:
        self._default_city = default_city

    def get_weather(self, city: str = "", date: str = "") -> dict[str, Any]:
        city = city.strip() or self._default_city
        if not city:
            raise ToolError("Спроси у пользователя город (или пусть задаст DEFAULT_CITY в .env).")
        places = _json(GEOCODING_URL, {"name": city, "count": 1, "language": "ru"}).get("results")
        if not places:
            raise ToolError(f"Город «{city}» не найден. Попробуй название в именительном падеже.")
        place = places[0]
        params = {
            "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max,wind_speed_10m_max",
        }
        if date:
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError as exc:
                raise ToolError("Дата нужна в формате ГГГГ-ММ-ДД.") from exc
            params.update(start_date=date, end_date=date)
        else:
            params.update(forecast_days=3, current="temperature_2m,apparent_temperature,"
                          "relative_humidity_2m,weather_code,wind_speed_10m")
        return _summary(place, _json(FORECAST_URL, params))


def _summary(place: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    daily = data.get("daily", {})
    result: dict[str, Any] = {
        "place": f"{place.get('name')}, {place.get('country', '')}", "units": "°C, км/ч, %", "days": [
            {"date": day, "sky": WEATHER_CODES.get(daily["weather_code"][i]),
             "max": daily["temperature_2m_max"][i], "min": daily["temperature_2m_min"][i],
             "rain_chance": daily["precipitation_probability_max"][i], "wind": daily["wind_speed_10m_max"][i]}
            for i, day in enumerate(daily.get("time", []))]}
    if "current" in data:
        current = data["current"]
        result["now"] = {"temp": current.get("temperature_2m"), "feels_like": current.get("apparent_temperature"),
                         "humidity": current.get("relative_humidity_2m"), "wind": current.get("wind_speed_10m"),
                         "sky": WEATHER_CODES.get(current.get("weather_code"))}
    return result
