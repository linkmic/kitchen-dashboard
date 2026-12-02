"""Geometry for the SVG charts, computed in Python so the templates stay simple."""


def temp_curve(hours: list[dict], width: int = 700, height: int = 250, every: int | None = None,
               compact: bool = False) -> dict | None:
    """Temperature line with labels and weather icons every `every` hours, rain bars below.
    hours: [{"time": "14", "temp": 8, "precip": 0.4, "icon": "rain"}, ...]"""
    if not hours or len(hours) < 2:
        return None
    n = len(hours)
    every = every or max(1, round(n / 8))       # about 8 labels whatever the length
    # compact: no weather icons and smaller bands, for the 800x480 frame
    top, icon_band, bottom_labels, rain_band, label_gap = (2, 0, 18, 12, 22) if compact else (4, 46, 26, 30, 24)
    plot_top = top + icon_band + label_gap     # room for the temperature labels above the line
    plot_bottom = height - bottom_labels - rain_band - 8
    temps = [h["temp"] for h in hours]
    lo, hi = min(temps), max(temps)
    if hi - lo < 4:                            # keep a flat day looking flat, not dramatic
        mid = (hi + lo) / 2
        lo, hi = mid - 2, mid + 2
    step = width / n

    def x(i):
        return round(step * i + step / 2, 1)

    def y(t):
        return round(plot_bottom - (t - lo) / (hi - lo) * (plot_bottom - plot_top), 1)

    pts = [(x(i), y(h["temp"])) for i, h in enumerate(hours)]
    path = "M" + " L".join(f"{px},{py}" for px, py in pts)
    rain_max = max(3.0, max(h["precip"] for h in hours))
    rain_base = height - bottom_labels - 4
    marks = [i for i in range(n) if i % every == 0]
    return {
        "width": width, "height": height, "path": path,
        "labels": [{"x": pts[i][0], "y": pts[i][1] - 12, "text": f'{hours[i]["temp"]}°',
                    "neg": hours[i]["temp"] < 0} for i in marks],
        "dots": [{"x": pts[i][0], "y": pts[i][1]} for i in marks],
        "icons": [] if compact else [{"x": pts[i][0] - 21, "y": top, "kind": hours[i]["icon"]} for i in marks],
        "hours": [{"x": pts[i][0], "y": height - 4, "text": hours[i]["time"]} for i in marks],
        "bars": [{"x": round(step * i + step * 0.2, 1), "w": round(step * 0.6, 1),
                  "h": round(h["precip"] / rain_max * rain_band, 1), "base": rain_base}
                 for i, h in enumerate(hours) if h["precip"] >= 0.1],
        "rain_base": rain_base,
    }
