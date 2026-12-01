"""Sample data for sources that have no credentials yet (DEMO=1). Clearly flagged on the page."""
import math
from datetime import datetime, timedelta

from . import tibber


def home() -> dict:
    return {
        "outdoor": 2.8,
        "rooms": [{"label": "Stue", "temp": 21.4, "co2": 640}, {"label": "Soverom", "temp": 18.9, "co2": 820},
                  {"label": "Kontor", "temp": 20.6, "co2": 1180}],
        "climate": [{"label": "Varmepumpe", "mode": "Varme", "target": 21, "current": 21.2}],
        "solar_kw": 1.2, "solar_today": 3.4, "house_kw": 2.3,
        "alarm": {"state": "disarmed", "text": "Av", "armed": False, "triggered": False},
        "cars": [{"label": "Tesla", "battery": 78, "range": 362, "charging": False},
                 {"label": "EX30", "battery": 34, "range": 142, "charging": True}],
        "media": [{"label": "Bluesound", "state": "playing", "title": "Röyksopp – Eple"},
                  {"label": "Samsung TV", "state": "off", "title": ""},
                  {"label": "TCL TV", "state": "off", "title": ""}],
    }


def prices(now: datetime) -> dict:
    points, start = [], now.replace(hour=0, minute=0, second=0, microsecond=0)
    for h in range(48):
        t = start + timedelta(hours=h)
        base = 0.55 + 0.35 * math.exp(-((h % 24 - 8) ** 2) / 6) + 0.45 * math.exp(-((h % 24 - 18) ** 2) / 5) - 0.25 * math.exp(-((h % 24 - 3) ** 2) / 4)
        level = "VERY_CHEAP" if base < 0.4 else "CHEAP" if base < 0.55 else "EXPENSIVE" if base > 0.95 else "NORMAL"
        points.append({"startsAt": t.isoformat(), "total": base, "level": level})
    current = next(p for p in points if datetime.fromisoformat(p["startsAt"]).hour == now.hour)
    return tibber.shape(points, current, now)


def tunnel() -> dict:
    return {"name": "Oslofjordtunnelen", "status": "planned", "title": "ÅPEN", "detail": "Stengt 22:00–05:30"}
