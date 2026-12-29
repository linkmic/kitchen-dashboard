"""Read entity states from Home Assistant's REST API (long-lived token in HA_TOKEN).

Home Assistant is used only as plumbing: it holds the logins for Netatmo, SolarEdge, Tesla,
Volvo, Verisure, Sensibo, Bluesound and the TVs. No automations are needed.
"""
import json
import logging
import time

from datetime import datetime

import httpx

from ..config import CONFIG, NORGESPRIS, SECRETS, TZ
from . import solar
from .. import cars as car_details, heating

log = logging.getLogger(__name__)

# Sensors can be given by entity id, or by device id: then the device's entities are looked up
# through Home Assistant's template API (device_entities) and picked by device_class.
DEVICE_REFRESH = 6 * 3600
_devices: dict[str, list[str]] = {}
_devices_at = 0.0

ALARM_TEXT = {"disarmed": "Av", "armed_home": "Skallsikring", "armed_away": "På (borte)",
              "armed_night": "Natt", "arming": "Slår på…", "pending": "Venter", "triggered": "UTLØST"}
LOCK_TEXT = {"locked": "låst", "unlocked": "ulåst", "open": "åpen", "locking": "låser…",
             "unlocking": "låser opp…", "jammed": "kilt seg", "opening": "åpner…"}
CLIMATE_TEXT = {"heat": "Varme", "cool": "Kjøling", "auto": "Auto", "dry": "Tørk", "fan_only": "Vifte", "off": "Av"}


SHORT_MONTHS = ["jan", "feb", "mar", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "des"]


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


def _by_class(states, entities, device_class, digits=1):
    """Value of the first entity on a device with this device_class (e.g. temperature,
    carbon_dioxide, humidity). Entities whose id ends in the class name come first."""
    suffix = {"carbon_dioxide": "co2"}.get(device_class, device_class)
    for e in sorted(entities, key=lambda e: not e.endswith("_" + suffix)):
        s = states.get(e)
        if s and s.get("attributes", {}).get("device_class") == device_class:
            v = _num(states, e, digits)
            if v is not None:
                return v
    return None


def _reading(states, devices, spec, key, device_class, digits=1):
    """A sensor reading from an explicit entity id (spec[key]) or from the spec's device."""
    if spec.get(key):
        return _num(states, spec[key], digits)
    if spec.get("device"):
        return _by_class(states, devices.get(spec["device"], []), device_class, digits)
    return None


def _local_time(states, entity) -> str | None:
    """A timestamp sensor's value as an ISO string in local time."""
    try:
        return datetime.fromisoformat(states[entity]["state"].replace("Z", "+00:00")).astimezone(TZ).isoformat()
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _reading_time(states, devices, spec, device_class) -> str | None:
    """When the sensor behind a reading last reported, as HH:MM local time."""
    entity = spec.get(device_class)
    if not entity and spec.get("device"):
        entity = next((e for e in sorted(devices.get(spec["device"], []),
                                         key=lambda e: not e.endswith("_" + device_class))
                       if states.get(e, {}).get("attributes", {}).get("device_class") == device_class
                       and _num(states, e) is not None), None)
    s = states.get(entity or "", {})
    stamp = s.get("last_reported") or s.get("last_updated")
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(TZ).strftime("%H:%M")
    except (AttributeError, ValueError):
        return None


def _device_ids() -> list[str]:
    ha = CONFIG.get("home_assistant", {})
    specs = [ha.get("outdoor") or {}] + list(ha.get("rooms", []))
    return [s["device"] for s in specs if isinstance(s, dict) and s.get("device")]


# Grid sensors from the Tibber integration (Tibber Pulse at the meter), found by their id endings.
# Explicit entity ids in config (energy.import_power etc.) override what is found.
ENERGY_SUFFIXES = {
    "import_power": "_power",                      # W bought from the grid right now
    "export_power": "_power_production",           # W sold to the grid right now (solar surplus)
    "import_today": "_accumulated_consumption",    # kWh bought since midnight
    "export_today": "_accumulated_production",     # kWh sold since midnight
    "cost_today": "_accumulated_cost",             # kr spent since midnight (at spot price)
    "reward_today": "_accumulated_reward",         # kr earned since midnight for sold power
    "peak_hour": "_monthly_peak_hour_consumption", # kWh in this month's highest hour (= average kW)
    "peak_hour_time": "_time_of_max_hour_consumption",  # when that hour started
}
_energy: dict[str, str] = {}
_energy_at = 0.0


