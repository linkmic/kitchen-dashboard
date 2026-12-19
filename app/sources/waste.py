"""Waste collection days (tømmekalender) from Min Renovasjon (Norkart), which Asker kommune uses.

The street address is private: it is read from WASTE_ADDRESS in .env (never from the repository),
looked up in Kartverket's address register to get the street code, and then the collection
calendar is fetched. Both lookups are cached; the calendar is refreshed a few times a day.
"""
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

import httpx

from ..config import CONFIG, TZ, USER_AGENT

log = logging.getLogger(__name__)

GEONORGE = "https://ws.geonorge.no/adresser/v1/sok"
# Norkart moved the app's proxy here in 2026 (the old norkartrenovasjon.azurewebsites.net redirects).
API = ("https://minrenovasjonweb.api.nkprod.no/proxyserver.ashx?server="
       "https://komteksky.norkart.no/MinRenovasjon.Api/api/")
# The public app key used by the Min Renovasjon app and Home Assistant's waste integrations.
APP_KEY = "AE13DEEC-804F-4615-A74E-B4FAC11F0A30"
REFRESH = 6 * 3600

_cache: dict = {"address": None, "types": {}, "calendar": [], "at": 0.0}
# Long Min Renovasjon names shortened for the screen.
SHORT_NAMES = {"Glass- og metallemballasje": "Glass/metall", "Plastemballasje": "Plast",
               "Hvitevarer/EE-avfall": "EE-avfall", "Mobil minigjenvinningsstasjon": "Minigjenvinning"}
# Short, so the date fits beside all four types in the status bar: "ons 23.12".
WEEKDAYS = ["man", "tir", "ons", "tor", "fre", "lør", "søn"]


def parse_address(text: str) -> dict:
    """'Storgata 12B, 3470 Slemmestad' -> street, number, letter and postcode. Kartverket's free-text
    search finds nothing when the postcode is included, and matches 'Storgata 1' to 'Storgata 117',
    so the parts are sent as separate fields."""
    m = re.match(r"\s*(.+?)\s+(\d+)\s*([A-Za-zÆØÅæøå]?)\s*(?:,\s*(\d{4})?.*)?$", text)
    if not m:
        raise RuntimeError("WASTE_ADDRESS should look like 'Gatenavn 12B, 1234 Sted'")
    street, number, letter, postcode = m.groups()
    return {"adressenavn": street, "nummer": number, "bokstav": letter.upper(), "postnummer": postcode or ""}


async def _lookup_address(client: httpx.AsyncClient, text: str, kommune: str) -> dict:
    parts = parse_address(text)
    params = {k: v for k, v in parts.items() if v}
    params.update(kommunenummer=kommune, treffPerSide=10)
    r = await client.get(GEONORGE, params=params, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    # Exact house number and letter only: no letter means the address without one.
    hits = [a for a in r.json().get("adresser", [])
            if str(a.get("nummer")) == parts["nummer"] and (a.get("bokstav") or "").upper() == parts["bokstav"]]
    if not hits:
        raise RuntimeError("WASTE_ADDRESS was not found in Kartverket's address register "
                           "(check the street name, number and kommunenummer in config.yaml)")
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
        r = await client.get(API + "fraksjoner", headers=headers, follow_redirects=True)
        r.raise_for_status()
        _cache["types"] = {f["Id"]: f["Navn"] for f in r.json()}
    # The query string must sit inside the proxied URL, so it is built by hand.
    query = urlencode({"gatenavn": a["street"], "husnr": f'{a["number"]}{a["letter"]}', "gatekode": a["code"]})
    r = await client.get(API + "tommekalender?" + query, headers=headers, follow_redirects=True)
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
                    f"{WEEKDAYS[day.weekday()]} {day.day}.{day.month}",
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
