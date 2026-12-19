"""The cars page (/bil, /tablet/bil): more about each car than the overview shows, and the cabin heater.

What each car shows depends on what its Home Assistant integration offers (Tesla, Volvo, ...).
The entities are found from the word in their ids (cars: match: in config.yaml), like the
battery and charging sensors, and any of them can be given explicitly in config.yaml instead:

  limit     the charge limit / target (number or sensor, %)
  power     charging power (sensor, W or kW)
  finish    when charging is done (timestamp sensor, or time left as a duration)
  odometer  kilometres driven
  inside    cabin temperature;  outside: outdoor temperature at the car
  climate   a climate entity for the cabin (Tesla): turned on and off from the page
  climate_start / climate_stop   buttons that start / stop climatisation (Volvo)
  climate_status                 a sensor telling whether climatisation is running
  lock      the car's lock (shown only);  location: its device tracker (home / away)

Only the cabin heater can be changed from the page: nothing else is ever sent to the cars.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import httpx

from .config import CONFIG, SECRETS, TZ

KINDS = ("limit", "power", "finish", "odometer", "inside", "outside", "climate", "climate_start",
         "climate_stop", "climate_status", "lock", "location")


# The last start/stop sent from the page, per car: (on, when). Volvo's buttons report no status, so
# the switch shows what was last asked for, for as long as the car climatises after a start. A car
# that reports its status (Tesla's climate entity) uses this only until its own state catches up.
REQUESTED: dict[str, tuple[bool, datetime]] = {}
CLIMATE_RUNS = timedelta(minutes=30)
STATE_CATCHES_UP = timedelta(minutes=2)


def car_id(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "bil"


def find(states: dict, term: str) -> dict[str, str]:
    """The car's other entities, recognised by domain, device class and words in id or name."""
    term = term.lower()
    ids = sorted(e for e in states if term in e.lower())

    def attrs(e):
        return states[e].get("attributes", {})

    def words(e):
        return (e + " " + str(attrs(e).get("friendly_name", ""))).lower()

    def first(cands):
        return min(cands, key=lambda e: (len(e), e)) if cands else None

    def has(e, *ws):
        return any(w in words(e) for w in ws)

    sensors = [e for e in ids if e.startswith(("sensor.", "number."))]
    found = {
        "limit": first([e for e in sensors if has(e, "charge_limit", "charge limit", "charging_limit", "charge_target",
                                                  "target_battery", "battery_charge_target", "ladegrense", "lademål")
                        and not has(e, "current", "amp", "strøm")]),
        "power": first([e for e in sensors if attrs(e).get("device_class") == "power" and has(e, "charg", "lade")]),
        "finish": first([e for e in sensors if has(e, "time_to_full", "time_to_charge", "charging_finish",
                                                   "charge_finish", "charging_end", "charge_end", "end_of_charg",
                                                   "full_charge", "estimated_charging", "ferdig")]),
        "odometer": first([e for e in sensors if has(e, "odometer", "kilometerstand", "kilometre", "kilometer_stand")]),
        "inside": first([e for e in sensors if attrs(e).get("device_class") == "temperature"
                         and has(e, "inside", "interior", "cabin", "inne", "kupe", "kupé")]),
        "outside": first([e for e in sensors if attrs(e).get("device_class") == "temperature"
                          and has(e, "outside", "exterior", "ambient", "ute")]),
        "climate": first([e for e in ids if e.startswith("climate.")]),
        "climate_start": first([e for e in ids if e.startswith("button.") and has(e, "climat", "precondition", "forvarm")
                                and not has(e, "stop")]),
        "climate_stop": first([e for e in ids if e.startswith("button.") and has(e, "climat", "precondition", "forvarm")
                               and has(e, "stop")]),
        # Not seat or steering wheel climate (Tesla has switches for those).
        "climate_status": first([e for e in ids if e.startswith(("sensor.", "binary_sensor.", "switch."))
                                 and has(e, "climat", "precondition", "forvarm", "hvac")
                                 and not has(e, "seat", "steering", "sete", "ratt")]),
        "lock": first([e for e in ids if e.startswith("lock.") and not has(e, "charge", "port", "cable", "lade")]),
        # Where the car is, not its navigation route (Tesla has a tracker for each).
        "location": first([e for e in ids if e.startswith("device_tracker.") and has(e, "location", "posisjon")])
                    or first([e for e in ids if e.startswith("device_tracker.")
                              and not has(e, "route", "destination", "rute")]),
    }
    return {k: v for k, v in found.items() if v}


def _state(states, e):
    s = states.get(e or "")
    if not s or s.get("state") in (None, "unavailable", "unknown", ""):
        return None
    return s


def _float(states, e):
    s = _state(states, e)
    try:
        return float(s["state"]) if s else None
    except (TypeError, ValueError):
        return None


def _clock(dt: datetime, now: datetime) -> str:
    dt = dt.astimezone(TZ)
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    if dt.date() == (now + timedelta(days=1)).date():
        return "i morgen " + dt.strftime("%H:%M")
    return f"{dt.day}.{dt.month}. {dt:%H:%M}"


CLIMATE_ON = {"on", "true", "heat", "heat_cool", "cool", "auto", "active", "running", "started", "starting",
              "climatization", "climatisation", "preconditioning", "heating"}