def pick_energy(entities: list[str]) -> dict[str, str]:
    found = {}
    for key, suffix in ENERGY_SUFFIXES.items():
        # Skip Tibber's statistics sensors (min/max/average power) that share the ending,
        # then take the shortest id: sensor.hjem_power rather than sensor.hjem_max_power.
        matches = [e for e in entities if e.startswith("sensor.") and e.endswith(suffix)
                   and not any(x in e and x not in suffix for x in ("_min_", "_max_", "_average_", "_reactive"))]
        if matches:
            found[key] = min(matches, key=lambda e: (len(e), e))
    return found


async def resolve_energy(client: httpx.AsyncClient) -> dict[str, str]:
    global _energy_at, _energy
    cfg = CONFIG.get("home_assistant", {}).get("energy") or {}
    explicit = {k: cfg[k] for k in ENERGY_SUFFIXES if cfg.get(k)}
    integration = cfg.get("integration", "tibber")
    if len(explicit) == len(ENERGY_SUFFIXES) or not integration:
        return explicit
    if time.time() - _energy_at >= DEVICE_REFRESH:
        base = CONFIG["home_assistant"]["url"].rstrip("/")
        r = await client.post(f"{base}/api/template",
                              headers={"Authorization": f"Bearer {SECRETS['ha_token']}"},
                              json={"template": "{{ integration_entities('%s') | tojson }}" % integration})
        r.raise_for_status()
        try:
            entities = json.loads(r.text)
        except ValueError:
            entities = []
        _energy = pick_energy(entities)
        _energy_at = time.time()
        if not _energy:
            log.warning("no %s power sensors found in Home Assistant", integration)
    return {**_energy, **explicit}


async def resolve_devices(client: httpx.AsyncClient) -> dict[str, list[str]]:
    global _devices_at
    ids = _device_ids()
    if not ids or (time.time() - _devices_at < DEVICE_REFRESH and all(i in _devices for i in ids)):
        return _devices
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    for device_id in ids:
        r = await client.post(f"{base}/api/template",
                              headers={"Authorization": f"Bearer {SECRETS['ha_token']}"},
                              json={"template": "{{ device_entities('%s') | tojson }}" % device_id})
        r.raise_for_status()
        try:
            entities = json.loads(r.text)
        except ValueError:
            entities = []
        if not entities:
            log.warning("Home Assistant device %s has no entities (check the device id)", device_id)
        _devices[device_id] = entities
    _devices_at = time.time()
    return _devices


def _kw(states, entity):
    w = _watts(states, entity)
    return round(w / 1000, 1) if w is not None else None


# The last believable solar reading and when it was taken (see _solar_kw).
_solar_last: dict = {}


def _solar_kw(states, energy: dict):
    """Live solar power, with impossible readings left out.

    SolarEdge over Modbus reports power as a raw value and a scale factor read a few seconds
    apart; when the scale factor changes (around dawn and dusk) the two can be paired wrong and
    a 16 W reading shows as 16 000 W. With `solar_max_kw` set (the system's peak), a reading more
    than 10 % above it, or below 0, is ignored and the last good reading is shown instead, for up
    to five minutes."""
    kw = _kw(states, energy.get("solar_power"))
    limit = energy.get("solar_max_kw")
    if kw is not None and -0.1 < kw <= 0:
        kw = 0.0                                  # inverters can report a few negative watts at night
    if kw is None or not limit:
        return kw
    now = time.monotonic()
    if 0 <= kw <= float(limit) * 1.1:
        _solar_last.update(kw=kw, at=now)
        return kw
    log.info("solar reading %.1f kW ignored (solar_max_kw %s)", kw, limit)
    if _solar_last and now - _solar_last["at"] < 300:
        return _solar_last["kw"]
    return None


def _kwh1(states, entity):
    k = _kwh(states, entity)
    return round(k, 1) if k is not None else None


SKIP_WORDS = ("target", "limit", "max", "min", "setting", "mal_", "maal", "grense", "tpms", "phone", "key")
CAR_DEBUG: dict[str, dict] = {}


