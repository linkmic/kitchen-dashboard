"""Polite GETs for APIs that say how long a response stays fresh (MET Norway asks for this).

A response is reused without asking again until its Expires time. After that the request is sent
with If-Modified-Since, and a "304 Not Modified" reuses the stored body, which costs the server
almost nothing.
"""
import time
from email.utils import parsedate_to_datetime

import httpx

_store: dict[str, dict] = {}


def _expires_at(r: httpx.Response) -> float:
    try:
        return parsedate_to_datetime(r.headers["expires"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return 0.0


async def get_json(client: httpx.AsyncClient, url: str, params: dict, headers: dict):
    key = str(httpx.URL(url, params=params))
    hit = _store.get(key)
    if hit and time.time() < hit["expires"]:
        return hit["json"]
    h = dict(headers)
    if hit and hit.get("modified"):
        h["If-Modified-Since"] = hit["modified"]
    r = await client.get(url, params=params, headers=h)
    if r.status_code == 304 and hit:
        hit["expires"] = _expires_at(r) or hit["expires"]
        return hit["json"]
    r.raise_for_status()
    _store[key] = {"json": r.json(), "modified": r.headers.get("last-modified"), "expires": _expires_at(r)}
    return _store[key]["json"]
