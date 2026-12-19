import asyncio
import hashlib
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import cars, charts, heating, holidays, modes, render
from .config import CONFIG, DEMO, NORGESPRIS, PANEL, SECRETS, TZ
from .sources import (buses, demo, energy, homeassistant, news, tibber, traffic, traveltime, tunnel, waste,
                      warnings, weather)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("dashboard")

PORT = int(os.environ.get("PORT", "8080"))
HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals["temp_curve"] = charts.temp_curve
templates.env.globals["norgespris"] = NORGESPRIS
templates.env.globals["month_name"] = lambda: MONTHS[datetime.now(TZ).month - 1]   # usable inside macros
# Cache-busting: the stylesheet URL changes whenever its content does, so browsers never
# combine new pages with an old cached stylesheet after an update.
# Bumps when the stylesheet or the tablet script changes, so screens load the new version.
templates.env.globals["css_version"] = hashlib.sha1(b"".join(
    (HERE / "static" / f).read_bytes() for f in ("dashboard.css", "tablet.js"))).hexdigest()[:10]
def nb(v, digits=1) -> str:
    """A number the Norwegian way (1,5); "–" for anything that isn't a number (missing data)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return "–"
    return f"{v:.{digits}f}".replace(".", ",")


templates.env.filters["nb"] = nb

# name -> (fetch function, seconds between polls by day, at night 00–05). Requests go out from the
# NUC only, however many screens are open. Sources with their own caches ask the API less often
# still: prices (Tibber, about twice a day), waste (every 6 h), weather and warnings (MET's Expires).
SOURCES = {
    "buses": (buses.fetch, 60, 600),          # Entur, real-time departures
    "home": (homeassistant.fetch, 60, 60),    # Home Assistant on the same machine
    "energy": (energy.fetch, 300, 900),       # Home Assistant statistics, hour by hour (Strøm page)
    "weather": (weather.fetch, 600, 600),     # MET, conditional requests
    "prices": (tibber.fetch, 900, 900),
    "tunnel": (tunnel.fetch, 300, 600),       # Vegvesen DATEX (one national snapshot)
    "news": (news.fetch, 900, 3600),          # RSS feeds
    "traffic": (traffic.fetch, 300, 900),     # Budstikka's live traffic feed
    "travel": (traveltime.fetch, 300, 900),   # Vegvesen DATEX travel times
    "waste": (waste.fetch, 1800, 1800),
    "warnings": (warnings.fetch, 900, 900),   # MET MetAlerts, conditional requests
}
MAX_BACKOFF = 1800
STATE: dict[str, dict] = {name: {"data": None, "updated": None, "error": None, "demo": False} for name in SOURCES}
first_pass = asyncio.Event()


def _retry_after(e: Exception) -> int | None:
    """Seconds a server asked us to wait (429 / 503 with Retry-After)."""
    r = getattr(e, "response", None)
    if r is None or r.status_code not in (429, 503):
        return None
    try:
        return int(r.headers.get("retry-after", ""))
    except ValueError:
        return 900 if r.status_code == 429 else None


async def poll(name: str, fn, day: int, night: int, client: httpx.AsyncClient):
    fails, wait_asked = 0, None
    while True:
        try:
            data = await fn(client)
            STATE[name].update(data=data, error=None, updated=time.time(), demo=False)
            fails, wait_asked = 0, None
        except Exception as e:  # a source failing must never take the page down
            fails += 1
            wait_asked = _retry_after(e)
            log.warning("%s failed (%d in a row): %r", name, fails, e)
            STATE[name]["error"] = str(e)[:200]
        every = night if datetime.now(TZ).hour < 5 else day
        if fails:
            # Back off on errors (2x, 4x … up to 30 min), or as long as the server asked.
            every = max(wait_asked or 0, min(every * 2 ** fails, MAX_BACKOFF))
        await asyncio.sleep(every)


async def collector():
    async with httpx.AsyncClient(timeout=20) as client:
        tasks = [asyncio.create_task(poll(n, fn, day, night, client)) for n, (fn, day, night) in SOURCES.items()]
        await asyncio.sleep(8)   # give the first round a moment before the first render
        first_pass.set()
        await asyncio.gather(*tasks)


def with_demo(now: datetime) -> dict:
    """Current state, with sample data filling in sources that are not configured (DEMO=1)."""
    view = {n: dict(s) for n, s in STATE.items()}
    if DEMO:
        fillers = {"home": demo.home, "prices": lambda: demo.prices(now), "tunnel": demo.tunnel,
                   "energy": lambda: demo.energy(now),
                   "travel": demo.travel, "waste": lambda: demo.waste(now)}
        for name, make in fillers.items():
            # Only sources that are not set up get sample data: one that is set up but failing
            # shows as missing, so made-up bins or prices are never mistaken for real ones.
            if view[name]["data"] is None and not view[name]["error"]:
                view[name].update(data=make(), demo=True)
    return view


MONTHS = ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august",
          "september", "oktober", "november", "desember"]
DAYS = ["Mandag", "Tirsdag", "Onsdag", "Torsdag", "Fredag", "Lørdag", "Søndag"]


SHORT_DAYS = ["man", "tir", "ons", "tor", "fre", "lør", "søn"]
SHORT_MONTHS = ["jan", "feb", "mar", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "des"]


def merged_buses(rows: list[dict] | None, n: int = 4) -> list[dict]:
    """The next departures across all stops, in time order, labelled with their stop."""
    out = []
    for row in rows or []:
        stop = row["label"].split("→")[0].strip()
        out += [{**d, "stop": stop} for d in row.get("departures", [])]
    return sorted(out, key=lambda d: d["minutes"])[:n]


def road_news(data: dict, tunnel_and_e18: bool = True) -> list[dict]:
    """Road news for the alert row: the tunnel and E18 only when there is something to tell, and
    the latest Rv165 traffic note. The colour screens show the tunnel and E18 in the status bar
    instead (tunnel_and_e18=False); the compact screen has no room for that, so it keeps them here."""
    out = []
    t = data.get("tunnel") if tunnel_and_e18 else None
    if t and t.get("status") == "closed":
        out.append({"level": "alert", "text": f"Oslofjordtunnelen stengt {t.get('detail', '')}".strip()})
    elif t and t.get("status") == "convoy":
        out.append({"level": "warn", "text": "Kolonnekjøring i Oslofjordtunnelen"})
    elif t and t.get("status") == "planned":
        out.append({"level": "warn", "text": f"Oslofjordtunnelen {t['detail'].lower()}"})
    for r in (data.get("travel") or []) if tunnel_and_e18 else []:
        if r.get("delay") is not None and r["delay"] >= 5:
            out.append({"level": "warn", "text": f"{r['label']}: {r['minutes']} min (+{r['delay']} kø)"})
    tr = data.get("traffic") or {}
    for it in (tr.get("items") or [])[:1]:
        out.append({"level": "warn", "text": f"{tr.get('name', 'Trafikk')}: {it['title']} ({it['time']})"})
    return out


def alert_row(tips: list[dict], data: dict, tunnel_and_e18: bool) -> list[dict]:
    """The alert chips, most important first: orange/red weather warnings, urgent tips, yellow
    weather warnings, road news, then ordinary tips (rain, bins …)."""
    rank = []
    for w in data.get("warnings") or []:
        rank.append((0 if w["level"] == "alert" else 2, {"text": w["text"], "level": w["level"]}))
    for n in road_news(data, tunnel_and_e18):
        rank.append((1 if n["level"] == "alert" else 3, {**n, "road": True}))
    for t in tips:
        rank.append((1 if t["level"] == "alert" else 4, t))
    seen, out = set(), []
    for _, a in sorted(rank, key=lambda r: r[0]):
        if a["text"] not in seen:
            seen.add(a["text"])
            out.append(a)
    return out[:3]


def context(request: Request, view: str) -> dict:
    now = datetime.now(TZ)
    state = with_demo(now)
    data = {n: v["data"] for n, v in state.items()}
    # One screen at all times. The time of day only decides which tips are relevant
    # (e.g. bins out in the evening) and the greeting.
    mode = modes.current_mode(now)
    plans = modes.charge_plans(data.get("home"), data.get("prices"), now)
    deadline = modes.ready_by(now)
    night_hours = [h for h in (data.get("prices") or {}).get("hours", [])
                   if datetime.fromisoformat(h["start"]) < deadline]
    return {
        "request": request,
        "view": view,
        "mode": mode,
        "modes": modes.MODES,
        "mode_label": modes.LABEL,
        "auto_mode": modes.current_mode(now),
        "greeting": modes.GREETING.get(mode, ""),
        "tips": (tips := modes.tips(mode, data, plans, now)),
        # MET weather warnings for home lead the alert row (orange/red as alerts, yellow as warnings).
        # Compact screen: one alert line with warnings, tips and any tunnel/E18 news (alerts first).
        # Order: urgent first; then warnings and road news (Rv165, tunnel, E18); then tips like the bins.
        "alerts": alert_row(tips, data, tunnel_and_e18=True),
        # Colour screens: the same, without the tunnel and E18 (they have their own status cells).
        # Tablet and live page also leave out the bins tip: their status bar has a Søppeltømming
        # cell that lights up the day before. The e-ink frames keep the tip.
        "screen_alerts": alert_row(
            [t for t in tips if t.get("kind") != "waste"] if view in ("tablet", "live") else tips,
            data, tunnel_and_e18=False),
        "holiday": holidays.today(now.date()),
        "heating_units": heating.units(),
        "next_buses": merged_buses(data.get("buses")),
        "short_date": f"{SHORT_DAYS[now.weekday()]} {now.day}. {SHORT_MONTHS[now.month - 1]}",
        "plans": plans,
        "plan_starts": sorted({st for pl in plans for st in pl.get("starts", [])}),
        "night_hours": night_hours,
        "ready_by": deadline.strftime("%H:%M"),
        "now": now,
        "weekday": DAYS[now.weekday()],
        "tomorrow_name": DAYS[(now + timedelta(days=1)).weekday()].lower() if now.hour >= 5 else "i dag",
        "date": f"{now.day}. {MONTHS[now.month - 1]}",
        "week": now.isocalendar().week,
        "time": now.strftime("%H:%M"),
        "location": CONFIG["location"]["name"],
        "s": data,
        "demo": sorted(n for n, v in state.items() if v["demo"]),
        "errors": {n: v["error"] for n, v in state.items() if v["error"]},
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    renderer = render.Renderer(f"http://127.0.0.1:{PORT}/frame")
    tasks = [asyncio.create_task(collector())]
    if os.environ.get("RENDER", "1") == "1":
        tasks.append(asyncio.create_task(renderer.loop(CONFIG["refresh"]["render_seconds"], first_pass)))
    yield
    for t in tasks:
        t.cancel()


_last_good: dict[tuple, str] = {}


def page(request: Request, template: str, view: str) -> HTMLResponse:
    """Render a page. If a template error slips through (usually odd data from one source),
    log it and serve the last page that rendered, so the wall display never shows a 500."""
    key = (template, view, request.url.query)
    try:
        html = templates.get_template(template).render(context(request, view))
    except Exception:
        log.exception("rendering %s (%s) failed", template, view)
        fallback = _last_good.get(key) or ('<!doctype html><meta charset="utf-8">'
                                           '<meta http-equiv="refresh" content="30"><p>Henter data …</p>')
        return HTMLResponse(fallback)
    _last_good[key] = html
    return HTMLResponse(html)


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/", response_class=HTMLResponse)
async def live(request: Request):
    return page(request, "dashboard.html", "live")


@app.get("/tablet", response_class=HTMLResponse)
async def tablet(request: Request):
    """Full-screen landscape layout for a wall tablet (e.g. Galaxy Tab A7 in Fully Kiosk)."""
    return page(request, "dashboard.html", "tablet")


@app.get("/varme", response_class=HTMLResponse)
async def heating_live(request: Request):
    """Heating controls, for a phone or iPad."""
    return page(request, "heating.html", "live")


@app.get("/tablet/varme", response_class=HTMLResponse)
async def heating_tablet(request: Request):
    """Heating controls on the wall tablet (goes back to /tablet after a few idle minutes)."""
    return page(request, "heating.html", "tablet")


@app.get("/strom", response_class=HTMLResponse)
async def energy_live(request: Request):
    """Energy today hour by hour, the month's highest hours and spot prices, for a phone or iPad."""
    return page(request, "energy.html", "live")


