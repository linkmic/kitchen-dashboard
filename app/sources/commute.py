"""The trip to work on the next workday, from Entur's journey planner: the latest departures
that arrive by commute.arrive_by (e.g. at Oksenøyveien before 09:00), with leave-by times.
Walking to the stop is included, from commute.from (default: location in config)."""
from datetime import datetime, timedelta

import httpx

from ..config import CONFIG, ENTUR_CLIENT, TZ

URL = "https://api.entur.io/journey-planner/v3/graphql"
QUERY = """
query ($from: Location!, $to: Location!, $dt: DateTime!, $n: Int!) {
  trip(from: $from, to: $to, dateTime: $dt, arriveBy: true, numTripPatterns: $n, walkSpeed: 1.3) {
    tripPatterns {
      expectedStartTime expectedEndTime duration
      legs {
        mode expectedStartTime expectedEndTime
        fromPlace { name } toPlace { name }
        line { publicCode }
      }
    }
  }
}"""
DAYS = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]


def next_workday(now: datetime, arrive_hhmm: tuple[int, int] = (9, 0)) -> datetime:
    """The next workday morning still ahead: today until the arrival time, otherwise tomorrow,
    skipping weekends (Friday evening plans for Monday)."""
    day = now.date() if (now.hour, now.minute) < arrive_hhmm else now.date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime.combine(day, datetime.min.time(), TZ)


def _t(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(TZ).strftime("%H:%M")


async def fetch(client: httpx.AsyncClient) -> dict | None:
    cfg = CONFIG.get("commute") or {}
    if not cfg.get("to"):
        return None
    now = datetime.now(TZ)
    hh, mm = (int(x) for x in str(cfg.get("arrive_by", "09:00")).split(":"))
    day = next_workday(now, (hh, mm))
    arrive = day.replace(hour=hh, minute=mm)
    src = cfg.get("from") or {"lat": CONFIG["location"]["lat"], "lon": CONFIG["location"]["lon"]}
    variables = {
        "from": {"coordinates": {"latitude": src["lat"], "longitude": src["lon"]}, "name": "Hjemme"},
        "to": {"place": cfg["to"], "name": cfg.get("label", "Jobb")},
        "dt": arrive.isoformat(),
        "n": int(cfg.get("options", 3)) + 1,
    }
    r = await client.post(URL, json={"query": QUERY, "variables": variables}, headers={"ET-Client-Name": ENTUR_CLIENT})
    r.raise_for_status()
    trips = []
    for p in r.json()["data"]["trip"]["tripPatterns"]:
        rides = [l for l in p["legs"] if l["mode"] != "foot"]
        if not rides or datetime.fromisoformat(p["expectedEndTime"]) > arrive:
            continue
        first = rides[0]
        trips.append({
            "leave": _t(p["expectedStartTime"]),
            "depart": _t(first["expectedStartTime"]),
            "stop": first["fromPlace"]["name"],
            "lines": " + ".join(l["line"]["publicCode"] for l in rides if l.get("line")),
            "changes": len(rides) - 1,
            "arrive": _t(p["expectedEndTime"]),
            "minutes": round(p["duration"] / 60),
        })
    trips.sort(key=lambda t: t["depart"], reverse=True)       # latest first: the one you can still catch
    trips = trips[: int(cfg.get("options", 3))]
    delta = (day.date() - now.date()).days
    return {
        "label": cfg.get("label", "Jobb"),
        "arrive_by": f"{hh:02d}:{mm:02d}",
        "day": "i morgen" if delta == 1 else "i dag" if delta == 0 else DAYS[day.weekday()],
        "trips": trips,
    }
