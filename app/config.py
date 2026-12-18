import os
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)


def load_config() -> dict:
    path = Path(os.environ.get("CONFIG_FILE", ROOT / "config.yaml"))
    if not path.exists():
        path = ROOT / "config.example.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


CONFIG = load_config()
TZ = ZoneInfo(CONFIG["location"].get("timezone", "Europe/Oslo"))

# Secrets come only from the environment (.env), never from config.yaml.
SECRETS = {
    "ha_token": os.environ.get("HA_TOKEN", ""),
    "tibber_token": os.environ.get("TIBBER_TOKEN", ""),
    "anthropic_key": os.environ.get("ANTHROPIC_API_KEY", ""),
    "vegvesen_user": os.environ.get("VEGVESEN_USER", ""),
    "vegvesen_password": os.environ.get("VEGVESEN_PASSWORD", ""),
}

# DEMO=1 fills sources that have no credentials with sample data, so the layout can be judged early.
DEMO = os.environ.get("DEMO", "1") == "1"

# MET Norway asks for an identifying User-Agent with contact details; set USER_AGENT in .env.
USER_AGENT = os.environ.get("USER_AGENT", "kitchen-dashboard/0.1")
ENTUR_CLIENT = os.environ.get("ENTUR_CLIENT_NAME", "private-kitchendashboard")


# The e-ink frame: size, colours and which layout it gets.
PANELS = {
    "e1001": {"width": 800, "height": 480, "mono": True, "layout": "compact"},
    "e1004": {"width": 1600, "height": 1200, "mono": False, "layout": "rich"},
}
# The panel type decides the size (old width/height settings are ignored).
# Norgespris: a fixed energy price (kr/kWh incl. VAT) for what the house buys from the grid,
# up to 5000 kWh a month. None = pay the spot price. Sold solar power is still paid at spot price.
def _price(v) -> float | None:
    """0.50, "0.50" or "0,50" (a Norwegian decimal comma) all mean 50 øre."""
    try:
        return float(str(v).replace(",", ".")) if v not in (None, "", False) else None
    except ValueError:
        return None


NORGESPRIS = _price((CONFIG.get("prices") or {}).get("norgespris"))

PANEL = PANELS.get(CONFIG.get("frame", {}).get("panel", "e1001"), PANELS["e1001"])