@app.get("/tablet/strom", response_class=HTMLResponse)
async def energy_tablet(request: Request):
    """The energy page on the wall tablet (goes back to /tablet after a few idle minutes)."""
    return page(request, "energy.html", "tablet")


@app.get("/bil", response_class=HTMLResponse)
async def cars_live(request: Request):
    """The cars: battery, charging, tonight's plan, cabin heater, for a phone or iPad."""
    return page(request, "cars.html", "live")


@app.get("/tablet/bil", response_class=HTMLResponse)
async def cars_tablet(request: Request):
    """The cars page on the wall tablet (goes back to /tablet after a few idle minutes)."""
    return page(request, "cars.html", "tablet")


@app.get("/vaer", response_class=HTMLResponse)
async def weather_live(request: Request):
    """The weather now, the next 48 hours hour by hour and the days ahead, for a phone or iPad."""
    return page(request, "weather.html", "live")


@app.get("/tablet/vaer", response_class=HTMLResponse)
async def weather_tablet(request: Request):
    """The weather page on the wall tablet (goes back to /tablet after a few idle minutes)."""
    return page(request, "weather.html", "tablet")


@app.get("/api/debug/energy")
async def debug_energy():
    """Where the Strøm page's hourly numbers came from (statistics or history), per entity."""
    return JSONResponse({"debug": energy.DEBUG, "state": {k: v for k, v in STATE["energy"].items() if k != "data"},
                         "hours": (STATE["energy"]["data"] or {}).get("hours"),
                         "month": (STATE["energy"]["data"] or {}).get("month")})


