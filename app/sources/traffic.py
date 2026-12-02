"""Budstikka's live traffic updates (budstikka.no/trafikkoppdateringer).

The page embeds a Norkon Livecenter channel; its public JSON feed lists the latest posts with a
time, a headline and short HTML text. Only posts from the last `max_age_hours` are kept.
"""
import html
import json
import re
from datetime import datetime, timedelta

import httpx

from ..config import CONFIG, TZ, USER_AGENT

DEFAULT_FEED = "https://livecentercdn.norkon.net/BulletinFeed/budstikka/25122/Latest/"


def _text(raw: str) -> str:
    raw = re.sub(r"<ncpost-content[^>]*>.*?</ncpost-content>", " ", raw or "", flags=re.S)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()


def matcher(words: list[str]):
    """A test for posts about the roads you care about. Each word may be written loosely:
    'rv165' also matches 'Rv. 165', 'rv 165' and 'riksvei 165'."""
    patterns = []
    for w in words:
        m = re.fullmatch(r"(rv|fv|e)\.?\s*(\d+)", w.strip().lower())
        if m:
            road = {"rv": r"(?:rv|riksv(?:ei|eg))", "fv": r"(?:fv|fylkesv(?:ei|eg))", "e": "e"}[m.group(1)]
            patterns.append(rf"\b{road}\.?\s*{m.group(2)}\b")
        else:
            patterns.append(re.escape(w.strip().lower()))
    rx = re.compile("|".join(patterns), re.IGNORECASE) if patterns else None
    return (lambda text: bool(rx.search(text))) if rx else (lambda text: True)


def shape(items: list[dict], now: datetime, limit: int, max_age_hours: float, words: list[str] | None = None) -> list[dict]:
    wanted = matcher(words or [])
    out = []
    for it in sorted(items, key=lambda i: i.get("created", 0), reverse=True):
        t = datetime.fromtimestamp(it.get("created", 0), TZ)
        if now - t > timedelta(hours=max_age_hours):
            continue
        text = _text((it.get("content") or {}).get("html", ""))
        if not wanted(f"{it.get('title') or ''} {text}"):
            continue
        if len(text) > 230:
            text = text[:230].rsplit(" ", 1)[0] + " …"
        minutes = int((now - t).total_seconds() // 60)
        out.append({
            "time": t.strftime("%H:%M"),
            "minutes": minutes,
            "fresh": minutes <= 45,
            "title": (it.get("title") or "").strip(),
            "text": text,
        })
        if len(out) >= limit:
            break
    return out


async def fetch(client: httpx.AsyncClient) -> dict:
    cfg = CONFIG.get("traffic") or {}
    r = await client.get(cfg.get("feed", DEFAULT_FEED), headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    body = json.loads(r.content.decode("utf-8-sig"))     # the feed starts with a byte-order mark
    result = body.get("result", body)
    items = result.get("addedOrChanged", []) if isinstance(result, dict) else result
    return {
        "name": cfg.get("name", "Trafikk fra Budstikka"),
        "items": shape(items, datetime.now(TZ), int(cfg.get("items", 3)), float(cfg.get("max_age_hours", 12)),
                       cfg.get("match")),
    }
