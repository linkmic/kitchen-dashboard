"""Real-time departures from Entur's JourneyPlanner v3 (free, needs only an ET-Client-Name header)."""
from datetime import datetime

import httpx

from ..config import CONFIG, ENTUR_CLIENT, TZ

URL = "https://api.entur.io/journey-planner/v3/graphql"

QUERY = """
query ($id: String!) {
  stopPlace(id: $id) {
    name
    estimatedCalls(numberOfDepartures: 40, timeRange: 43200) {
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


async def fetch(client: httpx.AsyncClient) -> list[dict]:
    rows = CONFIG.get("buses", [])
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
        deps = []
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
            deps.append({
                "time": expected.strftime("%H:%M"),
                "minutes": int((expected - now).total_seconds() // 60),
                "line": code,
                "destination": c["destinationDisplay"]["frontText"],
                "realtime": c["realtime"],
                "late": int((expected - aimed).total_seconds() // 60),
                "cancelled": c["cancellation"],
            })
            if len(deps) >= per_row:
                break
        result.append({
            "label": row["label"],
            "lines": sorted(lines) or sorted({d["line"] for d in deps}),
            "departures": deps,
        })
    return result
