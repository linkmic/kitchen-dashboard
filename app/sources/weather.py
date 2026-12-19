"""Weather from MET Norway (the data behind Yr). Free, no key; needs a User-Agent."""
from collections import defaultdict
from datetime import datetime, timedelta

import httpx

from ..config import CONFIG, TZ, USER_AGENT
from .httpcache import get_json

FORECAST = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
SUN = "https://api.met.no/weatherapi/sunrise/3.0/sun"

SYMBOL_TEXT = {
    "clearsky": "Klarvær", "fair": "Lettskyet", "partlycloudy": "Delvis skyet", "cloudy": "Skyet",
    "fog": "Tåke", "lightrain": "Lett regn", "rain": "Regn", "heavyrain": "Kraftig regn",
    "lightrainshowers": "Lette regnbyger", "rainshowers": "Regnbyger", "heavyrainshowers": "Kraftige regnbyger",
    "lightsleet": "Lett sludd", "sleet": "Sludd", "heavysleet": "Kraftig sludd",
    "lightsleetshowers": "Sluddbyger", "sleetshowers": "Sluddbyger", "heavysleetshowers": "Sluddbyger",
    "lightsnow": "Lett snø", "snow": "Snø", "heavysnow": "Kraftig snø",
    "lightsnowshowers": "Snøbyger", "snowshowers": "Snøbyger", "heavysnowshowers": "Snøbyger",
}

WIND_DIRS = ["N", "NØ", "Ø", "SØ", "S", "SV", "V", "NV"]


