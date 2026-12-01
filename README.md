# Kitchen dashboard

A calm, picture-frame dashboard for the house in Slemmestad. It runs on the NUC and shows:

- **Weather** from MET Norway (Yr), with your own Netatmo outdoor reading
- **Buses** from Slemmestad, Odalsveien and Prestenga (Entur, real time)
- **Electricity**: Tibber price now and the next 24 hours, the cheapest window, solar production, house consumption
- **Oslofjord tunnel**: open, closed or convoy (Statens vegvesen)
- **Home**: Verisure alarm, room temperature and CO₂, Tesla and EX30 battery, heat pump, what's playing
- **Local news** from RHA, Budstikka and NRK, optionally summarised once a day by Claude

It has two views:

| Picture frame (Seeed reTerminal E1004, 13.3" colour e-ink) | Phone and tablet |
|---|---|
| ![frame](docs/frame-preview.png) | ![phone](docs/phone.png) |

The frame image above is a simulation of the six e-ink colours. Home, prices and tunnel show sample data until their keys are added.

## How it works

```
NUC (docker compose)
└── dashboard  ─ polls Entur, MET, RSS, Tibber, Vegvesen and Home Assistant
    ├── /           live page for phone/tablet (refreshes every minute)
    ├── /frame      1600×1200 layout for the panel
    ├── /frame.bin  that layout as a panel-ready 6-colour image (re-rendered every 5 minutes)
    └── /frame.png  the same as a PNG  (?preview=1 shows how it will look on e-ink)

reTerminal E1004 ─ wakes every 10 minutes, downloads /frame.bin if it changed, sleeps
```

Home Assistant only holds the logins for Netatmo, SolarEdge, Tesla, Volvo, Verisure, Sensibo,
Bluesound and the TVs. No automations are needed.

## Install on the NUC

```bash
git clone https://github.com/linkmic/kitchen-dashboard.git
cd kitchen-dashboard
cp config.example.yaml config.yaml
cp .env.example .env          # then fill in the keys you have
docker compose up -d --build
```

Open `http://p28-hass.home:8080` on your phone. Everything starts in demo mode, so the page
looks complete straight away; each source switches to real data as soon as its key is in `.env`
(restart with `docker compose up -d` after editing).

**Home Assistant.** If Home Assistant already runs on the NUC, leave `home_assistant.url` as
`http://host.docker.internal:8123`. If not, start the bundled one with
`docker compose --profile hass up -d`, open `http://p28-hass.home:8123`, and add the integrations:
Netatmo, SolarEdge, Tesla Fleet (or Teslemetry), Volvo, Verisure, Sensibo, Bluesound, Samsung
SmartThings and Google Cast/Android TV. Then create a long-lived token (your profile → Security)
for `HA_TOKEN`, and copy your entity ids into `config.yaml`.

## Keys

| Source | Where to get it | `.env` |
|---|---|---|
| Home Assistant | HA profile → Security → Long-lived access tokens | `HA_TOKEN` |
| Tibber | developer.tibber.com → Access token | `TIBBER_TOKEN` |
| Oslofjord tunnel | Free DATEX II account from Statens vegvesen | `VEGVESEN_USER`, `VEGVESEN_PASSWORD` |
| News summary (optional) | platform.claude.com → API keys | `ANTHROPIC_API_KEY` |
| Weather, buses, news | No key needed | — |

The daily summary costs well under 1 kr a day. Without a key the frame shows plain headlines.

## The frame

See [frame-client/e1004/README.md](frame-client/e1004/README.md) for flashing the reTerminal E1004.

## Adjusting

- **Bus rows:** `buses:` in `config.yaml`. The quay id sets the direction; find ids at stoppested.entur.org.
- **Quiet hours** (the frame sleeps and keeps its picture): `frame.quiet_hours`.
- **Layout and colours:** `app/templates/dashboard.html` and `app/static/dashboard.css`. On the frame,
  stick to the six panel colours (`--ink`, `--paper`, `--red`, `--yellow`, `--blue`, `--green`) so
  text stays sharp.

## Running without Docker

```bash
pip install -r requirements.txt && playwright install chromium
uvicorn app.main:app --port 8080
```
