import asyncio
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

from . import render
from .config import CONFIG, DEMO, TZ
from .sources import buses, demo, homeassistant, news, tibber, tunnel, weather

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("dashboard")

PORT = int(os.environ.get("PORT", "8080"))
HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["nb"] = lambda v, digits=1: f"{v:.{digits}f}".replace(".", ",") if v is not None else "–"

# name -> (fetch function, seconds between polls)
SOURCES = {
    "buses": (buses.fetch, 60),
    "home": (homeassistant.fetch, 60),
    "weather": (weather.fetch, 600),
    "prices": (tibber.fetch, 900),
    "tunnel": (tunnel.fetch, 300),
    "news": (news.fetch, 900),
}
STATE: dict[str, dict] = {name: {"data": None, "updated": None, "error": None, "demo": False} for name in SOURCES}
first_pass = asyncio.Event()


async def poll(name: str, fn, every: int, client: httpx.AsyncClient):
    while True:
        try:
            data = await fn(client)
            STATE[name].update(data=data, error=None, updated=time.time(), demo=False)
        except Exception as e:  # a source failing must never take the page down
            log.warning("%s failed: %r", name, e)
            STATE[name]["error"] = str(e)[:200]
        await asyncio.sleep(every)


async def collector():
    async with httpx.AsyncClient(timeout=20) as client:
        tasks = [asyncio.create_task(poll(n, fn, every, client)) for n, (fn, every) in SOURCES.items()]
        await asyncio.sleep(8)   # give the first round a moment before the first render
        first_pass.set()
        await asyncio.gather(*tasks)


def with_demo(now: datetime) -> dict:
    """Current state, with sample data filling in sources that have no credentials (DEMO=1)."""
    view = {n: dict(s) for n, s in STATE.items()}
    if DEMO:
        fillers = {"home": demo.home, "prices": lambda: demo.prices(now), "tunnel": demo.tunnel}
        for name, make in fillers.items():
            if view[name]["data"] is None:
                view[name].update(data=make(), demo=True)
    return view


MONTHS = ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august",
          "september", "oktober", "november", "desember"]
DAYS = ["Mandag", "Tirsdag", "Onsdag", "Torsdag", "Fredag", "Lørdag", "Søndag"]


def context(request: Request, mode: str) -> dict:
    now = datetime.now(TZ)
    state = with_demo(now)
    return {
        "request": request,
        "mode": mode,
        "now": now,
        "weekday": DAYS[now.weekday()],
        "date": f"{now.day}. {MONTHS[now.month - 1]}",
        "week": now.isocalendar().week,
        "time": now.strftime("%H:%M"),
        "location": CONFIG["location"]["name"],
        "s": {n: v["data"] for n, v in state.items()},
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


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/", response_class=HTMLResponse)
async def live(request: Request):
    return templates.TemplateResponse(request, "dashboard.html", context(request, "live"))


@app.get("/frame", response_class=HTMLResponse)
async def frame(request: Request):
    return templates.TemplateResponse(request, "dashboard.html", context(request, "frame"))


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
    """How long the frame should sleep before waking again: the normal interval, or until the
    morning during quiet hours. The frame reads this from the X-Sleep-Seconds header."""
    frame_cfg = CONFIG["frame"]
    every = int(frame_cfg.get("wake_minutes", 10)) * 60
    start, end = frame_cfg.get("quiet_hours", [23, 6])
    quiet = (now.hour >= start or now.hour < end) if start > end else (start <= now.hour < end)
    if not quiet:
        return every
    wake = now.replace(hour=end, minute=0, second=0, microsecond=0)
    if wake <= now:
        wake += timedelta(days=1)
    return max(every, int((wake - now).total_seconds()))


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


@app.get("/healthz")
async def health():
    return {"ok": True, "sources": {n: {"updated": s["updated"], "error": s["error"]} for n, s in STATE.items()}}
