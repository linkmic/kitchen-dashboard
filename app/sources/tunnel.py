"""Oslofjord tunnel status from Statens vegvesen's DATEX II v3 feed.

Access is free but needs a username and password: register at
https://www.vegvesen.no/fag/trafikk/trafikkdata/datex/ (DATEX II "Situation" publication).

The feed covers all of Norway, so we only keep situation records that mention the tunnel,
then decide whether any of them closes it now or later today.
"""
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, time, timedelta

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


DAY_NAMES = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
# "mellom 23:00 og 05:00", "fra kl. 23.00 til 05.00", "23:00-05:00"
WINDOW_TEXT = re.compile(r"(?:mellom|fra)?\s*(?:kl\.?\s*)?(\d{1,2})[:.](\d{2})\s*(?:og|til|-|–)\s*(?:kl\.?\s*)?(\d{1,2})[:.](\d{2})")


def _daily_windows(rec, comment: str) -> list[tuple]:
    """The hours a recurring closure applies each day, e.g. [(23:00, 23:59), (00:00, 05:30)], and
    which weekdays. Every recurring period in the message counts (Vegvesen often splits a night at
    midnight); without any, the hours are read from the message text."""
    starts = [n.text for n in rec.iter() if _local(n.tag) == "startTimeOfPeriod" and n.text]
    ends = [n.text for n in rec.iter() if _local(n.tag) == "endTimeOfPeriod" and n.text]
    days = {DAY_NAMES[n.text.strip().lower()] for n in rec.iter()
            if _local(n.tag) == "applicableDay" and n.text and n.text.strip().lower() in DAY_NAMES}
    out = []
    for st, en in zip(starts, ends):
        try:
            out.append((time.fromisoformat(st[:8]), time.fromisoformat(en[:8]), days))
        except ValueError:
            pass
    if out:
        return out
    m = WINDOW_TEXT.search(comment or "")
    if m:
        h1, m1, h2, m2 = (int(x) for x in m.groups())
        if h1 < 24 and h2 < 24:
            return [(time(h1, m1), time(h2, m2), days)]
    return []


def _occurrences(e, now: datetime):
    """The concrete closure periods around now: one per day and window for a recurring closure,
    or the whole validity period for a one-off closure."""
    if not e["windows"]:
        yield (e["start"] or now - timedelta(days=1)), (e["end"] or now + timedelta(days=365))
        return
    for st, en, days in e["windows"]:
        for offset in (-1, 0, 1, 2):
            day = (now + timedelta(days=offset)).date()
            if days and day.weekday() not in days:
                continue
            begin = datetime.combine(day, st, now.tzinfo)
            finish = datetime.combine(day + timedelta(days=1) if en <= st else day, en, now.tzinfo)
            if e["start"] and finish <= e["start"]:
                continue
            if e["end"] and begin >= e["end"]:
                continue
            yield max(begin, e["start"]) if e["start"] else begin, min(finish, e["end"]) if e["end"] else finish


def _merge(periods: list[tuple]) -> list[tuple]:
    """Join periods that follow straight on (a gap of up to 2 minutes, e.g. 23:59 → 00:00)."""
    merged = []
    for begin, finish in sorted(periods):
        if merged and begin <= merged[-1][1] + timedelta(minutes=2):
            merged[-1] = (merged[-1][0], max(merged[-1][1], finish))
        else:
            merged.append((begin, finish))
    return merged


# What the last classification read from Vegvesen's messages, shown on /api/debug/tunnel.
DEBUG: dict = {}


def _situation_id(rec) -> str | None:
    return rec.get("id") or next((v for k, v in rec.attrib.items() if _local(k) == "id"), None)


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
        comment = _comment(rec)
        kind = "closed" if any(w in text for w in CLOSED_WORDS) else \
               "convoy" if any(w in text for w in CONVOY_WORDS) else "info"
        events.append({"kind": kind, "start": start, "end": end, "comment": comment,
                       "windows": _daily_windows(rec, comment), "id": _situation_id(rec)})
    DEBUG.clear()
    DEBUG["read_at"] = now.isoformat()
    DEBUG["messages"] = [{
        "id": e["id"], "kind": e["kind"],
        "valid_from": e["start"].isoformat() if e["start"] else None,
        "valid_to": e["end"].isoformat() if e["end"] else None,
        "daily_hours": [f"{st:%H:%M}–{en:%H:%M}" + (f" (days {sorted(d)})" if d else "") for st, en, d in e["windows"]],
        "text": e["comment"],
        "periods_around_now": [f"{b:%a %d.%m %H:%M} – {f:%a %d.%m %H:%M}" for b, f in _occurrences(e, now)],
    } for e in events]

    def fmt(t):
        return t.strftime("%H:%M") if t else "?"

    for kind, status_text in (("closed", "STENGT"), ("convoy", "KOLONNE")):
        of_kind = [e for e in events if e["kind"] == kind]
        for begin, finish in _merge([o for e in of_kind for o in _occurrences(e, now)]):
            if begin <= now < finish:
                # detail stays short for the screen; Vegvesen's full message is kept as comment
                return {"status": kind, "title": status_text,
                        "detail": f"til {fmt(finish)}" if finish - now < timedelta(days=2) else "",
                        "comment": of_kind[0]["comment"][:200]}
    closures = _merge([o for e in events if e["kind"] == "closed" for o in _occurrences(e, now)])
    upcoming = [(b, f) for b, f in closures if now < b < now + timedelta(hours=18)]
    if upcoming:
        begin, finish = upcoming[0]
        at_night = begin.hour >= 18 or begin.hour < 6
        return {"status": "planned", "title": "ÅPEN",
                "detail": f"{'Stengt i natt' if at_night else 'Stengt'} {fmt(begin)}–{fmt(finish)}"}
    return {"status": "open", "title": "ÅPEN", "detail": "Ingen meldte stengninger"}


async def fetch(client: httpx.AsyncClient) -> dict | None:
    if not SECRETS["vegvesen_user"]:
        return None
    r = await client.get(URL, auth=(SECRETS["vegvesen_user"], SECRETS["vegvesen_password"]), timeout=60)
    r.raise_for_status()
    result = classify(r.content, datetime.now(TZ))
    result["name"] = CONFIG["tunnel"]["name"]
    return result
