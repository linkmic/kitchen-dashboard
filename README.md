# Kitchen dashboard

A calm, picture-frame dashboard for the house in Slemmestad. It runs on the NUC and shows:

- **Weather** from MET Norway (Yr), with your own Netatmo outdoor reading
- **Buses** from Slemmestad, Odalsveien and Prestenga (Entur, real time)
- **Electricity**: Tibber price now and the next 24 hours, the cheapest window, and from Tibber Pulse: power bought from and sold to the grid, now and today
- **Oslofjord tunnel**: open, closed or convoy (Statens vegvesen)
- **Home**: front door lock (Yale Doorman via Verisure), room temperature and CO₂, Tesla and EX30 battery, heat pump, what's playing
- **Local news** from RHA, Budstikka and NRK, optionally summarised once a day by Claude

## It follows your day

The frame changes what it shows through the day (times are set in `schedule:` in `config.yaml`),
with a row of short tips at the top when something needs your attention:

| Mode | When (weekdays) | Left column | Right column |
|---|---|---|---|
| **Morning** | 05:30–09:00 | The 250E and 255E toward Oslo with "leave by" times, and the latest bus that reaches Oksenøyveien before 09:00 | Oslofjord tunnel, E18 Asker → Oslo driving time, Budstikka traffic updates, next 3 hours |
| **Day** | 09:00–16:00 | Today's temperature curve, 3 days, buses | Electricity price, today's use and cost, power now |
| **Dinner** | 16:00–19:00 | Electricity tonight: when to run the dishwasher | The evening's weather, power now, waste collection |
| **Evening** | 19:00–21:30 | Tomorrow: temperature curve, the bus to work (latest departures arriving at Oksenøyveien before 09:00), Oslofjord tunnel | Which car gets the charger tonight, waste collection |
| **Bedtime** | 21:30– | Charging plan and the night's prices | Tomorrow morning: weather, the bus to work, Oslofjord tunnel, waste collection |
| **Weekend** | Sat–Sun 07:00–16:00 | Today's weather | Electricity |

Every screen has the same frame: date and weather at the top, then a status bar with the
front door and both cars, then at most two tips (only for things that need
attention: unplugged car, bins out tonight, rain, frost, unlocked door, tunnel closed), two equal
columns, and local news at the bottom on the day, dinner and weekend screens.

| Morning | Bedtime |
|---|---|
| ![morning](docs/frame-morning.png) | ![bedtime](docs/frame-bedtime.png) |
| **Evening** | **Day** |
| ![evening](docs/frame-evening.png) | ![day](docs/frame-day.png) |

Some things stay in the same place on every screen: the date, the weather (measured on the
veranda), Stue's temperature and CO₂, and a status line under the date with the Oslofjord tunnel
(green dot open, red closed, yellow convoy, planned closures in red) and the front door
(green locked, red unlocked), and a second line with each car's charge and whether it is
charging, plugged in or disconnected.

The frame wakes more often in the morning (every 5 minutes) than at night, and wakes just after
each mode starts. The phone page at `:8080` follows the same schedule; tap the buttons at the
top to look at another mode. The images are simulations of the panel's six colours with sample
data for home, prices and tunnel.

**Charging with one charger.** There is one plug, and Tibber's smart charging picks the hours. So the
bedtime screen answers the question you actually have: *which car gets the charger tonight?* The
car with the lowest battery that is below its target (80 %) gets it; the other one "can wait".
If the wrong car is in the plug, or none is, a red tip says so. For the chosen car it shows
roughly when Tibber will charge (the cheapest hours before 07:00, or 09:00 at weekends) and the
estimated cost. It only advises: Tibber still does the charging. Set `charging.chargers: 2` if
you ever get a second plug.

## How it works

```
NUC (docker compose)
└── dashboard  ─ polls Entur, MET, RSS, Tibber, Vegvesen and Home Assistant
    ├── /           live page for phone/tablet (refreshes every minute, ?mode=… to preview a mode)
    ├── /frame      1600×1200 layout for the panel (?mode=… to preview a mode)
    ├── /frame.bin  that layout as a panel-ready 6-colour image (re-rendered every 5 minutes)
    └── /frame.png  the same as a PNG  (?preview=1 shows how it will look on e-ink)

reTerminal E1004 ─ wakes every 5–30 minutes depending on the mode, downloads /frame.bin if it changed, sleeps
```

Home Assistant only holds the logins for Netatmo, Tibber, Tesla, Volvo, Verisure (door lock), Sensibo,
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
Netatmo, Tibber, Tesla Fleet (or Teslemetry), Volvo, Verisure, Sensibo, Bluesound, Samsung
SmartThings and Google Cast/Android TV. Then create a long-lived token (your profile → Security)
for `HA_TOKEN`, and copy your entity ids into `config.yaml`.

## Keys

| Source | Where to get it | `.env` |
|---|---|---|
| Home Assistant | HA profile → Security → Long-lived access tokens | `HA_TOKEN` |
| Tibber | Nothing extra if Home Assistant has the Tibber integration (the default). Otherwise developer.tibber.com → Access token, and `prices.source: tibber` | `TIBBER_TOKEN` |
| Oslofjord tunnel and E18 driving time | Free DATEX II account from Statens vegvesen | `VEGVESEN_USER`, `VEGVESEN_PASSWORD` |
| Waste collection | Your street address (stays on the NUC, never in git) | `WASTE_ADDRESS` |
| News summary (optional) | platform.claude.com → API keys | `ANTHROPIC_API_KEY` |
| Weather, buses, news | No key needed | — |

The daily summary costs well under 1 kr a day. Without a key the frame shows plain headlines.

## Solar

SolarEdge's old API key no longer works, so solar comes from Tibber Pulse at the meter: it sees
what is sold to the grid (the surplus), not the panels' total production or the house's total
use. If the SolarEdge inverter has Modbus TCP enabled, Home Assistant's SolarEdge Modbus
integration can read real production on the local network without any API key.

## The frame

See [frame-client/e1004/README.md](frame-client/e1004/README.md) for flashing the reTerminal E1004.

## Adjusting

- **Bus rows:** `buses:` in `config.yaml`. The quay id sets the direction; find ids at stoppested.entur.org.
- **Schedule and modes:** `schedule:` and `modes:` in `config.yaml`; walking time to each stop is `walk_minutes`.
- **Charging advice:** `capacity_kwh`, `charge_kw`, `target` and `plugged` per car; `charging.chargers` and `charging.ready_by`.
- **Quiet hours** (the frame doesn't wake and keeps the bedtime picture): `frame.quiet_hours`.
- **Tips:** `app/modes.py` (`tips()`); each mode's layout is in `app/templates/modes/`.
- **Layout and colours:** `app/templates/dashboard.html` and `app/static/dashboard.css`. On the frame,
  stick to the six panel colours (`--ink`, `--paper`, `--red`, `--yellow`, `--blue`, `--green`) so
  text stays sharp.

## Running without Docker

```bash
pip install -r requirements.txt && playwright install chromium
uvicorn app.main:app --port 8080
```
