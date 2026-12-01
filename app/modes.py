"""Which screen to show when, the overnight charging plan, and the short tips for each mode."""
import math
from datetime import datetime, time, timedelta

from .config import CONFIG

MODES = ["morning", "day", "dinner", "evening", "bedtime", "weekend"]
GREETING = {"morning": "God morgen", "day": "", "dinner": "God ettermiddag", "evening": "God kveld",
            "bedtime": "God natt", "weekend": "God helg"}
LABEL = {"morning": "Morgen", "day": "Dag", "dinner": "Middag", "evening": "Kveld",
         "bedtime": "Leggetid", "weekend": "Helg"}


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def _entries(day) -> list[tuple[time, str]]:
    key = "weekend" if day.weekday() >= 5 else "weekdays"
    return sorted((_hm(e["from"]), e["mode"]) for e in CONFIG["schedule"][key])


def current_mode(now: datetime) -> str:
    todays = [m for t, m in _entries(now.date()) if t <= now.time()]
    if todays:
        return todays[-1]
    return _entries(now.date() - timedelta(days=1))[-1][1]


def next_switch(now: datetime) -> datetime:
    for offset in range(0, 3):
        day = now.date() + timedelta(days=offset)
        for t, _ in _entries(day):
            at = datetime.combine(day, t, now.tzinfo)
            if at > now:
                return at
    return now + timedelta(hours=24)


def wake_minutes(mode: str) -> int:
    return int((CONFIG.get("modes", {}).get(mode) or {}).get("wake_minutes", CONFIG["frame"].get("wake_minutes", 10)))


# ---------------------------------------------------------------- charging

def ready_by(now: datetime) -> datetime:
    """The next morning the cars should be charged for."""
    cfg = CONFIG.get("charging", {}).get("ready_by", {})
    for offset in range(0, 3):
        day = now.date() + timedelta(days=offset)
        t = _hm(cfg.get("weekend" if day.weekday() >= 5 else "weekdays", "07:00"))
        at = datetime.combine(day, t, now.tzinfo)
        if at > now + timedelta(hours=1):
            return at
    return now + timedelta(hours=10)


def charge_plans(home: dict | None, prices: dict | None, now: datetime) -> list[dict]:
    """For each car: how many hours it needs to reach its target, and the cheapest run of hours
    for that before it's needed in the morning."""
    if not home:
        return []
    deadline = ready_by(now)
    slots = []
    for h in (prices or {}).get("hours", []):
        start = datetime.fromisoformat(h["start"])
        if start + timedelta(hours=1) > now and start < deadline:
            slots.append({**h, "dt": start})
    plans = []
    for car in home.get("cars", []):
        battery = car.get("battery")
        plan = {"label": car["label"], "battery": battery, "range": car.get("range"),
                "target": car.get("target", 80), "plugged": car.get("plugged"),
                "charging": car.get("charging"), "ready_by": deadline.strftime("%H:%M")}
        if battery is None:
            plans.append({**plan, "status": "unknown"})
            continue
        need_kwh = round(max(0.0, (plan["target"] - battery) / 100 * car.get("capacity_kwh", 60)), 1)
        hours = math.ceil(need_kwh / car.get("charge_kw", 7)) if need_kwh > 0.5 else 0
        plan.update(need_kwh=round(need_kwh), hours=hours)
        if hours == 0:
            plans.append({**plan, "status": "full"})
            continue
        if not slots:
            plans.append({**plan, "status": "no_prices"})
            continue
        n = min(hours, len(slots))
        best = min(range(len(slots) - n + 1), key=lambda i: sum(s["price"] for s in slots[i:i + n]))
        window = slots[best:best + n]
        avg = sum(s["price"] for s in window) / n
        end = window[-1]["dt"] + timedelta(hours=1)
        plan.update(
            status="plan",
            start=window[0]["dt"].strftime("%H:%M"),
            end=end.strftime("%H:%M"),
            starts=[s["start"] for s in window],
            price=round(avg, 2),
            cost=round(need_kwh * avg),
            short=hours > len(slots),         # not enough hours before the deadline
            unplugged=plan["plugged"] is False,
        )
        plans.append(plan)
    return plans


# ---------------------------------------------------------------- tips

def _tip(text, level="info"):
    return {"text": text, "level": level}