def describe(car: dict, states: dict, now: datetime | None = None) -> dict:
    """Extra details for one car (config entry with match: etc.), only those its entities give."""
    now = now or datetime.now(TZ)
    ents = {**(find(states, car["match"]) if car.get("match") else {}),
            **{k: car[k] for k in KINDS if car.get(k)}}
    d: dict = {}
    if (v := _float(states, ents.get("limit"))) is not None:
        d["limit"] = int(round(v))
    if (v := _float(states, ents.get("power"))) is not None:
        unit = (states[ents["power"]].get("attributes", {}).get("unit_of_measurement") or "kW").lower()
        d["power_kw"] = round(v / 1000 if unit == "w" else v, 1)
    if s := _state(states, ents.get("finish")):
        a = s.get("attributes", {})
        try:
            if a.get("device_class") == "timestamp" or "T" in str(s["state"]):
                d["finish"] = _clock(datetime.fromisoformat(str(s["state"]).replace("Z", "+00:00")), now)
            else:
                v, unit = float(s["state"]), (a.get("unit_of_measurement") or "h").lower()
                mins = v * 60 if unit in ("h", "hours", "t") else v if unit in ("min", "minutes") else v / 60
                if mins > 0:
                    d["finish"] = _clock(now + timedelta(minutes=mins), now)
        except (TypeError, ValueError):
            pass
    if (v := _float(states, ents.get("odometer"))) is not None:
        d["odometer"] = int(round(v))
    for k in ("inside", "outside"):
        if (v := _float(states, ents.get(k))) is not None:
            d[k] = round(v, 1)

    # Cabin heating: a climate entity (Tesla) or start/stop buttons (Volvo).
    clim = _state(states, ents.get("climate"))
    status = _state(states, ents.get("climate_status"))
    if clim:
        d["inside"] = d.get("inside", clim.get("attributes", {}).get("current_temperature"))
        d["heater"] = {"via": "climate", "on": clim["state"] != "off", "can_stop": True}
    elif ents.get("climate_start") and ents["climate_start"] in states:
        on = str(status["state"]).lower() in CLIMATE_ON if status else None
        d["heater"] = {"via": "button", "on": on, "can_stop": bool(ents.get("climate_stop"))}
    elif status:
        d["heater"] = {"via": None, "on": str(status["state"]).lower() in CLIMATE_ON, "can_stop": False}
    if d.get("heater") and d["heater"].get("via") and (req := REQUESTED.get(car_id(car.get("label", "")))):
        asked_on, at = req
        age = now - at
        if d["heater"]["on"] is None:          # no status from the car: what was last asked for
            d["heater"]["on"] = asked_on and age < CLIMATE_RUNS
        elif age < STATE_CATCHES_UP:           # the car hasn't caught up with the request yet
            d["heater"]["on"] = asked_on

    if s := _state(states, ents.get("lock")):
        d["locked"] = s["state"] == "locked"
    if s := _state(states, ents.get("location")):
        d["home"] = s["state"] == "home"
        d["place"] = None if s["state"] in ("home", "not_home") else s["state"]
    battery = states.get(car.get("battery") or "")
    if battery and battery.get("last_updated"):
        try:
            d["updated"] = _clock(datetime.fromisoformat(battery["last_updated"].replace("Z", "+00:00")), now)
        except ValueError:
            pass
    d["entities"] = ents
    return d


class Refused(ValueError):
    pass


def _car_cfg(key: str) -> dict:
    for car in CONFIG.get("home_assistant", {}).get("cars", []):
        if car_id(car["label"]) == key:
            return car
    raise Refused("unknown car")


async def control(client: httpx.AsyncClient, key: str, on: bool) -> dict:
    """Start or stop the cabin heater of one configured car. Returns the car's new details."""
    car = _car_cfg(key)
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    auth = {"Authorization": f"Bearer {SECRETS['ha_token']}"}
    r = await client.get(f"{base}/api/states", headers=auth)
    r.raise_for_status()
    states = {s["entity_id"]: s for s in r.json()}
    if car.get("battery") is None and car.get("match"):
        from .sources.homeassistant import find_car_entities
        car = {**find_car_entities(states, car["match"]), **car}
    d = describe(car, states)
    ents = d["entities"]
    if ents.get("climate") and ents["climate"] in states:
        call = ("climate", "turn_on" if on else "turn_off", {"entity_id": ents["climate"]})
    elif on and ents.get("climate_start"):
        call = ("button", "press", {"entity_id": ents["climate_start"]})
    elif not on and ents.get("climate_stop"):
        call = ("button", "press", {"entity_id": ents["climate_stop"]})
    else:
        raise Refused("this car's heater can't be " + ("started" if on else "stopped") + " from here")
    domain, service, data = call
    r = await client.post(f"{base}/api/services/{domain}/{service}", json=data, headers=auth, timeout=60)
    r.raise_for_status()
    REQUESTED[key] = (on, datetime.now(TZ))
    # Cars answer slowly (they may be asleep): show the request at once, the next poll corrects it.
    d["heater"] = {**(d.get("heater") or {"via": domain, "can_stop": True}), "on": on, "requested": True}
    return d


# ---------------------------------------------------------------- demo

DEMO_DETAILS = {
    # Seen only through Tibber's integration: battery and charging, nothing to control.
    "tesla": {"updated": "14:02"},
    "ex30": {"limit": 90, "power_kw": 7.2, "finish": "i morgen 03:40", "odometer": 18450, "inside": 4.0,
             "outside": 2.0, "locked": False, "home": True,
             "heater": {"via": "button", "on": None, "can_stop": True}, "updated": "13:55"},
}


def demo_control(key: str, on: bool) -> dict:
    if key not in DEMO_DETAILS:
        raise Refused("unknown car")
    DEMO_DETAILS[key]["heater"] = {**DEMO_DETAILS[key]["heater"], "on": on, "requested": True}
    return DEMO_DETAILS[key]
