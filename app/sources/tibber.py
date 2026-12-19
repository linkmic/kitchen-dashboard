"""Electricity prices, from Home Assistant's Tibber integration or straight from Tibber.

Prices change once a day (tomorrow's are published around 13:00), so they are kept on disk and
only fetched when something is missing:
  - no prices for the current hour (first start, or after midnight without tomorrow's), or
  - after 13:00 without tomorrow's prices, at most every 30 minutes.
A rate-limit answer (HTTP 429) pauses fetching for as long as the server asks, or 30 minutes.
This keeps the dashboard to a handful of calls a day, so it never competes with Home
Assistant's own Tibber integration for the account's rate limit.

prices.source in config.yaml:
  homeassistant  ask Home Assistant (tibber.get_prices action): no second Tibber client at all
  tibber         call Tibber's API with TIBBER_TOKEN
"""
import json
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta

import httpx

from ..config import CONFIG, DATA_DIR, SECRETS, TZ

log = logging.getLogger(__name__)

URL = "https://api.tibber.com/v1-beta/gql"
QUERY = """
{ viewer { homes { currentSubscription { priceInfo {
  today { total level startsAt }
  tomorrow { total level startsAt }
} } } } }
"""
CACHE = DATA_DIR / "prices.json"
RETRY_MISSING_TOMORROW = 30 * 60
DEFAULT_BACKOFF = 30 * 60

CHEAP = {"VERY_CHEAP", "CHEAP"}
EXPENSIVE = {"EXPENSIVE", "VERY_EXPENSIVE"}
LEVEL_TEXT = {"VERY_CHEAP": "Svært billig", "CHEAP": "Billig", "NORMAL": "Normal",
              "EXPENSIVE": "Dyr", "VERY_EXPENSIVE": "Svært dyr"}


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


# ---------------------------------------------------------------- shaping

def _level(price: float, avg: float) -> str:
    """Tibber-like price level, for sources that don't provide one (Home Assistant)."""
    ratio = price / avg if avg else 1
    if ratio < 0.6:
        return "VERY_CHEAP"
    if ratio < 0.9:
        return "CHEAP"
    if ratio > 1.4:
        return "VERY_EXPENSIVE"
    if ratio > 1.15:
        return "EXPENSIVE"
    return "NORMAL"


def shape(points: list[dict], current: dict | None, now: datetime) -> dict:
    """Average to whole hours (Nord Pool trades in 15-minute slots) and keep the next 24 hours.
    points: [{"startsAt": iso, "total": kr/kWh, "level": optional}]"""
    by_hour = defaultdict(list)
    level_by_hour = {}
    for p in points:
        t = datetime.fromisoformat(p["startsAt"]).astimezone(TZ).replace(minute=0, second=0, microsecond=0)
        by_hour[t].append(p["total"])
        if p.get("level"):
            level_by_hour.setdefault(t, p["level"])
    if not by_hour:
        return {}
    avg_by_day = defaultdict(list)
    for t, v in by_hour.items():
        avg_by_day[t.date()].append(sum(v) / len(v))
    start = now.replace(minute=0, second=0, microsecond=0)
    hours = []
    for t, v in sorted(by_hour.items()):
        if t < start:
            continue
        price = sum(v) / len(v)
        day = avg_by_day[t.date()]
        level = level_by_hour.get(t) or _level(price, sum(day) / len(day))
        hours.append({"hour": t.strftime("%H"), "start": t.isoformat(), "price": price,
                      "level": level, "now": t == start})
    hours = hours[:24]
    if not hours:
        return {}
    for h in hours:
        h["kind"] = "cheap" if h["level"] in CHEAP else "expensive" if h["level"] in EXPENSIVE else "normal"
    if current is None:
        current = {"total": hours[0]["price"], "level": hours[0]["level"]}
    # Cheapest and dearest 3-hour windows ahead.
    windows = [(sum(h["price"] for h in hours[i:i + 3]) / 3, i) for i in range(max(1, len(hours) - 2))]
    lo, hi = min(windows), max(windows)

    def label(i):
        return f"{hours[i]['hour']}–{(int(hours[min(i + 2, len(hours) - 1)]['hour']) + 1) % 24:02d}"

    # Every hour from midnight today on (today and, after about 13:00, tomorrow), for the Strøm page.
    midnight = start.replace(hour=0)
    day = []
    for t, v in sorted(by_hour.items()):
        if t < midnight:
            continue
        price = sum(v) / len(v)
        d = avg_by_day[t.date()]
        level = level_by_hour.get(t) or _level(price, sum(d) / len(d))
        day.append({"hour": t.strftime("%H"), "start": t.isoformat(), "price": price, "level": level,
                    "kind": "cheap" if level in CHEAP else "expensive" if level in EXPENSIVE else "normal",
                    "now": t == start, "past": t < start, "tomorrow": t.date() > midnight.date()})

    return {
        "day": day[:48],
        "now": round(current["total"], 2),
        "level": current.get("level", "NORMAL"),
        "level_text": LEVEL_TEXT.get(current.get("level"), ""),
        "hours": hours,
        "max": max(h["price"] for h in hours),
        "cheapest": {"window": label(lo[1]), "price": round(lo[0], 2)},
        "dearest": {"window": label(hi[1]), "price": round(hi[0], 2)},
    }


