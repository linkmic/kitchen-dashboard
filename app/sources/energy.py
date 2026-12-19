"""Hour by hour energy for today, and this month's highest hours, for the Strøm page.

Where the numbers come from (all from Home Assistant on the same machine):
  bought   the Tibber Pulse counter of energy bought since midnight (…_accumulated_consumption)
  sold     the Tibber Pulse counter of energy sold since midnight (…_accumulated_production)
  solar    the inverters' lifetime counters (home_assistant.energy.solar_energy in config.yaml)

Home Assistant's long-term statistics already hold how much each counter went up in every
5 minutes (and every hour), so today's hours are added up from those. They are read over Home
Assistant's websocket API, as its own energy dashboard does. Should a counter have no statistics,
today's hours are worked out from its recorded history instead (a heavier request).

    own solar used = solar − sold          used in the house = bought + own solar used

This month's highest hours of bought energy come from the hourly statistics; Norwegian grid rent
(kapasitetsledd) is set by the average of the three highest hours on three different days.
"""
import itertools
import json
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta
from urllib.parse import quote

import httpx

from ..config import CONFIG, SECRETS, TZ
from . import homeassistant

log = logging.getLogger(__name__)
SHORT_MONTHS = ["jan", "feb", "mar", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "des"]
# The last request, shown on /api/debug/energy.
DEBUG: dict = {}
_ids = itertools.count(1)


def _base() -> str:
    return CONFIG["home_assistant"]["url"].rstrip("/")


def _ws_url() -> str:
    b = _base()
    return ("wss://" + b[len("https://"):] if b.startswith("https://") else "ws://" + b.split("://", 1)[-1]) + "/api/websocket"


