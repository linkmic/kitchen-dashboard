"""Sample data for sources that have no credentials yet (DEMO=1). Clearly flagged on the page."""
import math
from datetime import datetime, timedelta

from . import tibber
from ..config import TZ


def home() -> dict:
    from .homeassistant import add_energy_balance
    return add_energy_balance({
        "outdoor": 2.8, "outdoor_label": "Veranda", "outdoor_at": (datetime.now(TZ) - timedelta(minutes=4)).strftime("%H:%M"), "outdoor_humidity": 88,
        "rooms": [{"label": "Stue", "temp": 21.4, "co2": 640, "humidity": 41},
                  {"label": "Soverom", "temp": 18.9, "co2": 820, "humidity": 45},
                  {"label": "Kontor", "temp": 20.6, "co2": 1180, "humidity": 38}],
        "climate": [{"label": "Varmepumpe", "mode": "Varme", "target": 21, "current": 21.2}],
        "grid": {"import_kw": 0.0, "export_kw": 0.8, "import_today": 6.4, "export_today": 4.1, "cost_today": 17, "reward_today": 3.2,
                 "peak_hour": 6.2, "peak_hour_at": datetime.now(TZ).replace(day=3, hour=17, minute=0, second=0, microsecond=0).isoformat()},
        "solar": {"kw": 2.6, "today": 9.3},
        "alarm": {"state": "disarmed", "text": "Av", "armed": False, "triggered": False},
        "cars": [{"label": "Tesla", "battery": 52, "range": 241, "charging": False, "plugged": True,
                  "capacity_kwh": 75, "charge_kw": 7, "target": 80},
                 {"label": "EX30", "battery": 34, "range": 142, "charging": False, "plugged": False,
                  "capacity_kwh": 64, "charge_kw": 7, "target": 90}],
        "locks": [{"label": "Hoveddøra", "state": "locked", "text": "låst"}],
        "media": [{"label": "Bluesound", "state": "playing", "title": "Röyksopp – Eple"},
                  {"label": "Samsung TV", "state": "off", "title": ""},
                  {"label": "TCL TV", "state": "off", "title": ""}],
    })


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


def travel() -> list[dict]:
    return [{"label": "E18 Holmen → Strand", "minutes": 24, "normal": 15, "delay": 9, "name": "Holmen - Sandvika + Sandvika - Strand"}]


def waste(now: datetime) -> dict:
    from . import waste as w
    d = now.date()
    cal = [{"FraksjonId": 1, "Tommedatoer": [(d + timedelta(days=1)).isoformat() + "T00:00:00"]},
           {"FraksjonId": 3, "Tommedatoer": [(d + timedelta(days=1)).isoformat() + "T00:00:00"]},
           {"FraksjonId": 2, "Tommedatoer": [(d + timedelta(days=15)).isoformat() + "T00:00:00"]}]
    return {"next": w.shape(cal, {1: "Restavfall", 2: "Papir", 3: "Mat"}, d)}
