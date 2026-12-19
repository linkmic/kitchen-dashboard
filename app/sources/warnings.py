"""Weather warnings (farevarsler) from MET Norway's MetAlerts, for the home's coordinates.

Only land warnings by default (snow, ice, wind, rain, flood, landslide, forest fire …). Marine
warnings (kuling for fjord and coast areas) are left out unless weather_warnings.marine is true.
"""
from datetime import datetime

import httpx

from ..config import CONFIG, TZ, USER_AGENT
from .httpcache import get_json

URL = "https://api.met.no/weatherapi/metalerts/2.0/current.json"
COLOUR = {"yellow": "Gult", "orange": "Oransje", "red": "Rødt"}
DAYS = ["man", "tir", "ons", "tor", "fre", "lør", "søn"]


def _when(t: datetime, now: datetime) -> str:
    days = (t.date() - now.date()).days
    day = "" if days == 0 else "i morgen " if days == 1 else f"{DAYS[t.weekday()]} "
    return f"{day}{t:%H:%M}"


def shape(doc: dict, now: datetime, marine: bool = False) -> list[dict]:
    out = []
    for f in doc.get("features", []):
        p = f.get("properties", {})
        if p.get("geographicDomain") == "marine" and not marine:
            continue
        # awareness_level looks like "2; yellow; Moderate"
        parts = [s.strip() for s in (p.get("awareness_level") or "").split(";")]
        colour = parts[1] if len(parts) > 1 else ""
        interval = ((f.get("when") or {}).get("interval") or []) + [None, None]
        start, end = [datetime.fromisoformat(t).astimezone(TZ) if t else None for t in interval[:2]]
        if end and end <= now:
            continue
        name = (p.get("eventAwarenessName") or p.get("event") or "farevarsel").lower()
        when = f"fra {_when(start, now)}" if start and start > now else f"til {_when(end, now)}" if end else ""
        out.append({
            "colour": colour,
            "name": name,
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
            "text": f"{COLOUR.get(colour, 'Farevarsel')} farevarsel: {name} {when}".strip(),
            "description": p.get("description", ""),
            "level": "alert" if colour in ("orange", "red") else "warn",
        })
    # most severe first, then the soonest
    rank = {"red": 0, "orange": 1, "yellow": 2}
    return sorted(out, key=lambda w: (rank.get(w["colour"], 3), w["start"] or ""))


async def fetch(client: httpx.AsyncClient) -> list[dict]:
    loc = CONFIG["location"]
    cfg = CONFIG.get("weather_warnings") or {}
    # MET's terms: at most 4 decimals in coordinates, and respect Expires / If-Modified-Since.
    doc = await get_json(client, URL, {"lat": round(loc["lat"], 4), "lon": round(loc["lon"], 4), "lang": "no"},
                         {"User-Agent": USER_AGENT})
    return shape(doc, datetime.now(TZ), bool(cfg.get("marine")))
