"""Driving times on named routes (e.g. E18 Asker → Oslo) from Statens vegvesen's DATEX II
travel time publications. Uses the same account as the tunnel (VEGVESEN_USER/PASSWORD).

Two feeds: the route list (names, fetched once a day) and the current travel times (every few
minutes). Routes are chosen in config by words in their names; /api/debug/routes lists them.

Vegvesen has marked these publications for retirement; if they are switched off this source
simply shows nothing until it is moved to the replacement service.
"""
import logging
import time
import xml.etree.ElementTree as ET

import httpx

from ..config import CONFIG, SECRETS

log = logging.getLogger(__name__)
BASE = "https://datex-server-get-v3-1.atlas.vegvesen.no/datexapi/"
LOCATIONS = BASE + "GetPredefinedTravelTimeLocations/pullsnapshotdata"
DATA = BASE + "GetTravelTimeData/pullsnapshotdata"

_names: dict[str, str] = {}
_names_at = 0.0


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _first_text(el, name):
    for node in el.iter():
        if _local(node.tag) == name and node.text and node.text.strip():
            return node.text.strip()
    return None


def parse_locations(xml: bytes) -> dict[str, str]:
    names = {}
    for el in ET.fromstring(xml).iter():
        if _local(el.tag) in ("predefinedLocation", "predefinedItinerary", "predefinedLocationReference") and el.get("id"):
            name = _first_text(el, "value")
            if name:
                names[el.get("id")] = name
    return names


def _duration(el, name):
    for node in el.iter():
        if _local(node.tag) == name:
            d = _first_text(node, "duration")
            try:
                return float(d) if d is not None else None
            except ValueError:
                return None
    return None


def parse_data(xml: bytes) -> dict[str, dict]:
    out = {}
    for el in ET.fromstring(xml).iter():
        if _local(el.tag) not in ("elaboratedData", "physicalQuantity"):
            continue
        ref = None
        for node in el.iter():
            if _local(node.tag) in ("predefinedLocationReference", "predefinedItineraryReference",
                                    "locationReference") and node.get("id"):
                ref = node.get("id")
                break
        now = _duration(el, "travelTime")
        if ref and now is not None:
            out[ref] = {"now": now,
                        "normal": _duration(el, "normallyExpectedTravelTime") or _duration(el, "freeFlowTravelTime")}
    return out


def _auth():
    return (SECRETS["vegvesen_user"], SECRETS["vegvesen_password"])


async def route_names(client: httpx.AsyncClient) -> dict[str, str]:
    global _names, _names_at
    if not _names or time.time() - _names_at > 24 * 3600:
        r = await client.get(LOCATIONS, auth=_auth(), timeout=60)
        r.raise_for_status()
        _names = parse_locations(r.content)
        _names_at = time.time()
    return _names


async def fetch(client: httpx.AsyncClient) -> list[dict] | None:
    routes = (CONFIG.get("travel_time") or {}).get("routes") or []
    if not SECRETS["vegvesen_user"] or not routes:
        return None
    names = await route_names(client)
    r = await client.get(DATA, auth=_auth(), timeout=60)
    r.raise_for_status()
    data = parse_data(r.content)
    out = []
    for route in routes:
        if route.get("ids"):
            # A trip made of consecutive Vegvesen routes, e.g. Holmen–Sandvika + Sandvika–Strand.
            parts = [data.get(str(i)) for i in route["ids"]]
            if not all(parts):
                out.append({"label": route["label"], "minutes": None})
                continue
            now_s = sum(p["now"] for p in parts)
            normal_s = sum(p["normal"] for p in parts) if all(p["normal"] for p in parts) else None
            minutes = round(now_s / 60)
            normal = round(normal_s / 60) if normal_s else None
            out.append({"label": route["label"], "minutes": minutes, "normal": normal,
                        "delay": (minutes - normal) if normal else None,
                        "name": " + ".join(names.get(str(i), str(i)) for i in route["ids"])})
            continue
        ids = [route["id"]] if route.get("id") else [
            i for i, n in names.items() if all(w.lower() in n.lower() for w in route.get("match", []))]
        hit = next((i for i in ids if i in data), None)
        if not hit:
            out.append({"label": route["label"], "minutes": None})
            continue
        d = data[hit]
        minutes = round(d["now"] / 60)
        normal = round(d["normal"] / 60) if d["normal"] else None
        out.append({"label": route["label"], "minutes": minutes, "normal": normal,
                    "delay": (minutes - normal) if normal else None, "name": names.get(hit, hit)})
    return out
