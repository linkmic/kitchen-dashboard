"""Heating page: heat pumps (Sensibo) and panel heaters (Mill), through Home Assistant: the
climate entities, and/or Tibber's entities for the same heaters (Tibber's smart heating).

Only the units listed under heating: in config.yaml can be changed, and only within their own
limits (temperature range and step, the modes and fan speeds the unit offers) and the
heating.min_temp / max_temp safety range. Nothing else in Home Assistant can be reached from here.
"""
import httpx

from .config import CONFIG, SECRETS

MODE_TEXT = {"heat": "Varme", "cool": "Kjøling", "auto": "Auto", "heat_cool": "Auto", "dry": "Tørk",
             "fan_only": "Vifte", "off": "Av"}
MODE_ORDER = ["heat", "cool", "heat_cool", "auto", "dry", "fan_only"]
FAN_TEXT = {"auto": "Auto", "quiet": "Stille", "low": "Lav", "medium_low": "Lav+", "medium": "Middels",
            "medium_high": "Middels+", "high": "Høy", "strong": "Maks", "max": "Maks"}
# Short names for narrow screens (a phone), where five fan buttons share one row.
FAN_SHORT = {"medium_low": "L+", "medium": "M", "medium_high": "M+", "strong": "Maks", "max": "Maks"}
# The buttons shown by default: only what is used here (heating.modes / heating.fans in config.yaml
# change it). Anything a unit doesn't offer is left out; the unit's current setting is still named
# on the card when it is one without a button.
SHOWN_MODES = ["heat", "cool"]
SHOWN_FANS = ["low", "medium", "medium_high", "high", "strong"]
ACTION_TEXT = {"heating": "varmer", "cooling": "kjøler", "idle": "venter", "fan": "vifte", "drying": "tørker",
               "off": "av"}


WRITABLE_TEMP = ("number", "input_number")
WRITABLE_POWER = ("switch", "input_boolean")
PARTS = ("comfort", "setpoint", "current", "power")   # Tibber's entities for a heater, if given


def _cfg() -> dict:
    return CONFIG.get("heating") or {}


def _shown(offered: list[str], key: str, default: list[str]) -> list[str]:
    """The buttons to show, in the configured order, of those the unit offers (all it offers if
    none of the configured ones are)."""
    wanted = [w for w in (_cfg().get(key) or default) if w in offered]
    return wanted or list(offered)


def units() -> list[dict]:
    """Configured units in page order. A unit is a climate entity (Sensibo, Mill), and/or Tibber's
    entities for the same heater (comfort / setpoint / current / power): where both are given,
    Tibber's readings and controls are used, and the climate entity fills in what Tibber lacks
    (modes, fan, or control when Tibber's entities are read-only)."""
    out = []
    for room in _cfg().get("rooms") or []:
        for u in room.get("units") or []:
            parts = {k: u[k] for k in PARTS if u.get(k)}
            key = u.get("entity") or parts.get("comfort") or parts.get("setpoint") or parts.get("current")
            if not key:
                continue
            out.append({"room": room["name"], "label": u.get("label", ""), "key": key, "entity": u.get("entity"),
                        "parts": parts, "tibber": bool(u.get("tibber") or parts)})
    return out


def _domain(entity: str | None) -> str:
    return (entity or "").split(".", 1)[0]


def _ok(s: dict | None) -> bool:
    return bool(s) and s.get("state") not in ("unavailable", "unknown", None, "")


def _num(s: dict | None) -> float | None:
    try:
        return float(s["state"]) if _ok(s) else None
    except (TypeError, ValueError):
        return None


def _limits(a: dict, number: bool) -> tuple[float, float, float]:
    cfg = _cfg()
    lo_key, hi_key, step_key = ("min", "max", "step") if number else ("min_temp", "max_temp", "target_temp_step")
    lo = max(float(cfg.get("min_temp", 5)), float(a.get(lo_key) or 5))
    hi = min(float(cfg.get("max_temp", 28)), float(a.get(hi_key) or 35))
    return lo, hi, float(a.get(step_key) or 0.5)


