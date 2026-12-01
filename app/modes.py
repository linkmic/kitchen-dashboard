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


def _ranges(starts: list[datetime]) -> str:
    """[01:00, 02:00, 04:00] -> "01–03, 04–05" """
    out, run = [], []
    for t in sorted(starts):
        if run and t - run[-1] != timedelta(hours=1):
            out.append(run)
            run = []
        run.append(t)
    if run:
        out.append(run)
    return ", ".join(f"{r[0]:%H}–{(r[-1] + timedelta(hours=1)):%H}" for r in out)


def charge_plans(home: dict | None, prices: dict | None, now: datetime) -> list[dict]:
    """Overnight charging advice.

    With one charger (charging.chargers: 1) only one car can charge tonight, so the car that
    needs it most gets the plug: the lowest battery, then the most energy needed. The other cars
    "wait". For the car on the charger we estimate the hours a smart-charging service such as
    Tibber will pick: the cheapest hours before the morning, not necessarily in one run."""
    if not home:
        return []
    cfg = CONFIG.get("charging", {})
    chargers = int(cfg.get("chargers", 1))
    deadline = ready_by(now)
    slots = [{**h, "dt": datetime.fromisoformat(h["start"])} for h in (prices or {}).get("hours", [])]
    slots = [h for h in slots if h["dt"] + timedelta(hours=1) > now and h["dt"] < deadline]

    plans = []
    for car in home.get("cars", []):
        battery = car.get("battery")
        plan = {"label": car["label"], "battery": battery, "range": car.get("range"),
                "target": car.get("target", 80), "plugged": car.get("plugged"),
                "charging": car.get("charging"), "ready_by": deadline.strftime("%H:%M"), "role": None}
        if battery is None:
            plans.append({**plan, "status": "unknown"})
            continue
        need_kwh = round(max(0.0, (plan["target"] - battery) / 100 * car.get("capacity_kwh", 60)), 1)
        hours = math.ceil(need_kwh / car.get("charge_kw", 7)) if need_kwh > 0.5 else 0
        plan.update(need_kwh=round(need_kwh), hours=hours, status="full" if hours == 0 else "needs")
        plans.append(plan)

    needy = sorted((p for p in plans if p["status"] == "needs"),
                   key=lambda p: (p["battery"], -p["need_kwh"]))
    picked = needy[:chargers]
    for p in needy[chargers:]:
        p.update(role="wait", status="wait")

    plugged_names = [p["label"] for p in plans if p.get("plugged")]
    for p in picked:
        p["role"] = "pick"
        others_plugged = [n for n in plugged_names if n != p["label"]]
        p["unplugged"] = p["plugged"] is False
        p["swap_from"] = others_plugged[0] if (p["plugged"] is not True and others_plugged and chargers == 1) else None
        if not slots:
            p["status"] = "no_prices"
            continue
        n = min(p["hours"], len(slots))
        chosen = sorted(sorted(slots, key=lambda h: h["price"])[:n], key=lambda h: h["dt"])
        avg = sum(h["price"] for h in chosen) / n
        p.update(
            status="plan",
            when=_ranges([h["dt"] for h in chosen]),
            starts=[h["start"] for h in chosen],
            price=round(avg, 2),
            cost=round(p["need_kwh"] * avg),
            short=p["hours"] > len(slots),     # not enough hours before the morning
        )

    order = {"pick": 0, None: 1, "wait": 2}
    return sorted(plans, key=lambda p: order[p["role"]])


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
        measured = (home or {}).get("outdoor")
        if (w and min((h["temp"] for h in w["hours"][:4]), default=5) <= 0) or (measured is not None and measured <= 0.5):
            out.append(_tip("Minusgrader – sjekk frontruta og glatte veier", "warn"))
        for row in s.get("buses") or []:
            first = (row.get("departures") or [None])[0]
            if first and first["cancelled"]:
                out.append(_tip(f"{first['line']} kl. {first['time']} er innstilt", "alert"))
            elif first and first["late"] >= 5:
                out.append(_tip(f"{first['line']} er {first['late']} min forsinket", "warn"))
        for car in (home or {}).get("cars", []):
            if car.get("battery") is not None and car["battery"] < 20:
                out.append(_tip(f"{car['label']} har bare {car['battery']} % – lad før langtur", "warn"))

    elif mode in ("day", "weekend"):
        if p and p.get("level") in ("CHEAP", "VERY_CHEAP"):
            out.append(_tip("Billig strøm nå – fint for vaskemaskin og oppvask"))
        export = ((home or {}).get("grid") or {}).get("export_kw") or 0
        if export >= 1:
            out.append(_tip(f"Solcellene gir {export:.1f} kW overskudd – fint for vaskemaskin og oppvask".replace(".", ",")))
        if mode == "weekend" and w and w.get("days"):
            d = w["days"][0]
            if d["precip"] < 0.2 and d["max"] >= 15:
                out.append(_tip(f"Fint vær i morgen: tørt og {d['max']}°"))

    elif mode == "dinner":
        if p:
            if p.get("level") in ("EXPENSIVE", "VERY_EXPENSIVE"):
                out.append(_tip(f"Dyr strøm nå. Vent med vask og oppvask til {p['cheapest']['window']}", "warn"))

    if mode in ("evening", "bedtime"):
        if w and w.get("tomorrow"):
            morning = [h for h in w["tomorrow"] if h["time"] in ("06", "08")]
            if any(h["precip"] >= 0.3 for h in morning):
                out.append(_tip("Regn i morgen tidlig – legg fram paraply", "warn"))
            if any(h["temp"] <= 0 for h in morning):
                out.append(_tip("Minusgrader i morgen tidlig – sett på forvarming av bilen", "warn"))
        for plan in plans:
            if plan.get("role") == "pick":
                if plan.get("swap_from"):
                    out.append(_tip(f"Bytt: {plan['label']} trenger laderen mer enn {plan['swap_from']} i natt", "alert"))
                elif plan.get("unplugged"):
                    out.append(_tip(f"Koble til {plan['label']} – trenger ca. {plan['hours']} t lading", "alert"))
                if plan.get("short"):
                    out.append(_tip(f"{plan['label']} rekker ikke {plan['target']} % til {plan['ready_by']}", "warn"))
            elif plan.get("role") == "wait" and plan.get("battery") is not None and plan["battery"] < 25:
                out.append(_tip(f"{plan['label']} har {plan['battery']} % – lad den neste natt"))

    # Door locks: jammed is always worth knowing; unlocked matters when the house may be empty
    # (weekday daytime) and in the evening and at night.
    for lock in (home or {}).get("locks", []):
        if lock["state"] == "jammed":
            out.append(_tip(f"{lock['label']}: låsen har kilt seg", "alert"))
        elif lock["state"] in ("unlocked", "open") and mode in ("day", "evening", "bedtime"):
            out.append(_tip(f"{lock['label']} er ikke låst", "alert" if mode == "bedtime" else "warn"))

    # Waste collection: put the bins out the evening before; a reminder on the morning itself.
    nxt = ((s.get("waste") or {}).get("next") or [None])[0]
    if nxt and nxt["days"] == 1 and mode in ("dinner", "evening", "bedtime"):
        out.append(_tip(f"Sett ut {', '.join(nxt['types']).lower()} – tømming i morgen", "warn"))
    elif nxt and nxt["days"] == 0 and mode == "morning":
        out.append(_tip(f"Tømming i dag: {', '.join(nxt['types']).lower()}", "warn"))

    if mode == "bedtime" and home:
        for room in home.get("rooms", []):
            if room.get("co2") and room["co2"] > 1000 and room["label"].lower().startswith("sov"):
                out.append(_tip(f"Luft på {room['label'].lower()} (CO₂ {int(room['co2'])} ppm)", "warn"))

    # Tips are for exceptions only: the panels already show the normal picture.
    order = {"alert": 0, "warn": 1}
    return sorted((t for t in out if t["level"] in order), key=lambda x: order[x["level"]])[:2]
