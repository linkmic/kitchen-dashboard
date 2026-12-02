"""Screenshot the /frame page and convert it to the 6 colours an E Ink Spectra 6 panel can show."""
import asyncio
import hashlib
import logging
import os

import numpy as np
from PIL import Image

from .config import CONFIG, DATA_DIR, PANEL

log = logging.getLogger(__name__)

# The pure colours the panel driver expects (black, white, yellow, red, blue, green).
SPECTRA6 = [(0, 0, 0), (255, 255, 255), (255, 255, 0), (255, 0, 0), (0, 0, 255), (0, 255, 0)]
# Roughly how those inks look on the real panel, for a realistic preview.
SPECTRA6_LOOK = [(38, 34, 46), (226, 224, 214), (222, 196, 40), (170, 40, 36), (44, 70, 150), (62, 108, 72)]

FRAME_PNG = DATA_DIR / "frame.png"
PREVIEW_PNG = DATA_DIR / "frame-preview.png"
ETAG_FILE = DATA_DIR / "frame.etag"


def _palette_image(colours) -> Image.Image:
    pal = Image.new("P", (1, 1))
    flat = [c for rgb in colours for c in rgb]
    pal.putpalette(flat + flat[:3] * (256 - len(colours)))
    return pal


FRAME_BIN = DATA_DIR / "frame.bin"


def to_mono(img: Image.Image) -> tuple[Image.Image, Image.Image, bytes]:
    """Black and white for the E1001: a plain threshold (no dithering) keeps text crisp.

    Returns the panel image, a preview, and the buffer for the frame firmware: 1 bit per pixel,
    800 pixels = 100 bytes per row, rows top to bottom, leftmost pixel in the highest bit,
    1 = black."""
    grey = img.convert("L")
    bw = grey.point(lambda v: 255 if v >= 150 else 0, mode="1")
    inverted = Image.eval(bw.convert("L"), lambda v: 255 - v).convert("1")   # PIL packs 1 = white
    look = bw.convert("RGB").point(lambda v: 228 if v else 30)               # paper-ish preview
    return bw.convert("RGB"), look, inverted.tobytes()


def quantize(img: Image.Image) -> tuple[Image.Image, Image.Image, bytes]:
    """Nearest-colour mapping without dithering: the layout only uses flat palette colours,
    so this keeps text and edges crisp instead of speckled.

    Returns the panel image, a realistic preview, and a packed buffer for the frame firmware:
    one 4-bit palette index per pixel (0 black, 1 white, 2 yellow, 3 red, 4 blue, 5 green),
    two pixels per byte with the left pixel in the high nibble, rows top to bottom."""
    q = img.convert("RGB").quantize(palette=_palette_image(SPECTRA6), dither=Image.Dither.NONE)
    look = q.copy()
    look.putpalette([c for rgb in SPECTRA6_LOOK for c in rgb] + [0, 0, 0] * (256 - 6))
    idx = np.frombuffer(q.tobytes(), dtype=np.uint8)
    packed = ((idx[0::2] << 4) | idx[1::2]).astype(np.uint8).tobytes()
    return q.convert("RGB"), look.convert("RGB"), packed


class Renderer:
    def __init__(self, url: str):
        self.url = url
        self._pw = None
        self._browser = None

    async def _ensure(self):
        if self._browser is None or not self._browser.is_connected():
            from playwright.async_api import async_playwright
            self._pw = self._pw or await async_playwright().start()
            self._browser = await self._pw.chromium.launch(
                args=["--font-render-hinting=none"],
                executable_path=os.environ.get("CHROMIUM_PATH") or None,
            )

    async def render_once(self) -> bool:
        await self._ensure()
        w, h = PANEL["width"], PANEL["height"]
        page = await self._browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
        try:
            await page.goto(self.url, wait_until="networkidle")
            await page.evaluate("document.fonts.ready")
            raw = DATA_DIR / "frame-raw.png"
            await page.screenshot(path=str(raw))
        finally:
            await page.close()
        img, look, packed = (to_mono if PANEL["mono"] else quantize)(Image.open(raw))
        img.save(FRAME_PNG, optimize=True)
        look.save(PREVIEW_PNG, optimize=True)
        FRAME_BIN.write_bytes(packed)
        etag = hashlib.sha1(img.tobytes()).hexdigest()[:16]
        changed = not ETAG_FILE.exists() or ETAG_FILE.read_text() != etag
        ETAG_FILE.write_text(etag)
        return changed

    async def loop(self, every: int, ready: asyncio.Event):
        """Re-render every `every` seconds, and straight away when the screen mode changes,
        so the frame finds the new mode's picture when it wakes just after the switch."""
        from datetime import datetime

        from .config import TZ
        from .modes import current_mode

        await ready.wait()
        last_mode, last_render = None, 0.0
        loop = asyncio.get_running_loop()
        while True:
            mode = current_mode(datetime.now(TZ))
            if mode != last_mode or loop.time() - last_render >= every:
                try:
                    changed = await self.render_once()
                    log.info("frame rendered: %s (%s)", mode, "changed" if changed else "unchanged")
                    last_mode, last_render = mode, loop.time()
                except Exception:
                    log.exception("render failed")
                    self._browser = None
                    last_render = loop.time()
            await asyncio.sleep(15)