def find_car_entities(states: dict, term: str) -> dict[str, str]:
    """Find a car's sensors from a word in their entity ids (e.g. "starbug", "volvo_ex30").

    Sensors are recognised by what they are rather than only by name, so it also works when
    Home Assistant names them in Norwegian:
      battery  a battery-class sensor that is measured over time (state_class measurement),
               skipping charge targets and limits
      plugged  a binary cable sensor, or a status sensor whose options include "disconnected"
               and something starting with "connected"
      charging a status sensor whose options include "charging" and "done"/"idle"/"complete"
      range    a distance sensor about the battery range
    """
    term = term.lower()
    ids = [e for e in states if term in e.lower()]

    def attrs(e):
        return states[e].get("attributes", {})

    def words(e):
        return (e + " " + str(attrs(e).get("friendly_name", ""))).lower()

    def first(cands):
        return min(cands, key=lambda e: (len(e), e)) if cands else None

    def options(e):
        return [str(o).lower() for o in attrs(e).get("options") or []]

    sensors = [e for e in ids if e.startswith("sensor.")]
    batt = [e for e in sensors if attrs(e).get("device_class") == "battery" and not any(w in words(e) for w in SKIP_WORDS)]
    battery = (first([e for e in batt if attrs(e).get("state_class") == "measurement"])
               or first([e for e in batt if e.endswith(("_battery_level", "_battery_charge_level", "_battery", "_batteri"))])
               or first(batt))

    plugged = first([e for e in ids if e.startswith("binary_sensor.")
                     and e.endswith(("_charge_cable", "_charger_connected", "_plugged_in"))])
    if not plugged:
        plugged = first([e for e in sensors if "disconnected" in options(e)
                         and any(o.startswith("connected") for o in options(e))])
    if not plugged:
        plugged = first([e for e in sensors if e.endswith(("_charging_connection_status", "_charge_connection_status"))])
    if not plugged:
        # Tesla: no cable sensor, but the charging-state sensor (charging / stopped / complete /
        # disconnected …) tells plugged from unplugged.
        plugged = first([e for e in sensors if "disconnected" in options(e) and "charging" in options(e)]) \
            or first([e for e in sensors if e.endswith("_charging") and states[e].get("state") in
                      ("charging", "stopped", "complete", "starting", "no_power", "disconnected")])

    charging = first([e for e in sensors if e != plugged and "charging" in options(e)
                      and any(o in options(e) for o in ("done", "idle", "complete", "stopped", "scheduled"))])
    if not charging:
        charging = first([e for e in sensors if e != plugged
                          and e.endswith(("_charging", "_charging_state", "_charge_state", "_charging_status"))])

    dist = [e for e in sensors if attrs(e).get("device_class") == "distance" and "odometer" not in words(e)
            and not any(x in e for x in ("est_", "ideal_", "estimate"))]
    range_ = (first([e for e in dist if e.endswith(("_battery_range", "_distance_to_empty_battery", "_electric_range"))])
              or first([e for e in dist if any(w in words(e) for w in ("range", "empty", "rekkevidde", "tomt", "avstand"))]))

    found = {k: v for k, v in {"battery": battery, "range": range_, "charging": charging, "plugged": plugged}.items() if v}
    CAR_DEBUG[term] = {
        "chosen": {k: {"entity": v, "state": states[v].get("state")} for k, v in found.items()},
        "candidates": [{"entity": e, "state": states[e].get("state"), "name": attrs(e).get("friendly_name"),
                        "device_class": attrs(e).get("device_class"), "state_class": attrs(e).get("state_class"),
                        "options": attrs(e).get("options")} for e in sorted(ids)],
    }
    return found


# Charging states that mean the cable is in, for cars without a separate cable sensor.
# Tesla: charging/stopped/complete/starting/no_power; Volvo: charging/done/scheduled/discharging.
PLUGGED_CHARGING_STATES = {"charging", "stopped", "complete", "starting", "no_power", "connected",
                           "done", "scheduled", "discharging"}