# ---------------------------------------------------------------- cache

def _load() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"points": [], "last_attempt": 0, "blocked_until": 0}


def _save(cache: dict) -> None:
    CACHE.write_text(json.dumps(cache), encoding="utf-8")


def _covers(points: list[dict], moment: datetime) -> bool:
    for p in points:
        t = datetime.fromisoformat(p["startsAt"]).astimezone(TZ)
        if t <= moment < t + timedelta(hours=1):
            return True
    return False


def needs_fetch(cache: dict, now: datetime) -> bool:
    if time.time() < cache.get("blocked_until", 0):
        return False
    points = cache.get("points", [])
    if not _covers(points, now):
        return True
    tomorrow_noon = (now + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    if now.hour >= 13 and not _covers(points, tomorrow_noon):
        return time.time() - cache.get("last_attempt", 0) >= RETRY_MISSING_TOMORROW
    return False


# ---------------------------------------------------------------- sources

def _retry_after(r: httpx.Response) -> int:
    try:
        return max(60, int(r.headers.get("retry-after", "")))
    except ValueError:
        return DEFAULT_BACKOFF


async def _from_tibber(client: httpx.AsyncClient) -> list[dict]:
    r = await client.post(URL, json={"query": QUERY},
                          headers={"Authorization": f"Bearer {SECRETS['tibber_token']}"})
    if r.status_code == 429:
        raise RateLimited(_retry_after(r))
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        text = json.dumps(body["errors"]).lower()
        if "rate" in text or "too many" in text:
            raise RateLimited(DEFAULT_BACKOFF)
        raise RuntimeError(body["errors"][0].get("message", "Tibber error"))
    homes = body["data"]["viewer"]["homes"]
    info = next(h["currentSubscription"]["priceInfo"] for h in homes if h.get("currentSubscription"))
    return (info["today"] or []) + (info["tomorrow"] or [])


async def _from_homeassistant(client: httpx.AsyncClient, now: datetime) -> list[dict]:
    """Home Assistant's tibber.get_prices action, called through the REST API with a response."""
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    r = await client.post(
        f"{base}/api/services/tibber/get_prices?return_response",
        headers={"Authorization": f"Bearer {SECRETS['ha_token']}"},
        json={"start": start.isoformat(), "end": (start + timedelta(days=2)).isoformat()},
    )
    if r.status_code == 429:
        raise RateLimited(_retry_after(r))
    r.raise_for_status()
    body = r.json()
    response = body.get("service_response", body)
    homes = response.get("prices", {})
    if not homes:
        raise RuntimeError("Home Assistant returned no Tibber prices (is the Tibber integration set up?)")
    home = CONFIG.get("prices", {}).get("home") or next(iter(homes))
    return [{"startsAt": p["start_time"], "total": p["price"]} for p in homes[home]]


async def fetch(client: httpx.AsyncClient) -> dict | None:
    source = CONFIG.get("prices", {}).get("source", "homeassistant")
    if source == "homeassistant" and not SECRETS["ha_token"]:
        source = "tibber"
    if source == "tibber" and not SECRETS["tibber_token"]:
        return None
    now = datetime.now(TZ)
    cache = _load()
    if needs_fetch(cache, now):
        cache["last_attempt"] = time.time()
        try:
            points = await (_from_homeassistant(client, now) if source == "homeassistant" else _from_tibber(client))
            if points:
                cache["points"] = points
            cache["blocked_until"] = 0
        except RateLimited as e:
            cache["blocked_until"] = time.time() + e.retry_after
            log.warning("prices: rate limited by %s, pausing %d min", source, e.retry_after // 60)
        finally:
            _save(cache)
    if not cache.get("points"):
        if time.time() < cache.get("blocked_until", 0):
            raise RuntimeError("rate limited, waiting before trying again")
        return None
    return shape(cache["points"], None, now)