@app.post("/api/heating")
async def heating_control(request: Request):
    """Change one setting on one heating unit: {"unit", "action": temp|power|mode|fan, "value"}.
    Only units listed under heating: in config.yaml, within their limits. The X-Dashboard header
    can't be sent by another web site without the browser asking first, which this server never
    allows, so a page elsewhere can't change the heat through a visitor's browser."""
    if request.headers.get("x-dashboard") != "1":
        return JSONResponse({"error": "missing X-Dashboard header"}, status_code=403)
    try:
        body = await request.json()
        key, action, value = body["unit"], body["action"], body.get("value")
    except Exception:
        return JSONResponse({"error": "expected JSON with unit, action and value"}, status_code=400)
    try:
        if SECRETS["ha_token"]:
            async with httpx.AsyncClient(timeout=30) as client:
                unit = await heating.control(client, key, action, value)
            home = STATE["home"]["data"]
            if home:   # show the change right away, before the next poll of Home Assistant
                home["heating"] = [unit if u["key"] == key else u for u in home.get("heating", [])]
        elif DEMO:
            unit = heating.demo_control(key, action, value)
        else:
            return JSONResponse({"error": "HA_TOKEN is not set"}, status_code=503)
    except heating.Refused as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except httpx.HTTPError as e:
        log.warning("heating %s %s=%r failed: %r", key, action, value, e)
        return JSONResponse({"error": "Home Assistant did not accept the change"}, status_code=502)
    log.info("heating: %s %s=%r", key, action, value)
    return JSONResponse(unit)