def _rain_soon(hours, n):
    for h in (hours or [])[:n]:
        if h["precip"] >= 0.3:
            return h["time"]
    return None


def tips(mode: str, s: dict, plans: list[dict], now: datetime) -> list[dict]:
    w, home, p, t = s.get("weather"), s.get("home"), s.get("prices"), s.get("tunnel")
    out = []

    # The tunnel matters in every mode when it's closed or under convoy.
    if t and t.get("status") == "closed":
        out.append(_tip(f"Oslofjordtunnelen er stengt {t.get('detail', '')}".strip(), "alert"))
    elif t and t.get("status") == "convoy":
        out.append(_tip("Kolonnekjøring i Oslofjordtunnelen", "warn"))

    if home and home.get("alarm", {}).get("triggered"):
        out.append(_tip("Alarmen er utløst!", "alert"))

    if mode == "morning":
        rain = _rain_soon(w and w["hours"], 4)
        if rain:
            out.append(_tip(f"Regn fra kl. {rain} – ta med paraply", "warn"))
        if w and min((h["temp"] for h in w["hours"][:4]), default=5) <= 0:
            out.append(_tip("Minusgrader – sjekk frontruta og glatte veier", "warn"))
        for row in s.get("buses") or []:
            first = (row.get("departures") or [None])[0]
            if first and first["cancelled"]:
                out.append(_tip(f"{first['line']} kl. {first['time']} er innstilt", "alert"))
            elif first and first["late"] >= 3:
                out.append(_tip(f"{first['line']} er {first['late']} min forsinket", "warn"))
        for car in (home or {}).get("cars", []):
            if car.get("battery") is not None and car["battery"] < 20:
                out.append(_tip(f"{car['label']} har bare {car['battery']} % – lad før langtur", "warn"))

    elif mode in ("day", "weekend"):
        if p and p.get("level") in ("CHEAP", "VERY_CHEAP"):
            out.append(_tip("Billig strøm nå – fint for vaskemaskin og oppvask"))
        if home and (home.get("solar_kw") or 0) >= 2:
            out.append(_tip(f"Solcellene gir {home['solar_kw']} kW – bruk strømmen nå"))
        if mode == "weekend" and w and w.get("days"):
            d = w["days"][0]
            if d["precip"] < 0.2 and d["max"] >= 15:
                out.append(_tip(f"Fint vær i morgen: tørt og {d['max']}°"))

    elif mode == "dinner":
        if p:
            if p.get("level") in ("EXPENSIVE", "VERY_EXPENSIVE"):
                out.append(_tip(f"Dyr strøm nå. Vent med vask og oppvask til {p['cheapest']['window']}", "warn"))
            elif p.get("level") in ("CHEAP", "VERY_CHEAP"):
                out.append(_tip("Billig strøm nå – start oppvask og vask"))
            else:
                out.append(_tip(f"Billigste strøm framover: {p['cheapest']['window']}"))

    if mode in ("evening", "bedtime"):
        if w and w.get("tomorrow"):
            morning = [h for h in w["tomorrow"] if h["time"] in ("06", "08")]
            if any(h["precip"] >= 0.3 for h in morning):
                out.append(_tip("Regn i morgen tidlig – legg fram paraply", "warn"))
            if any(h["temp"] <= 0 for h in morning):
                out.append(_tip("Minusgrader i morgen tidlig – sett på forvarming av bilen", "warn"))
        if t and t.get("status") == "planned":
            out.append(_tip(f"Oslofjordtunnelen: {t['detail'].lower()}", "warn"))
        for plan in plans:
            if plan.get("status") == "plan" and plan.get("unplugged"):
                out.append(_tip(f"{plan['label']} er ikke koblet til – trenger {plan['hours']} t lading", "alert"))

    if mode == "bedtime" and home:
        if not home.get("alarm", {}).get("armed"):
            out.append(_tip("Alarmen er ikke slått på", "warn"))
        for room in home.get("rooms", []):
            if room.get("co2") and room["co2"] > 1000 and room["label"].lower().startswith("sov"):
                out.append(_tip(f"Luft på {room['label'].lower()} (CO₂ {int(room['co2'])} ppm)", "warn"))

    order = {"alert": 0, "warn": 1, "info": 2}
    return sorted(out, key=lambda x: order[x["level"]])[:4]