def describe(u: dict, states: dict) -> dict:
    """A unit as the page shows it, from Home Assistant's states (entity id -> state)."""
    c = states.get(u["entity"]) if u["entity"] else None
    c = c if _ok(c) else None
    p = {k: states.get(e) for k, e in u["parts"].items()}
    if not c and not any(_ok(x) for x in p.values()):
        return {**u, "available": False}
    a = (c or {}).get("attributes", {})

    # The temperature − / + change: Tibber's comfort temperature, else its setpoint. If Tibber's
    # value can't be set through Home Assistant it is shown without − / + (setting the Mill
    # thermostat instead would only be undone by Tibber). Without Tibber: the climate entity.
    temp_part = next((k for k in ("comfort", "setpoint") if k in u["parts"] and _ok(p[k])), None)
    if temp_part:
        temp_via = ("part:" + temp_part) if _domain(u["parts"][temp_part]) in WRITABLE_TEMP else None
    else:
        temp_via = "climate" if c else None
    if temp_via == "climate":
        lo, hi, step = _limits(a, number=False)
    elif temp_via:
        lo, hi, step = _limits(p[temp_part].get("attributes", {}), number=True)
    else:
        lo, hi, step = _limits({}, number=True)
    target = _num(p[temp_part]) if temp_part else a.get("temperature")
    setpoint = _num(p.get("setpoint"))

    # Tibber's smart heating (smart varmestyring) runs this heater when its temperature is only
    # readable here: the page then just shows it, with no buttons, since Tibber decides.
    smart = bool(temp_part) and temp_via is None

    if "power" in u["parts"] and _ok(p["power"]):
        on = str(p["power"]["state"]).lower() in ("on", "true", "1", "heat", "heating")
        power_via = "part" if _domain(u["parts"]["power"]) in WRITABLE_POWER else "climate" if c else None
    else:
        on = c["state"] != "off" if c else True
        power_via = "climate" if c else None

    # The temperature measured at the unit itself (Mill / Sensibo climate entity) first: Tibber's copy in
    # Home Assistant can lag by hours. Tibber's value only when the unit gives none.
    current = a.get("current_temperature") if isinstance(a.get("current_temperature"), (int, float)) else None
    if current is None:
        current = _num(p.get("current"))
    aim = setpoint if setpoint is not None else _num(p.get("comfort"))
    status = None
    if smart:
        status = "av" if not on else ("varmer" if current is not None and aim is not None and current < aim - 0.05
                                      else "balanserer")

    modes = [m for m in MODE_ORDER if m in (a.get("hvac_modes") or [])]
    mode = c["state"] if c else ("heat" if on else "off")
    return {
        **u, "available": True,
        "on": on, "mode": mode, "mode_text": MODE_TEXT.get(mode, mode),
        # Heat/off only (Mill): on/off says it all, no mode buttons.
        "modes": [{"key": m, "text": MODE_TEXT.get(m, m)} for m in _shown(modes, "modes", SHOWN_MODES)] if len(modes) > 1 else [],
        "fan": a.get("fan_mode"),
        "fans": [{"key": f, "text": FAN_TEXT.get(f, f.capitalize()), "short": FAN_SHORT.get(f, FAN_TEXT.get(f, f.capitalize()))} for f in _shown(a.get("fan_modes") or [], "fans", SHOWN_FANS)],
        "fan_text": FAN_TEXT.get(a.get("fan_mode") or "", (a.get("fan_mode") or "").capitalize()),
        "current": current,
        "target": target,
        # What Tibber is heating to right now, when it differs from the comfort temperature.
        "tibber_now": setpoint if temp_part == "comfort" and setpoint is not None and setpoint != target else None,
        "action": ACTION_TEXT.get(a.get("hvac_action") or "", ""),
        "min": lo, "max": hi, "step": step,
        "temp_via": temp_via, "power_via": None if smart else power_via, "smart": smart,
        "comfort": _num(p.get("comfort")), "setpoint": setpoint,
        # Tibber's own wording for a smart heater: "varmer" while the room is below what Tibber heats
        # to right now (its setpoint, else the wanted temperature), "balanserer" once it is there.
        "status": status,
        # Heating right now: a smart heater below its target, or a heat pump / heater that says so.
        "heating_now": status == "varmer" if smart else bool(on and a.get("hvac_action") == "heating"),
    }


def read(states: dict) -> list[dict]:
    return [describe(u, states) for u in units()]


def _entities(u: dict) -> list[str]:
    return [e for e in [u["entity"], *u["parts"].values()] if e]


class Refused(ValueError):
    pass


