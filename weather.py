"""Public UAPI weather, resolved only from administrator configuration."""
from __future__ import annotations

import asyncio
import json
import math
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import urlopen
from .emotion import BEIJING
from .temporal import spoken_clock

WEATHER_URL = "https://uapis.cn/api/v1/misc/weather"
SOURCE = "UAPI"
TTL = 90 * 60


def _json(url, params):
    with urlopen(f"{url}?{urlencode(params)}", timeout=8) as response:
        body = response.read(512_001)
    if len(body) > 512_000:
        raise ValueError("weather response too large")
    data = json.loads(body)
    if not isinstance(data, dict) or data.get("error"):
        raise ValueError("invalid weather response")
    return data


def _city_name(name):
    return name.strip().removesuffix("市").casefold()


def number(value):
    return value if type(value) in {int, float} and math.isfinite(value) else None


def _beijing_time(value):
    if not isinstance(value, str):
        raise ValueError("missing UAPI weather timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(BEIJING) if parsed.tzinfo else parsed.replace(tzinfo=BEIJING)


def decode(payload, settings, now):
    city = payload.get("city")
    province = payload.get("province")
    if not isinstance(city, str) or not city.strip():
        raise ValueError("missing UAPI weather city")
    region = settings.get("region", "").strip()
    if region and (not isinstance(province, str) or region.casefold().removesuffix("省") not in province.casefold()):
        raise ValueError("unexpected UAPI weather province")
    if adcode := settings.get("adcode", "").strip():
        if payload.get("adcode") and str(payload["adcode"]) != adcode:
            raise ValueError("unexpected UAPI weather adcode")
    elif _city_name(settings.get("city", "")) != _city_name(city):
        raise ValueError("unexpected UAPI weather city")
    stamp = _beijing_time(payload.get("report_time"))
    if abs((stamp - now).total_seconds()) > 2 * 3600:
        raise ValueError("stale UAPI weather report")
    temperature = number(payload.get("temperature"))
    if temperature is None:
        raise ValueError("missing UAPI current temperature")
    condition = payload.get("weather")
    condition = condition.strip()[:32] if isinstance(condition, str) else "天气状况未标明"
    rainfall = number(payload.get("precipitation")) or 0
    hourly = payload.get("hourly_forecast")
    future = []
    if isinstance(hourly, list):
        for row in hourly[:48]:
            if not isinstance(row, dict):
                continue
            try:
                hour = _beijing_time(row.get("time"))
            except ValueError:
                continue
            if not 0 <= (hour - now).total_seconds() <= 12 * 3600:
                continue
            probability = number(row.get("pop"))
            if probability is not None and not 0 <= probability <= 100:
                probability = None
            future.append((hour, number(row.get("temperature")), probability, number(row.get("precip")) or 0))
    return {
        "place": f"{province or ''}{city}" if province != city else city,
        "time": stamp.isoformat(), "condition": condition, "source": SOURCE,
        "temperature": temperature, "apparent": number(payload.get("feels_like")),
        "wet_now": "雨" in condition or rainfall >= 0.1, "future": sorted(future, key=lambda row: row[0]),
    }


def _forecast_time(hour, now, *, spoken, include_day=False):
    local_now = now.astimezone(hour.tzinfo)
    tomorrow = hour.date() > local_now.date()
    if not spoken:
        day = ("明天" if tomorrow else "今天") if include_day else ""
        return f"{day}{hour:%H:%M}前后"
    remaining = hour - local_now
    if remaining <= timedelta(minutes=30):
        return "马上"
    if not tomorrow:
        hours = round(remaining / timedelta(hours=1))
        if 1 <= hours <= 3 and abs(remaining - timedelta(hours=hours)) <= timedelta(minutes=10):
            return f"{'一两三'[hours - 1]}小时后"
    return ("明天" if tomorrow else "") + spoken_clock(hour.hour, hour.minute) + "前后"


def alerts(snapshot, now, settings):
    if not snapshot:
        return []
    entries = []
    cohabiting = settings.get("cohabiting_reminders", True)
    spoken = settings.get("spoken_time", True)
    forecast_prefix = "" if cohabiting else "我看天气预报，"
    temp = snapshot["temperature"]
    local = datetime.fromisoformat(snapshot["time"]).tzinfo
    day = now.astimezone(local).date().isoformat()
    future = [row for row in snapshot["future"] if row[0] >= now]
    forecast_rain = next((row for row in future if row[0] - now <= timedelta(hours=6)
                         and row[2] is not None and row[2] >= settings.get("rain_probability", 60)
                         and row[3] >= 0.1), None)
    if settings.get("remind_rain", True):
        if snapshot["wet_now"]:
            where = "外面" if cohabiting else "我看天气那边"
            entries.append((f"{day}:rain", f"{where}正在下雨，出门的话记得带伞呀～"))
        elif forecast_rain:
            hour, _, probability, _ = forecast_rain
            when = _forecast_time(hour, now, spoken=spoken)
            if cohabiting:
                lead = "外面可能马上就要下雨了" if when == "马上" else f"{when}可能会下雨"
                message = f"{lead}（概率{probability:.0f}%），出门记得带把伞呀～"
            else:
                message = f"{forecast_prefix}{when}下雨的概率有{probability:.0f}%，出门记得带把伞呀～"
            entries.append((f"{day}:rain", message))
    if settings.get("remind_cold", True):
        temperatures = [row for row in future if row[1] is not None]
        if temperatures:
            hour, low, _, _ = min(temperatures, key=lambda row: row[1])
            drop = temp - low
            if drop >= settings.get("cold_drop", 6):
                when = _forecast_time(hour, now, spoken=spoken, include_day=True)
                entries.append((f"{day}:cold", f"{forecast_prefix}{when}可能降到{low:.0f}℃，比现在低约{drop:.0f}℃。出门多穿一件呀～"))
    return entries


class Weather:
    def __init__(self, fetch=_json):
        self.fetch = fetch
        self.lock = asyncio.Lock()
        self.cache = {}

    async def get(self, persona, settings):
        if not settings.get("enabled") or not persona:
            return None
        location = tuple(settings.get(key, "").strip() for key in ("city", "region", "adcode"))
        key = (persona, location)
        async with self.lock:
            now = datetime.now(timezone.utc)
            attempted, previous = self.cache.get(key, (float("-inf"), None))
            if time.monotonic() - attempted < TTL:
                if previous and now - _beijing_time(previous["time"]) > timedelta(hours=2):
                    return None
                return previous
            self.cache[key] = (time.monotonic(), None)
            try:
                city, _, adcode = location
                if not city and not adcode:
                    return None
                query = {"adcode": adcode} if adcode else {"city": city}
                payload = await asyncio.to_thread(self.fetch, WEATHER_URL, {
                    **query, "hourly": "true", "lang": "zh",
                })
                snapshot = decode(payload, settings, now)
            except (OSError, ValueError, LookupError, TypeError):
                return None
            self.cache[key] = (time.monotonic(), snapshot)
            return snapshot


def context(snapshot):
    if not snapshot:
        return ""
    return (f"公开天气资料（UAPI，指定用户地区）：{snapshot['place']}，"
            f"{snapshot['condition']}，{snapshot['temperature']:.0f}℃；资料时间 {snapshot['time']}。"
            "这是用户配置地区的天气，不代表当前人格的位置。")