def shape(states: dict, devices: dict | None = None, energy: dict | None = None) -> dict:
    devices = devices or {}
    energy = energy or {}
    ha = CONFIG.get("home_assistant", {})
    outdoor = ha.get("outdoor") or {"temperature": ha.get("outdoor_temperature")}
    alarm_state = states.get(ha.get("alarm", ""), {}).get("state")
    charging_on = {"on", "charging", "true", "connected_charging", "charging_in_progress"}
    cars = []
    for car in ha.get("cars", []):
        if car.get("match"):
            car = {**find_car_entities(states, car["match"]), **car}
        battery = _num(states, car.get("battery"), 0)
        charging = str(states.get(car.get("charging", ""), {}).get("state", "")).lower()
        plugged_state = str(states.get(car.get("plugged", ""), {}).get("state", "")).lower()
        is_charging = charging in charging_on or charging.startswith("charging")
        cars.append({
            "label": car["label"],
            "id": car_details.car_id(car["label"]),
            # More for the cars page (charge limit, power, cabin temperature and heater, lock ...).
            "details": car_details.describe(car, states),
            "battery": int(battery) if battery is not None else None,
            "range": int(_num(states, car.get("range"), 0) or 0) or None,
            "charging": is_charging,
            # None = unknown (no entity configured)
            "plugged": True if is_charging else (
                (False if plugged_state in ("disconnected", "off", "false", "unplugged")
                 else plugged_state in ("on", "true", "connected", "plugged", "plugged_in")
                 or plugged_state.startswith("connected") or plugged_state in PLUGGED_CHARGING_STATES)
                if plugged_state and plugged_state not in ("unavailable", "unknown")
                # no cable sensor: tell from the charging state ("disconnected" = not plugged in);
                # a binary charging sensor that is off says nothing about the cable
                else None if str(car.get("charging", "")).startswith("binary_sensor.")
                else (charging in PLUGGED_CHARGING_STATES) if charging and charging != "unavailable"
                else None),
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
        "outdoor": _reading(states, devices, outdoor, "temperature", "temperature"),
        "outdoor_label": outdoor.get("label", "Ute"),
        "outdoor_at": _reading_time(states, devices, outdoor, "temperature"),
        "outdoor_humidity": _reading(states, devices, outdoor, "humidity", "humidity", 0),
        "rooms": [{"label": r["label"],
                   "temp": _reading(states, devices, r, "temperature", "temperature"),
                   "co2": _reading(states, devices, r, "co2", "carbon_dioxide", 0),
                   "humidity": _reading(states, devices, r, "humidity", "humidity", 0)}
                  for r in ha.get("rooms", [])],
        "climate": climate,
        "grid": {
            "import_kw": _kw(states, energy.get("import_power")),
            "export_kw": _kw(states, energy.get("export_power")),
            "import_today": _kwh1(states, energy.get("import_today")),
            "export_today": _kwh1(states, energy.get("export_today")),
            "cost_today": _num(states, energy.get("cost_today"), 1),
            "reward_today": _num(states, energy.get("reward_today"), 1),
            "peak_hour": _num(states, energy.get("peak_hour"), 1),
            "peak_hour_at": _local_time(states, energy.get("peak_hour_time")),
        },
        "solar": {"kw": _solar_kw(states, ha.get("energy") or {}), "today": None},
        "alarm": {"state": alarm_state, "text": ALARM_TEXT.get(alarm_state, "–"),
                  "armed": bool(alarm_state and alarm_state.startswith("armed")),
                  "triggered": alarm_state == "triggered"},
        "cars": cars,
        "media": media,
        "locks": [{"label": lk["label"],
                   "state": states.get(lk["entity"], {}).get("state", "unavailable"),
                   "text": LOCK_TEXT.get(states.get(lk["entity"], {}).get("state"), "–")}
                  for lk in ha.get("locks", [])],
    }


async def fetch(client: httpx.AsyncClient) -> dict | None:
    if not SECRETS["ha_token"]:
        return None
    url = CONFIG["home_assistant"]["url"].rstrip("/") + "/api/states"
    r = await client.get(url, headers={"Authorization": f"Bearer {SECRETS['ha_token']}"})
    r.raise_for_status()
    states = {s["entity_id"]: s for s in r.json()}
    try:
        devices = await resolve_devices(client)
    except httpx.HTTPError as e:
        log.warning("could not look up Home Assistant devices: %s", e)
        devices = _devices
    try:
        energy = await resolve_energy(client)
    except httpx.HTTPError as e:
        log.warning("could not look up Tibber sensors: %s", e)
        energy = _energy
    data = shape(states, devices, energy)
    data["heating"] = heating.read(states)
    try:
        data["solar"]["today"] = await solar.today(client, states)
    except Exception as e:                      # solar is a nice-to-have; never break the page
        log.warning("solar today failed: %r", e)
    return add_energy_balance(data)


def add_energy_balance(data: dict) -> dict:
    """House use and self-sufficiency from grid (Tibber Pulse) and solar figures."""
    g, sol = data.get("grid") or {}, data.get("solar") or {}
    if g.get("peak_hour_at"):
        t = datetime.fromisoformat(g["peak_hour_at"])
        g["peak_hour_when"] = f"{t.day}. {SHORT_MONTHS[t.month - 1]} kl. {t:%H}–{(t.hour + 1) % 24:02d}"
    # With Norgespris the bought energy costs a fixed price, whatever Tibber's spot-based
    # accumulated cost says. (Grid rent and monthly fees are not included either way.)
    if NORGESPRIS and g.get("import_today") is not None:
        g.setdefault("spot_cost_today", g.get("cost_today"))
        g["cost_today"] = round(g["import_today"] * NORGESPRIS, 1)
        g["norgespris"] = NORGESPRIS
    imp, exp, pv = g.get("import_kw"), g.get("export_kw"), sol.get("kw")
    if imp is not None:
        data["house_kw"] = round(max(0.0, imp + (pv or 0) - (exp or 0)), 1)
    bought, sold, made = g.get("import_today"), g.get("export_today"), sol.get("today")
    if bought is not None:
        used = bought + (made or 0) - (sold or 0)
        data["house_today"] = round(max(0.0, used), 1)
        if made is not None and used > 0:
            data["self_sufficiency"] = round(max(0.0, min(100.0, (made - (sold or 0)) / used * 100)))
    return data
