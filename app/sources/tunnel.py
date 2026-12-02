"""Oslofjord tunnel status from Statens vegvesen's DATEX II v3 feed.

Access is free but needs a username and password: register at
https://www.vegvesen.no/fag/trafikk/trafikkdata/datex/ (DATEX II "Situation" publication).

The feed covers all of Norway, so we only keep situation records that mention the tunnel,
then decide whether any of them closes it now or later today.
"""
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

import httpx

from ..config import CONFIG, SECRETS, TZ

log = logging.getLogger(__name__)
URL = "https://datex-server-get-v3-1.atlas.vegvesen.no/datexapi/GetSituation/pullsnapshotdata"

CLOSED_WORDS = ("roadclosed", "carriagewayclosures", "stengt", "closed")
CONVOY_WORDS = ("convoy", "kolonne")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _texts(el) -> str:
    parts = []
    for node in el.iter():
        if node.text and node.text.strip():
            parts.append(node.text.strip())
        for k, v in node.attrib.items():
            if _local(k) == "type":
                parts.append(v)
    return " ".join(parts)


def _time(el, name):
    for node in el.iter():
        if _local(node.tag) == name and node.text:
            return datetime.fromisoformat(node.text.replace("Z", "+00:00")).astimezone(TZ)
    return None


def _comment(el) -> str:
    for node in el.iter():
        if _local(node.tag) in ("generalPublicComment", "comment"):
            for v in node.iter():
                if _local(v.tag) == "value" and v.text and (v.get("lang") in (None, "no", "nob", "nb")):
                    return v.text.strip()
    return ""


def classify(xml_bytes: bytes, now: datetime) -> dict:
    words = [w.lower() for w in CONFIG["tunnel"]["match"]]
    events = []
    root = ET.fromstring(xml_bytes)
    for rec in root.iter():
        if _local(rec.tag) != "situationRecord":
            continue
        text = _texts(rec).lower()
        if not any(w in text for w in words):
            continue
        start = _time(rec, "overallStartTime")
        end = _time(rec, "overallEndTime")
        if end and end < now:
            continue
        kind = "closed" if any(w in text for w in CLOSED_WORDS) else \
               "convoy" if any(w in text for w in CONVOY_WORDS) else "info"
        events.append({"kind": kind, "start": start, "end": end, "comment": _comment(rec)})

    def active(e):
        return (e["start"] is None or e["start"] <= now)

    def fmt(t):
        return t.strftime("%H:%M") if t else "?"

    for kind, status_text in (("closed", "STENGT"), ("convoy", "KOLONNE")):
        live = [e for e in events if e["kind"] == kind and active(e)]
        if live:
            e = live[0]
            # detail stays short for the screen; Vegvesen's full message is kept as comment
            return {"status": kind, "title": status_text,
                    "detail": f"til {fmt(e['end'])}" if e["end"] else "",
                    "comment": e["comment"][:200]}
    upcoming = sorted((e for e in events if e["kind"] == "closed" and e["start"]
                       and e["start"] < now + timedelta(hours=18)), key=lambda e: e["start"])
    if upcoming:
        e = upcoming[0]
        return {"status": "planned", "title": "ÅPEN",
                "detail": f"Stengt {fmt(e['start'])}–{fmt(e['end'])}"}
    return {"status": "open", "title": "ÅPEN", "detail": "Ingen meldte stengninger"}


async def fetch(client: httpx.AsyncClient) -> dict | None:
    if not SECRETS["vegvesen_user"]:
        return None
    r = await client.get(URL, auth=(SECRETS["vegvesen_user"], SECRETS["vegvesen_password"]), timeout=60)
    r.raise_for_status()
    result = classify(r.content, datetime.now(TZ))
    result["name"] = CONFIG["tunnel"]["name"]
    return result
