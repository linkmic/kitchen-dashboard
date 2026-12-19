# Wall tablet (Samsung Galaxy Tab A7, landscape) with Fully Kiosk Browser

The dashboard has its own tablet page: **`http://<nuc>:8080/tablet`**. It is drawn on a canvas
1000 px high, widened to the screen's shape (the Tab A7 in Fully's full screen is 1334 × 800 CSS
pixels at DPR 1.5) and scaled to fill it edge to edge. It reloads itself every minute.

In Chrome the address bar and Android's bars take about 170 px (viewport 1334 × 632), so the
page shows with bands at the sides there; in Fully with full screen on it fills the screen.

Menu names below can differ slightly between Fully Kiosk versions.

## 1. Prepare the tablet

1. Reset it if needed, connect to Wi-Fi, and update Android (Settings → Software update).
2. **Protect the battery:** Settings → Battery → More battery settings → **Protect battery** on.
   It stops charging at 85 %, which matters for a tablet that is plugged in all the time.
3. Install **Fully Kiosk Browser & App Lockdown** from Google Play, and buy the **Plus** licence
   in the app (needed for motion detection, the sleep schedule and kiosk lock).

## 2. Fully Kiosk settings

| Where | Setting |
|---|---|
| Web Content Settings | **Start URL:** `http://p28-hass.home:8080/tablet` (use the NUC's IP address, e.g. `http://192.168.1.20:8080/tablet`, if the tablet can't resolve `.home` names) |
| Web Auto Reload | **Auto reload on network reconnect:** on · **Auto reload after page error:** on |
| Web Browsing Settings | **Enable pull to refresh:** off · **Enable zoom:** off |
| Web Zoom and Scaling | **Load overview mode:** off · **Use wide viewport:** on · **Initial scale:** 0 (automatic) |
| Web Auto Reload | **Auto reload after:** leave empty: the page fetches new data every minute itself, without reloading |
| Fullscreen / Appearance | **Fullscreen mode:** on (hides the status and navigation bars) |
| Device Management | **Keep screen on:** on · **Launch on boot:** on · **Screen orientation:** landscape |
| Motion Detection (Plus) | **Visual motion detection:** on · **Turn screen on on motion:** on · **Screen off timer:** e.g. 300 s (screen goes off 5 minutes after the last movement) |
| Sleep schedule (Plus) | Screen off **00:00–05:30** (or as you like); it wakes on motion anyway |
| Kiosk Mode (Plus) | **Enable kiosk mode:** on, with a PIN, so nobody leaves the dashboard by accident |

Tips:
- If the page ever comes up zoomed in or cut off, check the zoom settings above. The page itself locks
  zoom and scales to the screen.
- Point the camera away from windows so it doesn't wake on movement outside.
- If the screen wakes too easily, lower the motion detection sensitivity.

## 3. Mounting

- Landscape, roughly at eye height where you pass.
- A slim magnetic or flush wall mount for 10.4" with an opening for the USB-C cable
  (the port is on the short edge, so the cable leaves from the side).
- A 15 W USB-C charger with a long cable, hidden in the wall or a painted cable channel.
- Leave a little air behind the tablet; the battery is happier when it stays cool.
