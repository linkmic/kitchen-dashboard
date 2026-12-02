"""Today's solar production from the inverters' lifetime energy counters.

The counters only ever grow, so production today = (sum of counters now) - (sum at midnight).
The midnight value comes from Home Assistant's history, so it is right even if the dashboard
was restarted during the day. If history isn't available, the first reading seen today is used
and kept on disk, which can undercount the hours before that first reading.
"""
import json
import logging
import time
from datetime import datetime, timedelta

from urllib.parse import quote

import httpx

from ..config import CONFIG, DATA_DIR, SECRETS, TZ

log = logging.getLogger(__name__)
BASELINE_FILE = DATA_DIR / "solar_baseline.json"
# The last calculation, shown on /api/debug/solar.
DEBUG: dict = {}


def _to_kwh(value, unit: str | None) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    unit = (unit or "kWh").lower()
    return v / 1000 if unit == "wh" else v * 1000 if unit == "mwh" else v


def counters_now(states: dict, entities: list[str]) -> tuple[float | None, dict]:
    """Sum of the counters in kWh (None if any is unavailable), and each one's unit."""
    total, units = 0.0, {}
    for e in entities:
        s = states.get(e)
        if not s:
            return None, units
        units[e] = s.get("attributes", {}).get("unit_of_measurement")
        v = _to_kwh(s.get("state"), units[e])
        if v is None:
            return None, units
        total += v
    return total, units


def _load() -> dict:
    try:
        return json.loads(BASELINE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    BASELINE_FILE.write_text(json.dumps(d))


async def _midnight_from_history(client: httpx.AsyncClient, entities: list[str], units: dict,
                                 midnight: datetime, now: datetime) -> float | None:
    """Each counter's first value of the day from Home Assistant's history (midnight up to now).
    That is the state in force at midnight, or, if Home Assistant leaves that out, the first
    change after it; the counters don't move at night, so both give the night-time value."""
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    r = await client.get(
        f"{base}/api/history/period/{quote(midnight.isoformat())}",
        params={"filter_entity_id": ",".join(entities), "end_time": now.isoformat(),
                "minimal_response": "", "no_attributes": ""},
        headers={"Authorization": f"Bearer {SECRETS['ha_token']}"},
    )
    r.raise_for_status()
    firsts = {}
    for series in r.json():
        if not series:
            continue
        eid = series[0].get("entity_id")
        for point in series:
            v = _to_kwh(point.get("state"), units.get(eid))
            if v is not None:
                firsts[eid] = v
                break
    DEBUG["history_firsts"] = firsts
    return sum(firsts.values()) if all(e in firsts for e in entities) else None


async def today(client: httpx.AsyncClient, states: dict) -> float | None:
    entities = (CONFIG.get("home_assistant", {}).get("energy") or {}).get("solar_energy") or []
    if not entities:
        return None
    now_kwh, units = counters_now(states, entities)
    if now_kwh is None:
        return None
    now = datetime.now(TZ)
    day = now.date().isoformat()
    saved = _load()
    retry_due = time.time() - saved.get("tried", 0) > 1800
    if saved.get("date") != day or (saved.get("source") != "history" and retry_due):
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            base = await _midnight_from_history(client, entities, units, midnight, now)
        except httpx.HTTPError as e:
            log.warning("solar: no history for midnight (%s)", e)
            DEBUG["history_error"] = str(e)[:200]
            base = None
        if base is not None:
            saved = {"date": day, "baseline": base, "source": "history"}
        elif saved.get("date") != day:
            saved = {"date": day, "baseline": now_kwh, "source": "first reading"}
        saved["tried"] = time.time()
        _save(saved)
    result = round(max(0.0, now_kwh - saved["baseline"]), 1)
    DEBUG.update({"counters_now_kwh": round(now_kwh, 3), "units": units, "baseline_kwh": round(saved["baseline"], 3),
                  "baseline_source": saved["source"], "baseline_date": saved["date"], "today_kwh": result})
    # A counter can be reset or replaced; never show a negative production.
    return result
