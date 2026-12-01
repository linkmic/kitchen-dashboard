"""Electricity prices from Tibber's GraphQL API (personal token from developer.tibber.com)."""
from collections import defaultdict
from datetime import datetime

import httpx

from ..config import SECRETS, TZ

URL = "https://api.tibber.com/v1-beta/gql"
QUERY = """
{ viewer { homes { currentSubscription { priceInfo {
  current { total level startsAt }
  today { total level startsAt }
  tomorrow { total level startsAt }
} } } } }
"""
CHEAP = {"VERY_CHEAP", "CHEAP"}
EXPENSIVE = {"EXPENSIVE", "VERY_EXPENSIVE"}
LEVEL_TEXT = {"VERY_CHEAP": "Svært billig", "CHEAP": "Billig", "NORMAL": "Normal",
              "EXPENSIVE": "Dyr", "VERY_EXPENSIVE": "Svært dyr"}


def shape(points: list[dict], current: dict, now: datetime) -> dict:
    """Average to whole hours (Nord Pool now trades in 15-minute slots) and keep the next 24 hours."""
    by_hour = defaultdict(list)
    level_by_hour = {}
    for p in points:
        t = datetime.fromisoformat(p["startsAt"]).astimezone(TZ).replace(minute=0, second=0, microsecond=0)
        by_hour[t].append(p["total"])
        level_by_hour.setdefault(t, p.get("level", "NORMAL"))
    start = now.replace(minute=0, second=0, microsecond=0)
    hours = [{"hour": t.strftime("%H"), "start": t.isoformat(), "price": sum(v) / len(v),
              "level": level_by_hour[t], "now": t == start}
             for t, v in sorted(by_hour.items()) if t >= start][:24]
    if not hours:
        return {}
    for h in hours:
        h["kind"] = "cheap" if h["level"] in CHEAP else "expensive" if h["level"] in EXPENSIVE else "normal"
    # Cheapest and dearest 3-hour windows ahead.
    windows = [(sum(h["price"] for h in hours[i:i + 3]) / 3, i) for i in range(max(1, len(hours) - 2))]
    lo, hi = min(windows), max(windows)
    def label(i):
        return f"{hours[i]['hour']}–{(int(hours[min(i + 2, len(hours) - 1)]['hour']) + 1) % 24:02d}"
    return {
        "now": round(current["total"], 2),
        "level": current.get("level", "NORMAL"),
        "level_text": LEVEL_TEXT.get(current.get("level"), ""),
        "hours": hours,
        "max": max(h["price"] for h in hours),
        "cheapest": {"window": label(lo[1]), "price": round(lo[0], 2)},
        "dearest": {"window": label(hi[1]), "price": round(hi[0], 2)},
    }


async def fetch(client: httpx.AsyncClient) -> dict | None:
    if not SECRETS["tibber_token"]:
        return None
    r = await client.post(URL, json={"query": QUERY},
                          headers={"Authorization": f"Bearer {SECRETS['tibber_token']}"})
    r.raise_for_status()
    homes = r.json()["data"]["viewer"]["homes"]
    info = next(h["currentSubscription"]["priceInfo"] for h in homes if h.get("currentSubscription"))
    return shape((info["today"] or []) + (info["tomorrow"] or []), info["current"], datetime.now(TZ))
