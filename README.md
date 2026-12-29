# Kitchen dashboard

A calm, picture-frame dashboard for the house in Slemmestad. It runs on the NUC and shows:

- **Weather** from MET Norway (Yr), with your own Netatmo outdoor reading
- **Buses** from Slemmestad, Odalsveien and Prestenga (Entur, real time)
- **Electricity**: Tibber price now and the next 24 hours, the cheapest window, and from Tibber Pulse: power bought from and sold to the grid, now and today
- **Oslofjord tunnel**: open, closed or convoy (Statens vegvesen)
- **Home**: front door lock (Yale Doorman via Verisure), room temperature and CO₂, Tesla and EX30 battery, heat pump, what's playing
- **Local news** from RHA, Budstikka and NRK, optionally summarised once a day by Claude

## Wall tablet

A landscape tablet (e.g. a used Samsung Galaxy Tab A7) in Fully Kiosk Browser shows
**`http://<nuc>:8080/tablet`**: the colour layout scaled to fill the screen, with
a clock that ticks on the tablet between updates, and the front door, Stue, the tunnel and E18 in the status bar. Setup guide:
[docs/tablet.md](docs/tablet.md).

![tablet](docs/tablet.png)

## Two layouts

**The e-ink frame (reTerminal E1001, 7.5", black and white, 800×480)** gets a compact screen with
only what matters at a glance. Tunnel and E18 only appear, in the black alert line, when there is
news (closed, convoy, a closure tonight, or a queue):

![compact](docs/frame-e1001.png)

**The web page (phone, iPad, browser)** gets the full layout, built on the same rules as the compact
one (same blocks, road news only in the alert row), plus colour, the energy flow and battery bars:

![full](docs/frame.png)

`frame.panel` in `config.yaml` chooses the frame: `e1001` (compact, black and white) or `e1004`
(13.3" colour, full layout). `http://<nuc>:8080/compact` previews the compact screen in a browser.

The full layout:

- **Top:** date and weather (measured on the veranda), Stue's temperature and CO₂.
- **Status bar:** front door, Stue (temperature and CO₂), Oslofjordtunnelen (open, closed, convoy, or tonight's planned closure) and E18 (Normal, or the delay when it is 5 min or more). The cars are in "Laderen i natt" (on the e-ink compact screen they stay in the status bar).
- **Tips:** at most two, only when something needs attention: the wrong car in the charger,
  bins out tonight, rain, frost, an unlocked door at night, the tunnel closed. The time of day
  decides which of these are relevant (e.g. bins only in the afternoon and evening).
- **Weather:** today's temperature curve with rain, the next 3 days, then the Oslofjord tunnel
  and the E18 Asker → Oslo driving time.
- **Electricity and solar:** a flow diagram like Home Assistant's energy card: solar → house ↔ grid,
  each with power now (kW) and energy today (kWh), the arrow showing whether you're buying or
  selling. Below it: today's cost and what sold power earned. Everything else (hour by hour,
  self-sufficiency, the month's peak hours, spot prices) is on the Strøm page, see below. Solar today = the three SolarEdge lifetime counters now minus their values at
  midnight, both from Home Assistant (the midnight values from its history; nothing is stored by
  the dashboard). Grid figures come from Tibber Pulse; house use is worked out from both.
  With `prices.norgespris` set (0.50 kr/kWh in 2026), today's cost is the kWh bought × Norgespris,
  and sold power is shown at what Tibber paid for it (spot price). The charging estimate uses
  Norgespris too, and the "cheap/expensive power now" tips are off, since they save nothing then.
  Grid rent and monthly fees are not included.
- **Header:** the clock, the weekday and date with the week number, and on the day itself the name of
  a public holiday, official flag day, julaften or nyttårsaften (with a Norwegian flag on flag days). Holidays
  and flag days are worked out from the date (Easter included), nothing to fetch.
- **Weather warnings:** MET's farevarsler for the location (land only by default), first in the
  alert row: orange and red as alerts, yellow as warnings.
- **Buses:** the next 250E and 255E toward Oslo from Slemmestad and Odalsveien, with "leave by"
  times ("ca." means timetable, otherwise live from Entur). In the evening these are simply
  tomorrow's first departures.
- **Charging tonight:** which car gets the single charger, and when Tibber will likely charge it.
- **Waste collection:** the next collection days.

The phone page at `:8080` shows the same, stacked in one column (images use sample data for home,
prices, tunnel, E18 and waste).

On the tablet and phone pages, a row of big buttons along the bottom leads to the detail pages:
**Været**, **Strøm**, **Varme** and **Bilene**, each with a one-line summary (e.g. "1,8 kW nå · 3 kr i dag",
"Tibber senker 1 av 5"). The same row sits at the bottom of every detail page, with **Oversikt**
first and the page you are on filled in, so you can go straight from one page to another. The
weather and energy blocks on the overview can also be tapped. The tablet goes back to the
overview by itself after a few idle minutes.

## Heating page

`/tablet/varme` on the wall tablet (the **Varme** button at the bottom) and `/varme` on a phone:
one column per room, with a card per heat pump (Sensibo) or panel heater (Mill): the room
temperature, the target temperature (− / +), an on/off slider switch, and for heat pumps the mode (Varme, Kjøling)
and fan speed (Lav, Middels, Middels+, Høy, Maks; M and M+ on a phone). Which modes and fan speeds
get buttons is set with `heating.modes` / `heating.fans`; a setting without a button (e.g. fan on
Auto from the remote) is still named on the card.
The tablet goes back to the overview after three minutes without a touch.

![Heating page](docs/heating.png)

Set it up under `heating:` in `config.yaml`. `/api/debug/heaters` lists the heater devices in Home
Assistant with all their entities and the integration each comes from. The Mill heaters show up
twice, once from Mill and once from Tibber: give a unit Tibber's entities (`comfort`, `setpoint`,
`current`, `power`) and the page shows and changes those, with the Mill climate entity (`entity:`)
as fallback. Tibber's integration gives them as read-only sensors: such a heater is run by Tibber's
smart heating (smart varmestyring), so its card is marked **Smart** and shows, with no buttons,
just the wanted temperature and Tibber's status in its own words: *varmer* while the room is below
what Tibber heats to right now, *balanserer* once it is there, or *avslått*. The room temperature for that
comes from the heater itself (the Mill climate entity's `current_temperature`), since Tibber's copy in
Home Assistant can be hours old; Tibber's `current` is used only when the heater gives none.

Safety: the server only changes the units listed in `heating:`, only within the unit's own range
and `min_temp`–`max_temp` (5–28 °C by default), and only the modes and fan speeds the unit offers.
Requests must carry an `X-Dashboard` header, which a web page from another site can't send, so a
link or page elsewhere can't change the heat through someone's browser. There is no login: anyone
on your home network can use the page, so keep guest Wi-Fi isolated from it.

## Bil page

The overview shows each car's battery and whether it is charging, plugged in or not; tap the
block or the **Bilene** button for `/tablet/bil` (or `/bil` on a phone). One column per car with
whatever its Home Assistant integration offers:

- battery, range and charge limit; charging power and when it is done
- tonight's charging plan (which car gets the charger, the hours and the cost), moved here from
  the overview; the e-ink frame keeps it, since it has no detail pages
- cabin and outdoor temperature, and **Start varme** / **Stopp varme**: a Tesla's climate entity is
  turned on and off, a Volvo's climatisation start / stop buttons are pressed. This is the only
  thing the page can send to a car (POST `/api/cars`, same X-Dashboard check as the heating page).
  Volvo gives no climatisation status, so both buttons are shown. A car seen only through Tibber's integration (as
  the Tesla is here) has no cabin heater entity, so its column shows battery and charging only
- doors locked, home or away, odometer, and when the car last reported

The entities are found from the car's `match:` word, like the battery and charging sensors;
`/api/debug/cars` shows what was found (`cars_page`) and every entity that matched. Any of them can
be set in config.yaml instead (`limit`, `power`, `finish`, `odometer`, `inside`, `outside`,
`climate`, `climate_start`, `climate_stop`, `climate_status`, `lock`, `location`).

## Strøm page

The **Strøm** button at the bottom (or the **Strøm** block) opens `/tablet/strom`; or open
`/strom` on a phone. The overview keeps only the energy flow and today's totals and cost; the
page has the rest:

- **Nå og i dag:** the energy flow, today's cost (at Norgespris), what sold power earned, and how
  self-sufficient the house was.
- **Time for time i dag:** a bar per hour. Above the line is what the house used, split into bought
  power and its own solar power; below the line is what was sold. Tap an hour for its numbers and
  that hour's spot price.
- **Effekttopper:** this month's highest hour of bought power on each of the three highest days,
  and their average, which sets the capacity part of the grid rent (see `energy.capacity_steps`
  in `config.example.yaml` to show the step).
- **Spotpris time for time:** today's and (after about 13:00) tomorrow's spot prices, with the
  Norgespris you actually pay as a dashed line. Tap an hour for its price.

![Strøm page](docs/energy.png)

The hourly numbers come from Home Assistant's long-term statistics for the Tibber Pulse counters
and the inverters' energy counters, read over its websocket API (as Home Assistant's own energy
dashboard does). If a counter has no statistics, its recorded history is used instead.
`/api/debug/energy` shows which was used for each counter.

## How it works

```
NUC (docker compose)
└── dashboard  ─ polls Entur, MET, RSS, Tibber, Vegvesen and Home Assistant
    ├── /           live page for phone/tablet (refreshes every minute)
    ├── /frame      what the frame shows (compact 800×480 for the E1001; ?layout=rich for the full one)
    ├── /compact    the compact screen, for checking in a browser
    ├── /frame.bin  that screen as a panel-ready image (1-bit for the E1001, 6-colour for the E1004)
    └── /frame.png  the same as a PNG  (?preview=1 shows how it will look on e-ink)

reTerminal E1001 ─ wakes every 10 minutes, downloads /frame.bin (48 KB) if it changed, sleeps
```

### How often each service is asked

Only the NUC talks to the services, however many screens are open; the screens just read the
NUC's copy. Intervals are in `SOURCES` in `app/main.py`.

| Service | Day | Night (00–05) | Notes |
|---|---|---|---|
| Entur (buses) | 1 min | 10 min | real-time departures, one request per stop |
| Home Assistant | 1 min | 1 min | local, on the same NUC |
| Home Assistant statistics | 5 min | 15 min | hourly numbers for the Strøm page |
| MET forecast, sunrise | ≤ 10 min | ≤ 10 min | reuses the answer until its `Expires`, then asks with `If-Modified-Since`; sunrise once a day |
| MET warnings | ≤ 15 min | ≤ 15 min | as above |
| Vegvesen tunnel | 5 min | 10 min | |
| Vegvesen travel time | 5 min | 15 min | route names once a day |
| Budstikka traffic | 5 min | 15 min | |
| RSS news | 15 min | 1 h | Claude summary 3 times a day, if turned on |
| Tibber prices (via HA) | about twice a day | | cached on disk; backs off if rate-limited |
| Min Renovasjon | every 6 h | | address looked up once |

A source that fails is asked again after 2×, 4× … its interval (up to 30 minutes), or as long as
the service asks with `Retry-After`.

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

Solar production comes from Home Assistant's SolarEdge sensors: `sensor.solaredge_total_power` for
live power and the three inverters' lifetime energy counters for today's production (set under
`home_assistant.energy` in `config.yaml`). Set `solar_max_kw` to the system's peak: live readings
more than 10 % above it are ignored and the last good reading is kept (for up to five minutes),
since SolarEdge over Modbus can briefly pair a power value with the wrong scale factor at dawn and
dusk and show, say, 16 kW instead of 16 W.

## The frame

See [frame-client/e1001/README.md](frame-client/e1001/README.md) for flashing the reTerminal E1001
(or [frame-client/e1004](frame-client/e1004/README.md) for the 13.3" colour E1004).

## Adjusting

- **Bus rows:** `buses:` in `config.yaml`. The quay id sets the direction; find ids at stoppested.entur.org.
- **Buses:** `morning_buses:` in `config.yaml` (lines and stops shown); walking time to each stop is `walk_minutes`.
- **Tip timing:** `schedule:` decides when tips such as "put the bins out" are relevant. The tablet and
  live page leave the bins tip out, since their Søppeltømming cell already lights up; the e-ink frames keep it.
- **Charging advice:** `capacity_kwh`, `charge_kw`, `target` and `plugged` per car; `charging.chargers` and `charging.ready_by`.
- **Quiet hours** (the frame doesn't wake and keeps the bedtime picture): `frame.quiet_hours`.
- **Tips:** `app/modes.py` (`tips()`); the layout is `app/templates/screen.html`.
- **Layout and colours:** `app/templates/dashboard.html` and `app/static/dashboard.css`. On the frame,
  stick to the six panel colours (`--ink`, `--paper`, `--red`, `--yellow`, `--blue`, `--green`) so
  text stays sharp.

## Running without Docker

```bash
pip install -r requirements.txt && playwright install chromium
uvicorn app.main:app --port 8080
```