async def _statistics(requests: list[dict]) -> list[dict]:
    """Run recorder/statistics_during_period requests over one websocket connection."""
    import websockets   # installed with uvicorn[standard]

    async with websockets.connect(_ws_url(), open_timeout=10, close_timeout=5, max_size=2 ** 24) as ws:
        hello = json.loads(await ws.recv())
        if hello.get("type") == "auth_required":
            await ws.send(json.dumps({"type": "auth", "access_token": SECRETS["ha_token"]}))
            reply = json.loads(await ws.recv())
            if reply.get("type") != "auth_ok":
                raise RuntimeError(f"Home Assistant websocket login failed: {reply.get('message', reply.get('type'))}")
        out = []
        for req in requests:
            rid = next(_ids)
            await ws.send(json.dumps({"id": rid, "type": "recorder/statistics_during_period", **req}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == rid:
                    break
            if not msg.get("success"):
                raise RuntimeError(f"statistics request failed: {msg.get('error')}")
            out.append(msg.get("result") or {})
        return out


def _when(v) -> datetime:
    """A statistics timestamp: milliseconds (newer Home Assistant), seconds, or ISO text."""
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, TZ)
    return datetime.fromisoformat(str(v)).astimezone(TZ)


def _to_kwh(value, unit: str | None) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    unit = (unit or "kWh").lower()
    return v / 1000 if unit == "wh" else v * 1000 if unit == "mwh" else v


async def _history_by_hour(client: httpx.AsyncClient, entity: str, unit: str | None,
                           midnight: datetime, now: datetime) -> dict[int, float]:
    """Today's increase of one counter per hour, from its recorded states. A counter that drops
    (Tibber's reset at midnight) starts again from zero, as Home Assistant's statistics count it."""
    r = await client.get(
        f"{_base()}/api/history/period/{quote(midnight.isoformat())}",
        params={"filter_entity_id": entity, "end_time": now.isoformat(),
                "significant_changes_only": "0", "minimal_response": "", "no_attributes": ""},
        headers={"Authorization": f"Bearer {SECRETS['ha_token']}"}, timeout=60)
    r.raise_for_status()
    series = (r.json() or [[]])[0]
    out: dict[int, float] = defaultdict(float)
    prev = None
    for p in series:
        v = _to_kwh(p.get("state"), unit)
        if v is None:
            continue
        t = datetime.fromisoformat(p.get("last_changed") or p.get("last_updated")).astimezone(TZ)
        if prev is not None and t >= midnight:
            step = v - prev if v >= prev else v
            out[t.hour] += step
        prev = v
    return out


async def fetch(client: httpx.AsyncClient) -> dict | None:
    if not SECRETS["ha_token"]:
        return None
    energy = await homeassistant.resolve_energy(client)
    solar_ids = (CONFIG.get("home_assistant", {}).get("energy") or {}).get("solar_energy") or []
    series = {"bought": [energy["import_today"]] if energy.get("import_today") else [],
              "sold": [energy["export_today"]] if energy.get("export_today") else [],
              "solar": list(solar_ids)}
    all_ids = [e for ids in series.values() for e in ids]
    if not all_ids:
        return None
    now = datetime.now(TZ)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = midnight.replace(day=1)
    DEBUG.clear()
    DEBUG.update({"at": now.isoformat(timespec="seconds"), "entities": series})

    unit_kwh = {"energy": "kWh"}
    requests = [{"start_time": midnight.isoformat(), "end_time": now.isoformat(), "statistic_ids": all_ids,
                 "period": "5minute", "types": ["change"], "units": unit_kwh}]
    if series["bought"]:
        requests.append({"start_time": month_start.isoformat(), "end_time": now.isoformat(),
                         "statistic_ids": series["bought"], "period": "hour", "types": ["change"], "units": unit_kwh})
    today_stats, month_stats = {}, {}
    try:
        results = await _statistics(requests)
        today_stats = results[0]
        month_stats = results[1] if len(results) > 1 else {}
    except Exception as e:
        log.warning("energy: statistics over the websocket failed (%r); using history", e)
        DEBUG["statistics_error"] = repr(e)[:200]

    # Per entity: {hour: kWh}
    per_entity: dict[str, dict[int, float]] = {}
    DEBUG["source"] = {}
    for eid in all_ids:
        rows = today_stats.get(eid) or []
        if rows:
            hours: dict[int, float] = defaultdict(float)
            for row in rows:
                if row.get("change") is not None:
                    hours[_when(row["start"]).hour] += float(row["change"])
            per_entity[eid] = hours
            DEBUG["source"][eid] = f"statistics ({len(rows)} × 5 min)"
            continue
        try:
            st = await client.get(f"{_base()}/api/states/{eid}", headers={"Authorization": f"Bearer {SECRETS['ha_token']}"})
            unit = st.json().get("attributes", {}).get("unit_of_measurement") if st.status_code == 200 else None
            per_entity[eid] = await _history_by_hour(client, eid, unit, midnight, now)
            DEBUG["source"][eid] = "history"
        except Exception as e:
            log.warning("energy: no hourly data for %s (%r)", eid, e)
            DEBUG["source"][eid] = f"none: {repr(e)[:120]}"

    def total(kind: str, hour: int) -> float | None:
        got = [per_entity[e].get(hour, 0.0) for e in series[kind] if e in per_entity]
        return round(sum(got), 3) if got else None

    hours = []
    for h in range(24):
        start = midnight + timedelta(hours=h)
        future = start > now
        b, s, pv = (None, None, None) if future else (total("bought", h), total("sold", h), total("solar", h))
        own = max(0.0, (pv or 0) - (s or 0)) if pv is not None else None
        used = (b or 0) + (own or 0) if b is not None else None
        hours.append({"hour": f"{h:02d}", "start": start.isoformat(), "bought": b, "sold": s, "solar": pv,
                      "own": round(own, 3) if own is not None else None,
                      "used": round(used, 3) if used is not None else None,
                      "now": h == now.hour, "future": future})
    return {"date": midnight.date().isoformat(), "hours": hours, **shape_month(month_stats, series["bought"], now)}


def shape_month(month_stats: dict, bought_ids: list[str], now: datetime) -> dict:
    """This month's highest hour per day; the top three days (the basis of the capacity part of
    the grid rent) and today's highest hour so far."""
    by_hour: dict[datetime, float] = defaultdict(float)
    for eid in bought_ids:
        for row in month_stats.get(eid) or []:
            if row.get("change") is not None:
                by_hour[_when(row["start"])] += float(row["change"])
    if not by_hour:
        return {"month": None}
    # Hours the house can't physically have drawn (more than the main fuse allows, or negative) are
    # counter glitches, such as a meter reading that jumped: leave them out of the peaks.
    max_kw = (CONFIG.get("energy") or {}).get("max_kw")
    ignored = {t: kwh for t, kwh in by_hour.items() if kwh < 0 or (max_kw and kwh > float(max_kw))}
    DEBUG["ignored_hours"] = {t.isoformat(): round(kwh, 1) for t, kwh in sorted(ignored.items())}
    best_per_day: dict = {}
    for t, kwh in by_hour.items():
        if t in ignored:
            continue
        d = t.date()
        if d not in best_per_day or kwh > best_per_day[d][1]:
            best_per_day[d] = (t, kwh)
    top = sorted(best_per_day.values(), key=lambda x: -x[1])[:3]

    def label(t, kwh):
        return {"kw": round(kwh, 1), "day": f"{t.day}. {SHORT_MONTHS[t.month - 1]}",
                "hours": f"{t:%H}–{(t.hour + 1) % 24:02d}", "today": t.date() == now.date()}

    today = best_per_day.get(now.date())
    steps = (CONFIG.get("energy") or {}).get("capacity_steps") or []
    avg3 = round(sum(k for _, k in top) / len(top), 1) if top else None
    step = None
    if steps and avg3 is not None:
        lo = max([0] + [s for s in steps if s <= avg3])
        hi = min([s for s in steps if s > avg3], default=None)
        step = {"from": lo, "to": hi}
    return {"month": {"top": [label(t, k) for t, k in top], "avg3": avg3, "days": len(top), "step": step,
                      "today": label(*today) if today else None}}