@app.post("/api/cars")
async def cars_control(request: Request):
    """Start or stop one car's cabin heater: {"car": id, "on": true|false}. Nothing else can be sent
    to the cars. Same X-Dashboard header check as /api/heating."""
    if request.headers.get("x-dashboard") != "1":
        return JSONResponse({"error": "missing X-Dashboard header"}, status_code=403)
    try:
        body = await request.json()
        key, on = str(body["car"]), bool(body["on"])
    except Exception:
        return JSONResponse({"error": "expected JSON with car and on"}, status_code=400)
    try:
        if SECRETS["ha_token"]:
            async with httpx.AsyncClient(timeout=60) as client:
                details = await cars.control(client, key, on)
            home = STATE["home"]["data"]
            for c in (home or {}).get("cars", []):
                if c.get("id") == key:   # show it at once; the cars themselves answer slowly
                    c["details"] = details
        elif DEMO:
            details = cars.demo_control(key, on)
        else:
            return JSONResponse({"error": "HA_TOKEN is not set"}, status_code=503)
    except cars.Refused as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except httpx.HTTPError as e:
        log.warning("car heater %s on=%r failed: %r", key, on, e)
        return JSONResponse({"error": "Home Assistant did not accept it"}, status_code=502)
    log.info("car heater: %s on=%r", key, on)
    return JSONResponse({k: v for k, v in details.items() if k != "entities"})


