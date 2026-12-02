"""Today's solar production from the inverters' lifetime energy counters.

    produced today = (sum of the counters now) − (sum of the counters at midnight)

Both numbers come from Home Assistant: the current states, and the states in force at midnight
from its history. Nothing is stored by this app; the midnight values are only kept in memory
until the next midnight so Home Assistant isn't asked every minute. If Home Assistant can't
provide them, today's production is shown as unknown rather than guessed.
"""
import logging
import time
from datetime import datetime, timedelta
from urllib.parse import quote

import httpx

from ..config import CONFIG, SECRETS, TZ

log = logging.getLogger(__name__)
RETRY_SECONDS = 300

# Midnight values for the current day, as Home Assistant reported them: {"date": ..., "kwh": {...}}
_midnight: dict = {}
_last_try = 0.0
# The last calculation, shown on /api/debug/solar.
DEBUG: dict = {}


def _to_kwh(value, unit: str | None) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    unit = (unit or "kWh").lower()
    return v / 1000 if unit == "wh" else v * 1000 if unit == "mwh" else v


def _entities() -> list[str]:
    return (CONFIG.get("home_assistant", {}).get("energy") or {}).get("solar_energy") or []


async def midnight_values(client: httpx.AsyncClient, entities: list[str], units: dict,
                          midnight: datetime) -> dict[str, float]:
    """Each counter's state in force at midnight, from Home Assistant's history.

    Home Assistant returns the state at the start of the period first (its timestamp is the
    start time). Should a counter have no recorded state before midnight, the first change
    after it is used instead; the counters don't move at night, so that is the same value."""
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    r = await client.get(
        f"{base}/api/history/period/{quote(midnight.isoformat())}",
        params={"filter_entity_id": ",".join(entities),
                "end_time": (midnight + timedelta(hours=12)).isoformat(),
                "significant_changes_only": "0", "minimal_response": "", "no_attributes": ""},
        headers={"Authorization": f"Bearer {SECRETS['ha_token']}"},
    )
    r.raise_for_status()
    out = {}
    for series in r.json():
        if not series:
            continue
        eid = series[0].get("entity_id")
        for point in series:
            v = _to_kwh(point.get("state"), units.get(eid))
            if v is not None:
                out[eid] = v
                DEBUG.setdefault("midnight_points", {})[eid] = {
                    "state": point.get("state"), "at": point.get("last_changed") or point.get("last_updated")}
                break
    return out


async def today(client: httpx.AsyncClient, states: dict) -> float | None:
    global _midnight, _last_try
    entities = _entities()
    if not entities:
        return None
    units = {e: states.get(e, {}).get("attributes", {}).get("unit_of_measurement") for e in entities}
    now_vals = {e: _to_kwh(states.get(e, {}).get("state"), units[e]) for e in entities}
    now = datetime.now(TZ)
    day = now.date().isoformat()
    DEBUG.update({"date": day, "counters_now_kwh": now_vals, "units": units})
    if any(v is None for v in now_vals.values()):
        DEBUG["problem"] = "a counter is unavailable right now"
        return None

    complete = _midnight.get("date") == day and all(e in _midnight.get("kwh", {}) for e in entities)
    if not complete and time.time() - _last_try >= RETRY_SECONDS:
        _last_try = time.time()
        DEBUG.pop("midnight_points", None)
        try:
            vals = await midnight_values(client, entities, units,
                                         now.replace(hour=0, minute=0, second=0, microsecond=0))
            _midnight = {"date": day, "kwh": vals}
            DEBUG.pop("problem", None)
        except httpx.HTTPError as e:
            log.warning("solar: could not read midnight values from Home Assistant (%s)", e)
            DEBUG["problem"] = f"history request failed: {str(e)[:160]}"
        complete = _midnight.get("date") == day and all(e in _midnight.get("kwh", {}) for e in entities)

    DEBUG["midnight_kwh"] = _midnight.get("kwh") if _midnight.get("date") == day else None
    if not complete:
        DEBUG.setdefault("problem", "Home Assistant has no midnight value for every counter")
        DEBUG["today_kwh"] = None
        return None
    per_inverter = {e: round(now_vals[e] - _midnight["kwh"][e], 3) for e in entities}
    result = round(max(0.0, sum(per_inverter.values())), 1)
    DEBUG.update({"per_inverter_today_kwh": per_inverter, "today_kwh": result})
    return result