async def _service(client: httpx.AsyncClient, domain: str, service: str, data: dict) -> None:
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    r = await client.post(f"{base}/api/services/{domain}/{service}", json=data, timeout=30,
                          headers={"Authorization": f"Bearer {SECRETS['ha_token']}"})
    r.raise_for_status()


async def state(client: httpx.AsyncClient, entity: str) -> dict | None:
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    r = await client.get(f"{base}/api/states/{entity}", headers={"Authorization": f"Bearer {SECRETS['ha_token']}"})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


async def _states(client: httpx.AsyncClient, u: dict) -> dict:
    return {e: await state(client, e) for e in _entities(u)}


def check(u: dict, now: dict, action: str, value):
    """Validate a change; returns the cleaned value or raises Refused."""
    if not now["available"]:
        raise Refused("the unit is not available in Home Assistant")
    if action == "temp":
        if not now["temp_via"]:
            raise Refused("this unit's temperature can't be set from here")
        try:
            t = float(value)
        except (TypeError, ValueError):
            raise Refused("temperature must be a number")
        t = round(round(t / now["step"]) * now["step"], 1)
        if not now["min"] <= t <= now["max"]:
            raise Refused(f"temperature must be {now['min']}–{now['max']} °C")
        return t
    if action == "power":
        if value not in ("on", "off"):
            raise Refused("power must be on or off")
        if not now["power_via"]:
            raise Refused("this unit can't be turned on or off from here")
        return value
    if action == "mode":
        if value not in [m["key"] for m in now["modes"]]:
            raise Refused("mode not offered by this unit")
        return value
    if action == "fan":
        if value not in [f["key"] for f in now["fans"]]:
            raise Refused("fan speed not offered by this unit")
        return value
    raise Refused("unknown action")


async def control(client: httpx.AsyncClient, key: str, action: str, value) -> dict:
    """Change one setting on one configured unit; returns the unit as it is afterwards."""
    u = next((x for x in units() if x["key"] == key), None)
    if not u:
        raise Refused("unknown unit")
    now = describe(u, await _states(client, u))
    value = check(u, now, action, value)
    climate = {"entity_id": u["entity"]}
    if action == "temp":
        if now["temp_via"].startswith("part:"):
            ent = u["parts"][now["temp_via"][5:]]
            await _service(client, _domain(ent), "set_value", {"entity_id": ent, "value": value})
        else:
            await _service(client, "climate", "set_temperature", {**climate, "temperature": value})
    elif action == "power":
        if now["power_via"] == "part":
            ent = u["parts"]["power"]
            await _service(client, _domain(ent), "turn_" + value, {"entity_id": ent})
        elif value == "off":
            await _service(client, "climate", "turn_off", climate)
        else:
            try:
                await _service(client, "climate", "turn_on", climate)
            except httpx.HTTPStatusError:   # units without turn_on: back to heating
                await _service(client, "climate", "set_hvac_mode", {**climate, "hvac_mode": "heat"})
    elif action == "mode":
        await _service(client, "climate", "set_hvac_mode", {**climate, "hvac_mode": value})
    elif action == "fan":
        await _service(client, "climate", "set_fan_mode", {**climate, "fan_mode": value})
    return describe(u, await _states(client, u))


def demo_control(key: str, action: str, value) -> dict:
    """The same checks and routing as control(), applied to the sample states (DEMO=1 without
    Home Assistant)."""
    from .sources import demo
    demo.demo_heating()
    st = demo.DEMO_HEAT
    u = next((x for x in units() if x["key"] == key), None)
    if not u:
        raise Refused("unknown unit")
    now = describe(u, st)
    value = check(u, now, action, value)
    c = st.get(u["entity"]) if u["entity"] else None
    if action == "temp":
        if now["temp_via"].startswith("part:"):
            st[u["parts"][now["temp_via"][5:]]]["state"] = str(value)
        else:
            c["attributes"]["temperature"] = value
    elif action == "power":
        if now["power_via"] == "part":
            st[u["parts"]["power"]]["state"] = value
        else:
            if value == "off":
                c["attributes"]["last_mode"] = c["state"]
            c["state"] = "off" if value == "off" else (c["attributes"].get("last_mode") or "heat")
    elif action == "mode":
        c["state"] = value
    elif action == "fan":
        c["attributes"]["fan_mode"] = value
    return describe(u, st)