HEATER_TEMPLATE = """{% set ns = namespace(out=[]) %}
{%- for s in states -%}
  {%- set dev = device_attr(s.entity_id, 'name_by_user') or device_attr(s.entity_id, 'name') -%}
  {%- if dev -%}
  {%- set ce = config_entry_id(s.entity_id) -%}
  {%- set ns.out = ns.out + [{'entity': s.entity_id, 'name': s.name, 'state': s.state,
      'unit': s.attributes.get('unit_of_measurement'), 'device': dev, 'device_id': device_id(s.entity_id),
      'integration': config_entry_attr(ce, 'domain') if ce else none}] -%}
  {%- endif -%}
{%- endfor %}{{ ns.out | tojson }}"""
WRITABLE = ("number", "input_number", "switch", "input_boolean", "climate", "select")


@app.get("/api/debug/heaters")
async def debug_heaters():
    """Heater devices in Home Assistant (any device with a climate entity or a temperature setting),
    with all their entities, the integration each comes from and whether the page could change it.
    The same heater often shows up twice, once from Mill or Sensibo and once from Tibber."""
    if not SECRETS["ha_token"]:
        return JSONResponse({"note": "HA_TOKEN is not set"})
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    async with httpx.AsyncClient(timeout=60) as client:
        auth = {"Authorization": f"Bearer {SECRETS['ha_token']}"}
        r = await client.post(base + "/api/template", json={"template": HEATER_TEMPLATE}, headers=auth)
        if r.status_code == 400:   # older Home Assistant without config_entry_attr: no integration names
            simpler = HEATER_TEMPLATE.replace("{%- set ce = config_entry_id(s.entity_id) -%}", "{%- set ce = none -%}")
            r = await client.post(base + "/api/template", json={"template": simpler}, headers=auth)
        if r.status_code != 200:   # show Home Assistant's own message instead of a bare 500
            return JSONResponse({"error": f"Home Assistant answered {r.status_code}", "detail": r.text[:1000]},
                                status_code=502)
    import json as _json
    try:
        rows = _json.loads(r.text)
    except ValueError:
        return JSONResponse({"error": "Home Assistant's answer was not JSON", "detail": r.text[:1000]}, status_code=502)
    devices: dict[str, dict] = {}
    for e in rows:
        d = devices.setdefault(e["device_id"], {"device": e["device"], "integrations": set(), "entities": []})
        d["integrations"].add(e["integration"] or "?")
        d["entities"].append({"entity": e["entity"], "name": e["name"], "state": e["state"], "unit": e["unit"],
                              "integration": e["integration"],
                              "can_change": e["entity"].split(".")[0] in WRITABLE})
    words = ("temperatur", "temperature", "setpoint", "comfort")
    heaters = [
        {**d, "integrations": sorted(d["integrations"])} for d in devices.values()
        if any(x["entity"].startswith("climate.") or
               any(w in (x["name"] or "").lower() for w in words) and x["entity"].split(".")[0] in WRITABLE
               or "setpoint" in (x["name"] or "").lower() or "comfort" in (x["name"] or "").lower()
               for x in d["entities"])
    ]
    return JSONResponse(sorted(heaters, key=lambda d: d["device"].lower()))


