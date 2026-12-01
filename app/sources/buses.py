"""Real-time departures from Entur's JourneyPlanner v3 (free, needs only an ET-Client-Name header)."""
from datetime import datetime, timedelta

import httpx

from ..config import CONFIG, ENTUR_CLIENT, TZ

URL = "https://api.entur.io/journey-planner/v3/graphql"

QUERY = """
query ($id: String!) {
  stopPlace(id: $id) {
    name
    estimatedCalls(numberOfDepartures: 80, timeRange: 64800) {
      expectedDepartureTime
      aimedDepartureTime
      realtime
      cancellation
      destinationDisplay { frontText }
      quay { id }
      serviceJourney { line { publicCode } }
    }
  }
}
"""


async def fetch_morning(client: httpx.AsyncClient) -> list[dict]:
    """The morning screen's own rows (morning_buses in config), e.g. only the lines to work."""
    return await fetch(client, CONFIG.get("morning_buses") or CONFIG.get("buses", []))


async def fetch(client: httpx.AsyncClient, rows: list[dict] | None = None) -> list[dict]:
    rows = CONFIG.get("buses", []) if rows is None else rows
    per_row = CONFIG.get("bus_departures_per_row", 4)
    now = datetime.now(TZ)
    calls_by_stop: dict[str, list] = {}
    for stop in {row["stop"] for row in rows}:
        r = await client.post(URL, json={"query": QUERY, "variables": {"id": stop}},
                              headers={"ET-Client-Name": ENTUR_CLIENT})
        r.raise_for_status()
        calls_by_stop[stop] = r.json()["data"]["stopPlace"]["estimatedCalls"]

    result = []
    for row in rows:
        lines = set(row.get("lines") or [])
        walk = int(row.get("walk_minutes", 0))
        # "Tomorrow morning" = the next 06:00–09:30 window after now, for the evening and bedtime screens.
        morning_day = now.date() + timedelta(days=1) if now.hour >= 5 else now.date()
        deps, morning = [], []
        for c in calls_by_stop.get(row["stop"], []):
            if row.get("quay") and c["quay"]["id"] != row["quay"]:
                continue
            code = c["serviceJourney"]["line"]["publicCode"]
            if lines and code not in lines:
                continue
            expected = datetime.fromisoformat(c["expectedDepartureTime"]).astimezone(TZ)
            aimed = datetime.fromisoformat(c["aimedDepartureTime"]).astimezone(TZ)
            if expected < now:
                continue
            dep = {
                "time": expected.strftime("%H:%M"),
                "leave": (expected - timedelta(minutes=walk)).strftime("%H:%M"),
                "minutes": int((expected - now).total_seconds() // 60),
                "line": code,
                "destination": c["destinationDisplay"]["frontText"],
                "realtime": c["realtime"],
                "late": int((expected - aimed).total_seconds() // 60),
                "cancelled": c["cancellation"],
            }
            if len(deps) < per_row:
                deps.append(dep)
            if expected.date() == morning_day and (6, 0) <= (expected.hour, expected.minute) <= (9, 30) \
                    and len(morning) < per_row:
                morning.append(dep)
        result.append({
            "label": row["label"],
            "lines": sorted(lines) or sorted({d["line"] for d in deps}),
            "walk": walk,
            "departures": deps,
            "morning": morning,
        })
    return result