def wind_dir(degrees: float | None) -> str:
    """Where the wind comes from, as N, NØ, Ø … (MET gives degrees, 0 = from the north)."""
    return WIND_DIRS[int(((degrees or 0) + 22.5) % 360 // 45)]


def icon_kind(symbol: str) -> str:
    """Collapse MET's ~40 symbol codes into the handful of icons the frame draws."""
    base = symbol.split("_")[0]
    night = symbol.endswith("_night") or symbol.endswith("_polartwilight")
    if "thunder" in base:
        return "thunder"
    if "snow" in base:
        return "snow"
    if "sleet" in base:
        return "sleet"
    if "rain" in base:
        return "showers" if "showers" in base else "rain"
    if base == "fog":
        return "fog"
    if base == "cloudy":
        return "cloudy"
    if base in ("fair", "partlycloudy"):
        return "partly-night" if night else "partly"
    return "clear-night" if night else "clear"


def describe(symbol: str) -> str:
    base = symbol.split("_")[0].replace("andthunder", "")
    text = SYMBOL_TEXT.get(base, base)
    return text + (" og torden" if "thunder" in symbol else "")


async def fetch(client: httpx.AsyncClient) -> dict:
    loc = CONFIG["location"]
    params = {"lat": round(loc["lat"], 4), "lon": round(loc["lon"], 4)}
    # MET updates the forecast about once an hour; the response's Expires says when to ask again.
    series = (await get_json(client, FORECAST, params, {"User-Agent": USER_AGENT}))["properties"]["timeseries"]
    now = datetime.now(TZ)

    def parse(entry):
        t = datetime.fromisoformat(entry["time"].replace("Z", "+00:00")).astimezone(TZ)
        d = entry["data"]
        nxt = d.get("next_1_hours") or d.get("next_6_hours") or {}
        return t, d["instant"]["details"], nxt

    current = None
    hours = []
    for entry in series:
        t, inst, nxt = parse(entry)
        if t < now - timedelta(minutes=59):
            continue
        symbol = nxt.get("summary", {}).get("symbol_code", "cloudy")
        item = {
            "time": t.strftime("%H"),
            "temp": round(inst["air_temperature"]),
            "precip": nxt.get("details", {}).get("precipitation_amount", 0.0),
            "icon": icon_kind(symbol),
        }
        if current is None:
            current = {
                "temp": round(inst["air_temperature"]),
                "wind": round(inst.get("wind_speed", 0)),
                "wind_dir": wind_dir(inst.get("wind_from_direction")),
                "humidity": inst.get("relative_humidity"),
                "symbol": symbol,
                "icon": icon_kind(symbol),
                "text": describe(symbol),
                "precip_next_hour": item["precip"],
            }
        if "next_1_hours" in entry["data"] and len(hours) < 24:
            hours.append(item)

    # Daily: min/max over the day, symbol from the 12:00 entry, precipitation summed per hour.
    days = defaultdict(lambda: {"temps": [], "precip": 0.0, "symbol": None})
    for entry in series:
        t, inst, nxt = parse(entry)
        key = t.date()
        if key <= now.date():
            continue
        day = days[key]
        day["temps"].append(inst["air_temperature"])
        if "next_1_hours" in entry["data"]:
            day["precip"] += entry["data"]["next_1_hours"]["details"].get("precipitation_amount", 0)
        elif "next_6_hours" in entry["data"] and t.hour in (0, 6, 12, 18):
            day["precip"] += entry["data"]["next_6_hours"]["details"].get("precipitation_amount", 0)
        if "next_6_hours" in entry["data"] and (day["symbol"] is None or t.hour == 12):
            day["symbol"] = entry["data"]["next_6_hours"]["summary"]["symbol_code"]
    weekdays = ["man", "tir", "ons", "tor", "fre", "lør", "søn"]
    daily = []
    for key in sorted(days)[:4]:
        d = days[key]
        if not d["temps"]:
            continue
        daily.append({
            "name": weekdays[key.weekday()],
            "min": round(min(d["temps"])),
            "max": round(max(d["temps"])),
            "precip": round(d["precip"], 1),
            "icon": icon_kind(d["symbol"] or "cloudy"),
        })

    sun = {}
    try:
        # Keyed by date, so it is fetched once a day.
        props = (await get_json(client, SUN, {**params, "date": now.date().isoformat(),
                                              "offset": now.strftime("%z")[:3] + ":" + now.strftime("%z")[3:]},
                                {"User-Agent": USER_AGENT}))["properties"]
        sun = {
            "rise": props.get("sunrise", {}).get("time", "")[11:16],
            "set": props.get("sunset", {}).get("time", "")[11:16],
        }
    except Exception:
        pass

    # The weather page: the next 48 hours, hour by hour, and up to 9 days ahead.
    forecast = []
    for entry in series:
        t, inst, nxt = parse(entry)
        if t < now - timedelta(minutes=59) or "next_1_hours" not in entry["data"]:
            continue
        symbol = nxt.get("summary", {}).get("symbol_code", "cloudy")
        forecast.append({
            "start": t.isoformat(), "hour": t.strftime("%H"), "day": weekdays[t.weekday()],
            "temp": round(inst["air_temperature"], 1),
            "precip": nxt.get("details", {}).get("precipitation_amount", 0.0),
            "wind": round(inst.get("wind_speed", 0)),
            "wind_dir": wind_dir(inst.get("wind_from_direction")),
            "icon": icon_kind(symbol), "text": describe(symbol),
        })
        if len(forecast) == 48:
            break

    week_days = defaultdict(lambda: {"temps": [], "precip": 0.0, "wind": 0.0, "symbols": {}})
    for entry in series:
        t, inst, nxt = parse(entry)
        if t < now - timedelta(minutes=59):
            continue
        day = week_days[t.date()]
        day["temps"].append(inst["air_temperature"])
        day["wind"] = max(day["wind"], inst.get("wind_speed", 0))
        if "next_1_hours" in entry["data"]:
            day["precip"] += entry["data"]["next_1_hours"]["details"].get("precipitation_amount", 0)
        elif "next_6_hours" in entry["data"] and t.hour in (0, 6, 12, 18):
            day["precip"] += entry["data"]["next_6_hours"]["details"].get("precipitation_amount", 0)
        if "next_6_hours" in entry["data"]:
            day["symbols"][t.hour] = entry["data"]["next_6_hours"]["summary"]["symbol_code"]
    week = []
    for key in sorted(week_days)[:9]:
        d = week_days[key]
        # the day's symbol: the 12–18 period if there is one, else the latest of the day so far
        sym = d["symbols"].get(12) or (d["symbols"][max(d["symbols"])] if d["symbols"] else "cloudy")
        week.append({
            "date": key.isoformat(),
            "name": "i dag" if key == now.date() else "i morgen" if key == now.date() + timedelta(days=1)
                    else weekdays[key.weekday()],
            "label": f"{key.day}.{key.month}.",
            "min": round(min(d["temps"])), "max": round(max(d["temps"])),
            "precip": round(d["precip"], 1), "wind": round(d["wind"]),
            "icon": icon_kind(sym), "text": describe(sym),
        })

    tomorrow = now.date() + timedelta(days=1)
    tomorrow_hours = []
    for entry in series:
        t, inst, nxt = parse(entry)
        if t.date() == tomorrow and 5 <= t.hour <= 23 and "next_1_hours" in entry["data"]:
            symbol = nxt.get("summary", {}).get("symbol_code", "cloudy")
            tomorrow_hours.append({"time": t.strftime("%H"), "temp": round(inst["air_temperature"]),
                                   "precip": nxt.get("details", {}).get("precipitation_amount", 0.0),
                                   "icon": icon_kind(symbol)})

    return {"now": current, "hours": hours, "days": daily, "sun": sun, "tomorrow": tomorrow_hours,
            "forecast": forecast, "week": week}