@app.get("/api/debug/climate")
async def debug_climate():
    """Every climate entity in Home Assistant, to pick the ones for heating: in config.yaml."""
    if not SECRETS["ha_token"]:
        return JSONResponse({"note": "HA_TOKEN is not set"})
    base = CONFIG["home_assistant"]["url"].rstrip("/")
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(base + "/api/states", headers={"Authorization": f"Bearer {SECRETS['ha_token']}"})
        r.raise_for_status()
    configured = {u["entity"] for u in heating.units()}
    return JSONResponse([{
        "entity": s["entity_id"], "name": s["attributes"].get("friendly_name"), "state": s["state"],
        "in_config": s["entity_id"] in configured,
        "modes": s["attributes"].get("hvac_modes"), "fan_modes": s["attributes"].get("fan_modes"),
        "target": s["attributes"].get("temperature"), "current": s["attributes"].get("current_temperature"),
        "range": [s["attributes"].get("min_temp"), s["attributes"].get("max_temp")],
        "step": s["attributes"].get("target_temp_step"),
    } for s in r.json() if s["entity_id"].startswith("climate.")])


@app.get("/frame", response_class=HTMLResponse)
async def frame(request: Request, layout: str = ""):
    """What the e-ink frame shows: the compact layout for the E1001, the full one for the E1004.
    ?layout=compact or ?layout=rich previews the other."""
    if (layout or PANEL["layout"]) == "compact":
        return page(request, "compact.html", "frame")
    return page(request, "dashboard.html", "frame")


@app.get("/compact", response_class=HTMLResponse)
async def compact(request: Request):
    """The E1001 layout at its real size, for checking in a browser."""
    return page(request, "compact.html", "frame")


@app.get("/frame.png")
async def frame_png(request: Request, preview: int = 0):
    path = render.PREVIEW_PNG if preview else render.FRAME_PNG
    if not path.exists():
        return Response("not rendered yet", status_code=503)
    etag = render.ETAG_FILE.read_text() if render.ETAG_FILE.exists() else ""
    if etag and request.headers.get("if-none-match") == etag:
        return Response(status_code=304)
    return FileResponse(path, media_type="image/png", headers={"ETag": etag, "Cache-Control": "no-cache"})


def sleep_seconds(now: datetime) -> int:
    """How long the frame should sleep before waking again. The frame reads this from the
    X-Sleep-Seconds header. It is the current mode's interval, shortened so the frame wakes just
    after the next mode starts (the server has re-rendered by then), and stretched to the end of
    the quiet hours at night."""
    every = int(CONFIG["frame"].get("wake_minutes", 10)) * 60
    start, end = CONFIG["frame"].get("quiet_hours", [0, 5])
    quiet = (now.hour >= start or now.hour < end) if start > end else (start <= now.hour < end)
    if quiet:
        wake = now.replace(hour=end, minute=0, second=0, microsecond=0)
        if wake <= now:
            wake += timedelta(days=1)
        return int((wake - now).total_seconds())
    return every


@app.get("/frame.bin")
async def frame_bin(request: Request):
    """Panel-ready image for the reTerminal E1004 firmware (see frame-client/)."""
    headers = {"X-Sleep-Seconds": str(sleep_seconds(datetime.now(TZ))), "Cache-Control": "no-cache"}
    if not render.FRAME_BIN.exists():
        return Response("not rendered yet", status_code=503, headers=headers)
    etag = render.ETAG_FILE.read_text() if render.ETAG_FILE.exists() else ""
    headers["ETag"] = etag
    if etag and request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(render.FRAME_BIN.read_bytes(), media_type="application/octet-stream", headers=headers)


@app.get("/api/state")
async def api_state():
    return JSONResponse(with_demo(datetime.now(TZ)))


