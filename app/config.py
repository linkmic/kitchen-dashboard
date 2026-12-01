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
