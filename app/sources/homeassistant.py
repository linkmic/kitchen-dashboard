"""Read entity states from Home Assistant's REST API (long-lived token in HA_TOKEN).

Home Assistant is used only as plumbing: it holds the logins for Netatmo, SolarEdge, Tesla,
Volvo, Verisure, Sensibo, Bluesound and the TVs. No automations are needed.
"""
import httpx

from ..config import CONFIG, SECRETS

ALARM_TEXT = {"disarmed": "Av", "armed_home": "Skallsikring", "armed_away": "På (borte)",
              "armed_night": "Natt", "arming": "Slår på…", "pending": "Venter", "triggered": "UTLØST"}
CLIMATE_TEXT = {"heat": "Varme", "cool": "Kjøling", "auto": "Auto", "dry": "Tørk", "fan_only": "Vifte", "off": "Av"}


def _num(states, entity, digits=1):
    s = states.get(entity or "")
    try:
        return round(float(s["state"]), digits)
    except (TypeError, ValueError, KeyError):
        return None


def _watts(states, entity):
    s = states.get(entity or "")
    v = _num(states, entity, 3)
    if v is None:
        return None
    unit = (s.get("attributes", {}).get("unit_of_measurement") or "W").lower()
    return v * 1000 if unit == "kw" else v


def _kwh(states, entity):
    s = states.get(entity or "")
    v = _num(states, entity, 3)
    if v is None:
        return None
    unit = (s.get("attributes", {}).get("unit_of_measurement") or "kWh").lower()
    return v / 1000 if unit == "wh" else v


def shape(states: dict) -> dict:
    ha = CONFIG.get("home_assistant", {})
    alarm_state = states.get(ha.get("alarm", ""), {}).get("state")
    charging_on = {"on", "charging", "true", "connected_charging", "charging_in_progress"}
    cars = []
    for car in ha.get("cars", []):
        battery = _num(states, car.get("battery"), 0)
        charging = str(states.get(car.get("charging", ""), {}).get("state", "")).lower()
        plugged_state = str(states.get(car.get("plugged", ""), {}).get("state", "")).lower()
        is_charging = charging in charging_on or charging.startswith("charging")
        cars.append({
            "label": car["label"],
            "battery": int(battery) if battery is not None else None,
            "range": int(_num(states, car.get("range"), 0) or 0) or None,
            "charging": is_charging,
            # None = unknown (no entity configured)
            "plugged": True if is_charging else (None if not plugged_state or plugged_state == "unavailable"
                       else plugged_state in ("on", "true", "connected", "plugged", "plugged_in")
                       or plugged_state.startswith("connected")),
            "capacity_kwh": car.get("capacity_kwh", 60),
            "charge_kw": car.get("charge_kw", 7),
            "target": car.get("target", 80),
        })
    media = []
    for m in ha.get("media", []):
        s = states.get(m["entity"])
        if not s:
            continue
        a = s.get("attributes", {})
        title = " – ".join(x for x in (a.get("media_artist"), a.get("media_title")) if x)
        media.append({"label": m["label"], "state": s["state"], "title": title or a.get("source") or ""})
    climate = []
    for c in ha.get("climate", []):
        s = states.get(c["entity"])
        if not s:
            continue
        a = s.get("attributes", {})
        climate.append({"label": c["label"], "mode": CLIMATE_TEXT.get(s["state"], s["state"]),
                        "target": a.get("temperature"), "current": a.get("current_temperature")})
    return {
        "outdoor": _num(states, ha.get("outdoor_temperature")),
        "rooms": [{"label": r["label"], "temp": _num(states, r.get("temperature")),
                   "co2": _num(states, r.get("co2"), 0)} for r in ha.get("rooms", [])],
        "climate": climate,
        "solar_kw": (lambda w: round(w / 1000, 1) if w is not None else None)(_watts(states, ha.get("solar_power"))),
        "solar_today": (lambda k: round(k, 1) if k is not None else None)(_kwh(states, ha.get("solar_today"))),
        "house_kw": (lambda w: round(w / 1000, 1) if w is not None else None)(_watts(states, ha.get("house_power"))),
        "alarm": {"state": alarm_state, "text": ALARM_TEXT.get(alarm_state, "–"),
                  "armed": bool(alarm_state and alarm_state.startswith("armed")),
                  "triggered": alarm_state == "triggered"},
        "cars": cars,
        "media": media,
    }


async def fetch(client: httpx.AsyncClient) -> dict | None:
    if not SECRETS["ha_token"]:
        return None
    url = CONFIG["home_assistant"]["url"].rstrip("/") + "/api/states"
    r = await client.get(url, headers={"Authorization": f"Bearer {SECRETS['ha_token']}"})
    r.raise_for_status()
    return shape({s["entity_id"]: s for s in r.json()})
