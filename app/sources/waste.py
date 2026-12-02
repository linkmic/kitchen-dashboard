"""Waste collection days (tømmekalender) from Min Renovasjon (Norkart), which Asker kommune uses.

The street address is private: it is read from WASTE_ADDRESS in .env (never from the repository),
looked up in Kartverket's address register to get the street code, and then the collection
calendar is fetched. Both lookups are cached; the calendar is refreshed a few times a day.
"""
import logging
import os
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

import httpx

from ..config import CONFIG, TZ, USER_AGENT

log = logging.getLogger(__name__)

GEONORGE = "https://ws.geonorge.no/adresser/v1/sok"
API = ("https://norkartrenovasjon.azurewebsites.net/proxyserver.ashx?server="
       "https://komteksky.norkart.no/MinRenovasjon.Api/api/")
# The public app key used by the Min Renovasjon app and Home Assistant's waste integrations.
APP_KEY = "AE13DEEC-804F-4615-A74E-B4FAC11F0A30"
REFRESH = 6 * 3600

_cache: dict = {"address": None, "types": {}, "calendar": [], "at": 0.0}
# Long Min Renovasjon names shortened for the screen.
SHORT_NAMES = {"Glass- og metallemballasje": "Glass/metall", "Plastemballasje": "Plast",
               "Hvitevarer/EE-avfall": "EE-avfall", "Mobil minigjenvinningsstasjon": "Minigjenvinning"}
WEEKDAYS = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]


async def _lookup_address(client: httpx.AsyncClient, text: str, kommune: str) -> dict:
    r = await client.get(GEONORGE, params={"sok": text, "kommunenummer": kommune, "treffPerSide": 1},
                         headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    hits = r.json().get("adresser", [])
    if not hits:
        raise RuntimeError("WASTE_ADDRESS was not found in Kartverket's address register")
    a = hits[0]
    return {"street": a["adressenavn"], "number": a["nummer"], "letter": a.get("bokstav") or "",
            "code": a["adressekode"], "kommune": a["kommunenummer"]}


async def _refresh(client: httpx.AsyncClient, text: str) -> None:
    kommune = str((CONFIG.get("waste") or {}).get("kommunenummer", "3203"))
    if not _cache["address"]:
        _cache["address"] = await _lookup_address(client, text, kommune)
    a = _cache["address"]
    headers = {"Kommunenr": str(a["kommune"]), "RenovasjonAppKey": APP_KEY, "User-Agent": USER_AGENT}
    if not _cache["types"]:
        r = await client.get(API + "fraksjoner", headers=headers)
        r.raise_for_status()
        _cache["types"] = {f["Id"]: f["Navn"] for f in r.json()}
    # The query string must sit inside the proxied URL, so it is built by hand.
    query = urlencode({"gatenavn": a["street"], "husnr": f'{a["number"]}{a["letter"]}', "gatekode": a["code"]})
    r = await client.get(API + "tommekalender?" + query, headers=headers)
    r.raise_for_status()
    _cache["calendar"] = r.json()
    _cache["at"] = time.time()


def shape(calendar: list[dict], types: dict, today: date, days: int = 21) -> list[dict]:
    by_day: dict[date, list[str]] = {}
    for entry in calendar:
        name = types.get(entry.get("FraksjonId"), "Avfall")
        name = SHORT_NAMES.get(name, name)
        for d in entry.get("Tommedatoer") or []:
            day = datetime.fromisoformat(d).date()
            if today <= day <= today + timedelta(days=days):
                by_day.setdefault(day, []).append(name)
    out = []
    for day in sorted(by_day):
        delta = (day - today).days
        out.append({
            "date": day.isoformat(),
            "when": "i dag" if delta == 0 else "i morgen" if delta == 1 else
                    f"{WEEKDAYS[day.weekday()]} {day.day}.{day.month}.",
            "days": delta,
            "types": sorted(set(by_day[day])),
        })
    return out


async def fetch(client: httpx.AsyncClient) -> dict | None:
    text = os.environ.get("WASTE_ADDRESS", "").strip()
    if not text:
        return None
    if time.time() - _cache["at"] >= REFRESH or not _cache["calendar"]:
        await _refresh(client, text)
    return {"next": shape(_cache["calendar"], _cache["types"], datetime.now(TZ).date())}