@app.get("/api/debug/cars")
async def debug_cars():
    """Which Home Assistant sensors were picked for each car, and all sensors that matched its name."""
    from .sources.homeassistant import CAR_DEBUG
    if not CAR_DEBUG:
        return JSONResponse({"note": "no car data yet (is HA_TOKEN set, and does each car have match:?)"})
    # What the cars page found for each car (charge limit, cabin heater, lock ...) and the values shown.
    shown = {c["label"]: c.get("details") for c in ((STATE["home"]["data"] or {}).get("cars") or [])}
    return JSONResponse({"sensors": CAR_DEBUG, "cars_page": shown})


@app.get("/api/debug/routes")
async def debug_routes():
    """All Vegvesen travel time routes, to pick the one for travel_time.routes in config.yaml."""
    from .config import SECRETS
    if not SECRETS["vegvesen_user"]:
        return JSONResponse({"error": "VEGVESEN_USER / VEGVESEN_PASSWORD are not set in .env. "
                                      "The tunnel and E18 driving time need a (free) DATEX account from Statens vegvesen."},
                            status_code=400)
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            names = await traveltime.route_names(client)
    except httpx.HTTPStatusError as e:
        hint = " (wrong username or password?)" if e.response.status_code in (401, 403) else ""
        return JSONResponse({"error": f"Vegvesen answered {e.response.status_code}{hint}"}, status_code=502)
    except Exception as e:
        return JSONResponse({"error": repr(e)[:300]}, status_code=502)
    if not names:
        return JSONResponse({"error": "Vegvesen answered, but no route names were found in the reply"}, status_code=502)
    return JSONResponse(dict(sorted(names.items(), key=lambda kv: kv[1])))


@app.get("/api/debug/tunnel")
async def debug_tunnel():
    """What was read from Vegvesen's messages about the tunnel, and the result shown."""
    from .sources.tunnel import DEBUG
    return JSONResponse({**DEBUG, "shown": STATE["tunnel"]["data"]} if DEBUG else
                        {"note": "no tunnel data yet (VEGVESEN_USER / VEGVESEN_PASSWORD set?)"})


@app.get("/api/debug/solar")
async def debug_solar():
    """How today's solar production was worked out: counters now, the midnight baseline and its source."""
    from .sources.solar import DEBUG
    return JSONResponse(DEBUG or {"note": "no solar calculation yet (HA_TOKEN and energy.solar_energy set?)"})


@app.get("/api/debug/waste")
async def debug_waste():
    """Which address Kartverket matched WASTE_ADDRESS to, and the raw collection dates per type from
    Min Renovasjon, to compare with the Min Renovasjon app. Only reachable on your own network."""
    from .sources.waste import _cache
    a = _cache["address"]
    if not a:
        return JSONResponse({"note": "no address matched yet (WASTE_ADDRESS set?)",
                             "error": STATE["waste"]["error"]})
    return JSONResponse({
        "matched_address": f'{a.get("street", "")} {a.get("number", "")}{a.get("letter", "")}'.strip(),
        "error": STATE["waste"]["error"],
        "dates": {_cache["types"].get(e.get("FraksjonId"), e.get("FraksjonId")):
                  [d[:10] for d in e.get("Tommedatoer") or []] for e in _cache["calendar"]},
    })


@app.get("/api/debug/sources")
async def debug_sources():
    """Status of every data source: real data, sample data (no credentials yet), or the last error."""
    now = time.time()
    out = {}
    view = with_demo(datetime.now(TZ))
    for name, st in STATE.items():
        out[name] = {
            "status": "error" if st["error"] else "sample data" if view[name]["demo"] else
                      "no data / not configured" if st["data"] is None else "ok",
            "updated_seconds_ago": round(now - st["updated"]) if st["updated"] else None,
            "error": st["error"],
        }
    return JSONResponse(out)


@app.get("/healthz")
async def health():
    return {"ok": True, "sources": {n: {"updated": s["updated"], "error": s["error"]} for n, s in STATE.items()}}
