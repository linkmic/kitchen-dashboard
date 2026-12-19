"""Sample data for sources that have no credentials yet (DEMO=1). Clearly flagged on the page."""
import math
from datetime import datetime, timedelta

from . import tibber
from ..config import TZ
from ..cars import DEMO_DETAILS


DEMO_HEAT: dict = {}   # entity -> HA-like state, changed by the heating page in demo mode


def demo_heating() -> list[dict]:
    """Sample heating units shaped like Home Assistant's climate entities (Sensibo, Mill)."""
    from .. import heating
    if DEMO_HEAT:
        return heating.read(DEMO_HEAT)
    pump = {"hvac_modes": ["off", "heat", "cool", "auto", "dry", "fan_only"], "fan_modes": ["quiet", "low", "medium", "medium_high", "high", "auto", "strong"],
            "min_temp": 10, "max_temp": 30, "target_temp_step": 1}
    mill = {"hvac_modes": ["heat", "off"], "min_temp": 5, "max_temp": 35, "target_temp_step": 0.5}
    pumps = [("heat", {**pump, "temperature": 22, "current_temperature": 21.4, "fan_mode": "auto", "hvac_action": "heating"}),
             ("heat", {**pump, "temperature": 20, "current_temperature": 19.1, "fan_mode": "quiet", "hvac_action": "heating"})]
    mills = [("heat", {**mill, "temperature": 21, "current_temperature": 20.5, "hvac_action": "idle"}),
             ("off", {**mill, "temperature": 19, "current_temperature": 18.2, "hvac_action": "off"}),
             ("heat", {**mill, "temperature": 21.5, "current_temperature": 21.0, "hvac_action": "heating"})]
    tibber = [(22.0, 19.0, 21.6, "on"), (21.0, 21.0, 20.4, "on"), (20.0, 20.0, 19.8, "off")]
    for u in heating.units():
        if u["parts"]:   # a Mill heater with Tibber's entities
            comfort, setpoint, current, power = tibber.pop(0) if tibber else (21.0, 21.0, 20.0, "on")
            if u["entity"]:
                DEMO_HEAT[u["entity"]] = {"state": "heat" if power == "on" else "off", "attributes": {**mill}}
            values = {"comfort": (str(comfort), {"min": 5, "max": 35, "step": 0.5}), "setpoint": (str(setpoint), {}),
                      "current": (str(current), {}), "power": (power, {})}
            for k, e in u["parts"].items():
                DEMO_HEAT[e] = {"state": values[k][0], "attributes": values[k][1]}
        elif u["entity"]:   # heat pumps (Sensibo), or Mill heaters without Tibber
            st, a = (pumps if "pumpe" in u["label"].lower() else mills).pop(0) if (pumps if "pumpe" in u["label"].lower() else mills) else ("heat", dict(mill))
            DEMO_HEAT[u["entity"]] = {"state": st, "attributes": a}
    return heating.read(DEMO_HEAT)


def home() -> dict:
    from .homeassistant import add_energy_balance
    return add_energy_balance({
        "outdoor": 2.8, "outdoor_label": "Veranda", "outdoor_at": (datetime.now(TZ) - timedelta(minutes=4)).strftime("%H:%M"), "outdoor_humidity": 88,
        "rooms": [{"label": "Stue", "temp": 21.4, "co2": 640, "humidity": 41},
                  {"label": "Soverom", "temp": 18.9, "co2": 820, "humidity": 45},
                  {"label": "Kontor", "temp": 20.6, "co2": 1180, "humidity": 38}],
        "climate": [{"label": "Varmepumpe", "mode": "Varme", "target": 21, "current": 21.2}],
        "heating": demo_heating(),
        "grid": {"import_kw": 0.0, "export_kw": 0.8, "import_today": 6.4, "export_today": 4.1, "cost_today": 17, "reward_today": 3.2,
                 "peak_hour": 6.2, "peak_hour_at": datetime.now(TZ).replace(day=3, hour=17, minute=0, second=0, microsecond=0).isoformat()},
        "solar": {"kw": 2.6, "today": 9.3},
        "alarm": {"state": "disarmed", "text": "Av", "armed": False, "triggered": False},
        "cars": [{"label": "Tesla", "id": "tesla", "battery": 52, "range": 241, "charging": False, "plugged": False,
                  "capacity_kwh": 75, "charge_kw": 7, "target": 80, "details": DEMO_DETAILS["tesla"]},
                 {"label": "EX30", "id": "ex30", "battery": 34, "range": 142, "charging": True, "plugged": True,
                  "capacity_kwh": 64, "charge_kw": 7, "target": 90, "details": DEMO_DETAILS["ex30"]}],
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
           {"FraksjonId": 2, "Tommedatoer": [(d + timedelta(days=1)).isoformat() + "T00:00:00"]},
           {"FraksjonId": 4, "Tommedatoer": [(d + timedelta(days=1)).isoformat() + "T00:00:00"]}]
    # The longest day there is here: all four on one day.
    return {"next": w.shape(cal, {1: "Restavfall", 2: "Papir", 3: "Mat", 4: "Plast"}, d)}


def energy(now: datetime) -> dict:
    """Sample hours for the Strøm page: a December day with a little sun around noon."""
    from .energy import shape_month
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    hours = []
    for h in range(24):
        start = midnight + timedelta(hours=h)
        future = start > now
        use = 1.4 + 1.6 * math.exp(-((h - 18) ** 2) / 6) + 0.9 * math.exp(-((h - 7.5) ** 2) / 2) + (2.5 if h in (1, 2, 3) else 0)
        pv = max(0.0, 3.2 * math.exp(-((h - 12.5) ** 2) / 3.5)) if 9 <= h <= 15 else 0.0
        if h == now.hour:          # the hour so far
            frac = now.minute / 60
            use, pv = use * frac, pv * frac
        own = min(use, pv)
        sold, bought = pv - own, use - own
        hours.append({"hour": f"{h:02d}", "start": start.isoformat(),
                      "bought": None if future else round(bought, 3), "sold": None if future else round(sold, 3),
                      "solar": None if future else round(pv, 3), "own": None if future else round(own, 3),
                      "used": None if future else round(use, 3), "now": h == now.hour, "future": future})
    month_start = midnight.replace(day=1)
    rows = []
    for d in range((midnight - month_start).days + 1):
        for h in range(24):
            t = month_start + timedelta(days=d, hours=h)
            if t >= now - timedelta(hours=1):
                break
            kwh = 1.5 + 1.8 * math.exp(-((h - 18) ** 2) / 6) + (3.5 + (d * 7 % 5) if h == 2 and d % 3 == 0 else 0)
            rows.append({"start": t.timestamp() * 1000, "change": kwh})
    return {"date": midnight.date().isoformat(), "hours": hours, **shape_month({"demo": rows}, ["demo"], now)}
