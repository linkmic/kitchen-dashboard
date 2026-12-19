"""Heating page: heat pumps (Sensibo) and panel heaters (Mill), through Home Assistant's climate
entities.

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
            "medium_high": "Høy−", "high": "Høy", "strong": "Maks", "max": "Maks"}
ACTION_TEXT = {"heating": "varmer", "cooling": "kjøler", "idle": "venter", "fan": "vifte", "drying": "tørker",
               "off": "av"}


def _cfg() -> dict:
    return CONFIG.get("heating") or {}


def units() -> list[dict]:
    """Configured units in page order: [{room, label, entity, tibber}]."""
    out = []
    for room in _cfg().get("rooms") or []:
        for u in room.get("units") or []:
            out.append({"room": room["name"], "label": u.get("label", ""), "entity": u["entity"],
                        "tibber": bool(u.get("tibber"))})
    return out


def _limits(a: dict) -> tuple[float, float, float]:
    cfg = _cfg()
    lo = max(float(cfg.get("min_temp", 5)), float(a.get("min_temp") or 5))
    hi = min(float(cfg.get("max_temp", 28)), float(a.get("max_temp") or 35))
    return lo, hi, float(a.get("target_temp_step") or 0.5)


def describe(u: dict, s: dict | None) -> dict:
    """A unit as the page shows it, from its Home Assistant state."""
    if not s or s.get("state") in ("unavailable", "unknown", None):
        return {**u, "available": False}
    a = s.get("attributes", {})
    lo, hi, step = _limits(a)
    modes = [m for m in MODE_ORDER if m in (a.get("hvac_modes") or [])]
    return {
        **u, "available": True,
        "on": s["state"] != "off", "mode": s["state"], "mode_text": MODE_TEXT.get(s["state"], s["state"]),
        # Heat/off only (Mill): on/off says it all, no mode buttons.
        "modes": [{"key": m, "text": MODE_TEXT.get(m, m)} for m in modes] if len(modes) > 1 else [],
        "fan": a.get("fan_mode"),
        "fans": [{"key": f, "text": FAN_TEXT.get(f, f.capitalize())} for f in (a.get("fan_modes") or [])],
        "current": a.get("current_temperature"), "target": a.get("temperature"),
        "action": ACTION_TEXT.get(a.get("hvac_action") or "", ""),
        "min": lo, "max": hi, "step": step,
    }


def read(states: dict) -> list[dict]:
    return [describe(u, states.get(u["entity"])) for u in units()]


class Refused(ValueError):
    pass


async def _service(client: httpx.AsyncClient, service: str, data: dict) -> None:
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    r = await client.post(f"{base}/api/services/climate/{service}", json=data, timeout=30,
                          headers={"Authorization": f"Bearer {SECRETS['ha_token']}"})
    r.raise_for_status()


async def state(client: httpx.AsyncClient, entity: str) -> dict | None:
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    r = await client.get(f"{base}/api/states/{entity}", headers={"Authorization": f"Bearer {SECRETS['ha_token']}"})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


async def control(client: httpx.AsyncClient, entity: str, action: str, value) -> dict:
    """Change one setting on one configured unit; returns the unit as it is afterwards."""
    u = next((x for x in units() if x["entity"] == entity), None)
    if not u:
        raise Refused("unknown unit")
    now = describe(u, await state(client, entity))
    if not now["available"]:
        raise Refused("the unit is not available in Home Assistant")
    target = {"entity_id": entity}
    if action == "temp":
        try:
            t = float(value)
        except (TypeError, ValueError):
            raise Refused("temperature must be a number")
        t = round(round(t / now["step"]) * now["step"], 1)
        if not now["min"] <= t <= now["max"]:
            raise Refused(f"temperature must be {now['min']}–{now['max']} °C")
        await _service(client, "set_temperature", {**target, "temperature": t})
    elif action == "power":
        if value not in ("on", "off"):
            raise Refused("power must be on or off")
        if value == "off":
            await _service(client, "turn_off", target)
        else:
            try:
                await _service(client, "turn_on", target)
            except httpx.HTTPStatusError:   # units without turn_on: back to heating
                await _service(client, "set_hvac_mode", {**target, "hvac_mode": "heat"})
    elif action == "mode":
        if value not in [m["key"] for m in now["modes"]]:
            raise Refused("mode not offered by this unit")
        await _service(client, "set_hvac_mode", {**target, "hvac_mode": value})
    elif action == "fan":
        if value not in [f["key"] for f in now["fans"]]:
            raise Refused("fan speed not offered by this unit")
        await _service(client, "set_fan_mode", {**target, "fan_mode": value})
    else:
        raise Refused("unknown action")
    return describe(u, await state(client, entity))


def demo_control(entity: str, action: str, value) -> dict:
    """The same checks as control(), applied to the sample units (DEMO=1 without Home Assistant)."""
    from .sources import demo
    demo.demo_heating()
    u = next((x for x in units() if x["entity"] == entity), None)
    st = demo.DEMO_HEAT.get(entity)
    if not u or not st:
        raise Refused("unknown unit")
    now, a = describe(u, st), st["attributes"]
    if action == "temp":
        t = round(round(float(value) / now["step"]) * now["step"], 1)
        if not now["min"] <= t <= now["max"]:
            raise Refused(f"temperature must be {now['min']}–{now['max']} °C")
        a["temperature"] = t
    elif action == "power" and value in ("on", "off"):
        st["state"] = "off" if value == "off" else (a.get("last_mode") or "heat")
        if value == "off":
            a["last_mode"] = now["mode"]
    elif action == "mode" and value in [m["key"] for m in now["modes"]]:
        st["state"] = value
    elif action == "fan" and value in [f["key"] for f in now["fans"]]:
        a["fan_mode"] = value
    else:
        raise Refused("not allowed")
    return describe(u, st)
