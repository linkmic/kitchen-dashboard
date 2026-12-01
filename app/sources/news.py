"""Local headlines from RSS feeds, plus an optional daily summary written by Claude."""
import json
import logging
from datetime import datetime
from email.utils import parsedate_to_datetime

import anthropic
import feedparser
import httpx

from ..config import CONFIG, DATA_DIR, SECRETS, TZ, USER_AGENT

log = logging.getLogger(__name__)
SUMMARY_FILE = DATA_DIR / "news_summary.json"


async def fetch_headlines(client: httpx.AsyncClient) -> list[dict]:
    items = []
    for feed in CONFIG["news"]["feeds"]:
        try:
            r = await client.get(feed["url"], headers={"User-Agent": USER_AGENT}, follow_redirects=True)
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.warning("news feed %s failed: %s", feed["name"], e)
            continue
        parsed = feedparser.parse(r.content)
        for rank, e in enumerate(parsed.entries[:15]):
            try:
                published = parsedate_to_datetime(e.get("published", "")).astimezone(TZ)
            except (TypeError, ValueError):
                published = None
            items.append({
                "source": feed["name"],
                "title": e.get("title", "").strip(),
                "summary": e.get("summary", "").strip()[:300],
                "published": published.isoformat() if published else None,
                "rank": rank,
            })
    # Interleave sources by their front-page rank so one paper doesn't take every slot.
    items.sort(key=lambda i: (i["rank"], i["source"]))
    return items


def _load_summary() -> dict | None:
    try:
        return json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def summary_due(now: datetime) -> bool:
    cfg = CONFIG["news"].get("summary") or {}
    if not cfg.get("enabled") or not SECRETS["anthropic_key"]:
        return False
    existing = _load_summary()
    if not existing:
        return True
    made = datetime.fromisoformat(existing["made"])
    # Refresh at the configured morning hour, at noon and at 17:00.
    slots = [h for h in (cfg.get("hour", 6), 12, 17) if h <= now.hour]
    if not slots:
        return made.date() < now.date() and now.hour >= cfg.get("hour", 6)
    last_slot = now.replace(hour=max(slots), minute=0, second=0, microsecond=0)
    return made < last_slot


async def write_summary(headlines: list[dict]) -> None:
    cfg = CONFIG["news"]["summary"]
    lines = "\n".join(f"- [{h['source']}] {h['title']}: {h['summary']}" for h in headlines[:30])
    client = anthropic.AsyncAnthropic(api_key=SECRETS["anthropic_key"])
    try:
        response = await client.beta.messages.create(
            model=cfg.get("model", "claude-opus-5-5"),
            max_tokens=2000,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=(
                "Du skriver en kort nyhetsoppsummering til en kjøkkenskjerm i "
                f"{CONFIG['location']['name']} i Asker. Skriv på norsk bokmål, 2–3 korte setninger, "
                "maks 320 tegn totalt. Prioriter lokale saker som påvirker hverdagen (trafikk, vær, "
                "skole, kommune). Ingen innledning, ingen overskrift, ingen markdown."
            ),
            messages=[{"role": "user", "content": f"Dagens overskrifter:\n{lines}"}],
        )
    except anthropic.APIStatusError as e:
        log.warning("summary failed: %s %s", e.status_code, e.message)
        return
    except anthropic.APIConnectionError as e:
        log.warning("summary failed: %s", e)
        return
    if response.stop_reason == "refusal":
        log.warning("summary declined")
        return
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    if text:
        SUMMARY_FILE.write_text(json.dumps({"made": datetime.now(TZ).isoformat(), "text": text},
                                           ensure_ascii=False), encoding="utf-8")


async def fetch(client: httpx.AsyncClient) -> dict:
    headlines = await fetch_headlines(client)
    now = datetime.now(TZ)
    if headlines and summary_due(now):
        await write_summary(headlines)
    summary = _load_summary()
    return {
        "headlines": headlines[: CONFIG["news"].get("headlines", 5)],
        "summary": summary["text"] if summary else None,
        "summary_made": summary["made"][11:16] if summary else None,
    }
