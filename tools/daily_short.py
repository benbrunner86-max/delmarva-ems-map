#!/usr/bin/env python3
"""Makes the daily Delmarva forecast Short (1080x1920, about 30 seconds, no narration).

    python3 tools/daily_short.py                 # today's Short -> $SHORTS_DIR/YYYY-MM-DD.mp4 (+ .txt)
    python3 tools/daily_short.py --sample        # from built-in sample data (for testing, no network)

Forecast and alerts come from the National Weather Service (api.weather.gov, public domain).
Each day is different in what it shows, not only how it looks:
  - the opening headline is written from the day's weather (an alert, rain timing, a big temperature
    change from yesterday, the warmest and coldest towns...)
  - the order follows the day: alerts first when there are any, rain timing when rain is the story
  - the look follows the sky (sunny, cloudy, rain, snow, storms, fog), with matching weather motion
  - one rotating segment that changes by day and conditions: weekend outlook (Thu/Fri), week ahead (Mon),
    wind (breezy days), tonight's lows (cold nights), daylight, the change since yesterday,
    and yesterday's calls on the map (counts only)
"""
import datetime as dt
import json
import math
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import cairocffi as cairo

ROOT = Path(__file__).resolve().parent.parent
TZ = ZoneInfo("America/New_York")
W, H, FPS = 1080, 1920, 24
OUT_DIR = Path(os.environ.get("SHORTS_DIR") or "/var/lib/delmarva/shorts")
HISTORY = Path(os.environ.get("HISTORY_FILE") or "/var/lib/delmarva/history.json")
UA = {"User-Agent": "DelmarvaIncidentsNow/1.0 (daily forecast video; gohavefunmedia@gmail.com)",
      "Accept": "application/geo+json"}
FONT = "Inter"     # falls back to DejaVu Sans when Inter isn't installed

# county seats (New Castle is left out: the map covers only its Smyrna/Newark corner)
SEATS = [
    ("Elkton", "Cecil", 39.607, -75.833), ("Chestertown", "Kent", 39.209, -76.067),
    ("Centreville", "Queen Anne's", 39.042, -76.066), ("Dover", "Kent (DE)", 39.158, -75.524),
    ("Denton", "Caroline", 38.885, -75.827), ("Easton", "Talbot", 38.774, -76.076),
    ("Cambridge", "Dorchester", 38.563, -76.078), ("Georgetown", "Sussex", 38.690, -75.385),
    ("Salisbury", "Wicomico", 38.361, -75.599), ("Princess Anne", "Somerset", 38.203, -75.692),
    ("Snow Hill", "Worcester", 38.177, -75.392), ("Accomac", "Accomack", 37.719, -75.666),
    ("Eastville", "Northampton", 37.352, -75.945),
]
COUNTY_STATE = {"Kent (DE)": "DE", "Sussex": "DE", "Accomack": "VA", "Northampton": "VA"}

# ------------------------------------------------------------------ data

def http_json(url, params=None):
    import httpx
    for attempt in range(4):
        try:
            r = httpx.get(url, params=params, headers=UA, timeout=30, follow_redirects=True)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"NWS didn't answer: {url}")


def load_state():
    try:
        return json.loads((OUT_DIR / "state.json").read_text())
    except Exception:
        return {}


def fetch(state):
    grids = state.setdefault("grids", {})
    seats = []
    for name, county, lat, lon in SEATS:
        url = grids.get(name)
        if not url:
            url = http_json(f"https://api.weather.gov/points/{lat},{lon}")["properties"]["forecast"]
            grids[name] = url
        periods = http_json(url)["properties"]["periods"]
        seats.append({"name": name, "county": county, "lat": lat, "lon": lon, "periods": periods})
        time.sleep(0.5)
    alerts = {}
    for s in seats:
        try:
            feats = http_json("https://api.weather.gov/alerts/active", {"point": f"{s['lat']},{s['lon']}"})["features"]
        except Exception:
            feats = []
        for f in feats:
            p = f["properties"]
            if p.get("status") != "Actual" or p.get("messageType") == "Cancel":
                continue
            a = alerts.setdefault(p["event"], {"event": p["event"], "counties": [], "ends": p.get("ends") or p.get("expires"),
                                               "severity": p.get("severity", "")})
            if s["county"] not in a["counties"]:
                a["counties"].append(s["county"])
        time.sleep(0.3)
    return seats, list(alerts.values())


def sample():
    """Sample data in the NWS format, for testing without the network."""
    rnd = random.Random(int(os.environ.get("SAMPLE_SEED", "3")))
    kinds = ["Sunny", "Mostly Sunny", "Partly Sunny", "Chance Rain Showers", "Rain Likely", "Mostly Cloudy",
             "Slight Chance Snow Showers", "Patchy Fog then Mostly Sunny", "Chance Showers And Thunderstorms"]
    base = rnd.randint(30, 85)
    lead = rnd.choice(kinds)
    seats = []
    start = dt.datetime.now(TZ).replace(hour=6, minute=0, second=0, microsecond=0)
    for i, (name, county, lat, lon) in enumerate(SEATS):
        per = []
        hi = base + rnd.randint(-3, 3) + int((39.6 - lat) * 3)
        for d in range(14):
            day = d % 2 == 0
            k = lead if rnd.random() < .7 else rnd.choice(kinds)
            t = start + dt.timedelta(hours=12 * d)
            pop = 70 if "Likely" in k else 40 if "Chance" in k else 20 if "Slight" in k else None
            per.append({"name": ["Today", "Tonight"][d % 2] if d < 2 else t.strftime("%A") + ("" if day else " Night"),
                        "isDaytime": day, "startTime": t.isoformat(),
                        "temperature": hi + rnd.randint(-2, 2) + (d // 2) * rnd.choice([-2, 1, 3]) - (0 if day else rnd.randint(10, 16)),
                        "shortForecast": k, "probabilityOfPrecipitation": {"value": pop},
                        "windSpeed": rnd.choice(["5 mph", "5 to 10 mph", "10 to 15 mph", "15 to 25 mph"]),
                        "windDirection": rnd.choice(["N", "NW", "W", "SW", "S", "SE", "E", "NE"])})
        seats.append({"name": name, "county": county, "lat": lat, "lon": lon, "periods": per})
    alerts = []
    if rnd.random() < .5:
        alerts = [{"event": rnd.choice(["Wind Advisory", "Coastal Flood Advisory", "Winter Weather Advisory", "Dense Fog Advisory"]),
                   "counties": ["Talbot", "Dorchester", "Somerset", "Wicomico"], "ends": (start + dt.timedelta(hours=10)).isoformat(),
                   "severity": "Moderate"}]
    return seats, alerts


def today_parts(seat, now):
    """(today's daytime period or None, tonight's period)"""
    p = seat["periods"]
    # before 6 a.m. the NWS list still starts with the night that's ending ("Overnight"); today comes next
    if len(p) > 1 and not p[0]["isDaytime"] and p[1]["isDaytime"] and p[1]["startTime"][:10] == now.date().isoformat():
        p = p[1:]
    if p and p[0]["isDaytime"]:
        return p[0], p[1] if len(p) > 1 else None
    return None, p[0] if p else None


def pop(per):
    v = (per or {}).get("probabilityOfPrecipitation") or {}
    return v.get("value") or 0


def nice(t):
    return re.sub(r"\b(And|Then|Of|In)\b", lambda m: m.group(1).lower(), t or "")


def wind_max(per):
    nums = [int(n) for n in re.findall(r"\d+", (per or {}).get("windSpeed", ""))]
    return max(nums) if nums else 0


def sky(text, night=False):
    t = (text or "").lower()
    if "thunder" in t:
        return "storm"
    if "snow" in t or "flurr" in t or "sleet" in t or "freezing" in t or "wintry" in t:
        return "snow"
    if "rain" in t or "shower" in t or "drizzle" in t:
        return "rain"
    if "fog" in t or "haze" in t:
        return "fog"
    if "cloudy" in t or "overcast" in t or "partly sunny" in t:
        return "cloud"
    if "partly" in t or "mostly sunny" in t or "mostly clear" in t or "partly cloudy" in t:
        return "partly"
    return "moon" if night else "sun"


def yesterday_calls(now):
    try:
        h = json.loads(HISTORY.read_text())
    except Exception:
        return None
    cut = now.timestamp() - 24 * 3600
    n = {"fire": 0, "crash": 0, "medical": 0, "other": 0}
    for r in h.values():
        if (r.get("first_called") or 0) >= cut and r.get("source") not in ("Power",):
            c = r.get("category") or "other"
            n[c if c in n else "other"] += 1
    return n if sum(n.values()) else None


# ------------------------------------------------------------------ story (what today's Short says)

def plural_list(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def short_counties(cs):
    if len(cs) >= 6:
        return f"{len(cs)} counties"
    return plural_list([c.replace(" (DE)", "") for c in cs])


def build_story(seats, alerts, state, now):
    rows = []
    for s in seats:
        d, n = today_parts(s, now)
        rows.append({"name": s["name"], "county": s["county"], "lat": s["lat"], "lon": s["lon"],
                     "hi": d["temperature"] if d else None, "lo": n["temperature"] if n else None,
                     "fc": nice((d or n or {}).get("shortForecast", "")), "fc_night": nice((n or {}).get("shortForecast", "")),
                     "pop": max(pop(d), pop(n)), "pop_day": pop(d), "pop_night": pop(n),
                     "wind": max(wind_max(d), wind_max(n)), "wdir": (d or n or {}).get("windDirection", ""),
                     "sky": sky((d or n or {}).get("shortForecast", ""), night=d is None),
                     "periods": s["periods"]})
    his = [r for r in rows if r["hi"] is not None]
    skies = [r["sky"] for r in rows]
    order = ["storm", "snow", "rain", "fog", "cloud", "partly", "sun", "moon"]
    # the look: the most significant sky that covers at least a third of the seats
    theme = next((k for k in order if skies.count(k) >= max(2, len(rows) // 3)), max(set(skies), key=skies.count))
    hot = his and max(r["hi"] for r in his) >= 88
    cold = his and min(r["hi"] for r in his) <= 34

    prev = state.get("last_highs", {})
    deltas = [r["hi"] - prev[r["name"]] for r in his if r["name"] in prev]
    avg_delta = round(sum(deltas) / len(deltas)) if deltas else None

    warm = max(his, key=lambda r: r["hi"]) if his else None
    coolest = min(his, key=lambda r: r["hi"]) if his else None
    wettest = max(rows, key=lambda r: r["pop"])
    windy = max(r["wind"] for r in rows)
    lows = [r for r in rows if r["lo"] is not None]
    coldest_night = min(lows, key=lambda r: r["lo"]) if lows else None

    # headline: the most important thing about today, in plain words
    headline, sub = None, None
    big_alerts = sorted(alerts, key=lambda a: ({"Extreme": 0, "Severe": 1, "Moderate": 2}.get(a["severity"], 3), -len(a["counties"])))
    if big_alerts:
        a = big_alerts[0]
        headline = a["event"] if len(a["counties"]) > 2 else f"{a['event']} for {short_counties(a['counties'])}"
        sub = short_counties(a["counties"]) if len(a["counties"]) > 2 else "Here's what to expect today"
    elif wettest["pop"] >= 50:
        when = "today" if wettest["pop_day"] >= 50 else "tonight"
        kind = {"snow": "Snow", "storm": "Storms"}.get(wettest["sky"], "Rain")
        n_wet = sum(1 for r in rows if r["pop"] >= 50)
        headline = f"{kind} likely {when}" + (" across the Shore" if n_wet >= len(rows) * .6 else f" in {wettest['name']}")
        sub = f"Up to {wettest['pop']}% chance"
    elif avg_delta is not None and abs(avg_delta) >= 7:
        headline = f"About {abs(avg_delta)}° {'warmer' if avg_delta > 0 else 'colder'} than yesterday"
        sub = f"Highs from {coolest['hi']}° to {warm['hi']}°"
    elif windy >= 20:
        headline = "A breezy day on Delmarva"
        sub = f"Winds up to {windy} mph"
    elif coldest_night and coldest_night["lo"] <= 28:
        headline = f"A cold night ahead: {coldest_night['lo']}° in {coldest_night['name']}"
        sub = "Bundle up after sunset"
    elif hot:
        headline = f"Heating up: {warm['hi']}° in {warm['name']}"
        sub = "Stay hydrated"
    elif warm and coolest:
        headline = f"{warm['hi']}° in {warm['name']}, {coolest['hi']}° in {coolest['name']}"
        sub = {"sun": "Plenty of sunshine", "partly": "Sun and some clouds", "cloud": "A gray day",
               "fog": "Watch for fog early"}.get(theme, rows[0]["fc"])
    else:
        headline = f"Tonight: lows near {round(sum(r['lo'] for r in lows) / len(lows))}°" if lows else "Delmarva forecast"
        sub = rows[0]["fc_night"]

    # the rotating segment(s)
    wd = now.weekday()
    extras = []
    if wd in (3, 4):
        extras.append("weekend")
    elif wd == 0:
        extras.append("week")
    if windy >= 18 and "wind" not in extras:
        extras.append("wind")
    if coldest_night and coldest_night["lo"] <= 32:
        extras.append("tonight")
    rot = ["daylight", "change", "calls", "tonight", "rain_timing"]
    k = now.timetuple().tm_yday
    for i in range(len(rot)):
        cand = rot[(k + i) % len(rot)]
        if cand in extras:
            continue
        if cand == "change" and avg_delta is None:
            continue
        if cand == "calls" and not yesterday_calls(now):
            continue
        if cand == "rain_timing" and wettest["pop"] < 30:
            continue
        extras.append(cand)
        break
    extras = extras[:2] if alerts else extras[:3]

    return {"rows": rows, "alerts": big_alerts[:2], "theme": theme, "hot": hot, "cold": cold,
            "headline": headline, "sub": sub, "avg_delta": avg_delta, "extras": extras,
            "warm": warm, "coolest": coolest, "coldest_night": coldest_night, "windy": windy, "now": now}


# ------------------------------------------------------------------ looks

THEMES = {   # background top, bottom, accent, particle style
    "sun":    ((0.05, 0.20, 0.42), (0.98, 0.62, 0.25), (1.0, 0.82, 0.25), "rays"),
    "partly": ((0.07, 0.22, 0.40), (0.42, 0.62, 0.80), (1.0, 0.82, 0.25), "clouds"),
    "cloud":  ((0.13, 0.17, 0.23), (0.42, 0.48, 0.56), (0.75, 0.85, 0.95), "clouds"),
    "rain":   ((0.05, 0.09, 0.16), (0.17, 0.28, 0.40), (0.35, 0.72, 0.98), "rain"),
    "storm":  ((0.04, 0.04, 0.09), (0.25, 0.17, 0.36), (1.0, 0.82, 0.25), "storm"),
    "snow":   ((0.10, 0.16, 0.28), (0.62, 0.74, 0.88), (0.85, 0.95, 1.0), "snow"),
    "fog":    ((0.20, 0.23, 0.27), (0.56, 0.59, 0.62), (0.90, 0.92, 0.94), "fog"),
    "moon":   ((0.02, 0.04, 0.10), (0.10, 0.16, 0.32), (0.85, 0.88, 1.0), "stars"),
}
INK = (0.96, 0.98, 1.0)
DIM = (0.80, 0.86, 0.93)
NAVY = (0.043, 0.09, 0.149)
HOT = (1.0, 0.36, 0.23)


def temp_color(t):
    """Blue (cold) to red (hot), like a TV temperature map."""
    stops = [(10, (0.45, 0.35, 0.85)), (32, (0.30, 0.60, 0.95)), (45, (0.30, 0.80, 0.85)), (58, (0.45, 0.82, 0.45)),
             (70, (0.98, 0.84, 0.30)), (82, (0.98, 0.55, 0.20)), (95, (0.90, 0.20, 0.20))]
    if t is None:
        return (0.5, 0.55, 0.6)
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            f = max(0, min(1, (t - t0) / (t1 - t0)))
            return tuple(a + (b - a) * f for a, b in zip(c0, c1))
    return stops[-1][1]


def surf(w, h):
    return cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w), int(h))


def text_size(ctx, s, size, bold=True):
    ctx.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    e = ctx.text_extents(s)
    return e[4], e


def draw_text(ctx, s, x, y, size, color=INK, bold=True, align="left", max_w=None, shadow=True):
    w, e = text_size(ctx, s, size, bold)
    while max_w and w > max_w and size > 18:
        size *= 0.94
        w, e = text_size(ctx, s, size, bold)
    if align == "center":
        x -= w / 2
    elif align == "right":
        x -= w
    if shadow:
        ctx.set_source_rgba(0, 0, 0, 0.35)
        ctx.move_to(x + 3, y + 4)
        ctx.show_text(s)
    ctx.set_source_rgb(*color)
    ctx.move_to(x, y)
    ctx.show_text(s)
    return w


def wrap(ctx, s, size, max_w, bold=True):
    words, lines, cur = s.split(), [], ""
    for wd in words:
        t = (cur + " " + wd).strip()
        if text_size(ctx, t, size, bold)[0] <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    return lines


def rrect(ctx, x, y, w, h, r):
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def card(ctx, x, y, w, h, alpha=0.55, r=34):
    rrect(ctx, x, y, w, h, r)
    ctx.set_source_rgba(*NAVY, alpha)
    ctx.fill_preserve()
    ctx.set_source_rgba(1, 1, 1, 0.14)
    ctx.set_line_width(2)
    ctx.stroke()


def cloud_shape(ctx, cx, cy, s):
    ctx.new_sub_path()
    for dx, dy, r in ((-0.45, 0.10, 0.32), (-0.10, -0.12, 0.42), (0.35, 0.02, 0.34), (0.05, 0.18, 0.30)):
        ctx.arc(cx + dx * s, cy + dy * s, r * s, 0, 2 * math.pi)
        ctx.new_sub_path()
    rrect(ctx, cx - 0.75 * s, cy + 0.02 * s, 1.45 * s, 0.46 * s, 0.22 * s)


def icon(ctx, kind, cx, cy, s):
    """Weather icon about 2s wide, centered."""
    yellow, white, gray, blue = (1.0, 0.82, 0.25), (0.97, 0.98, 1.0), (0.78, 0.82, 0.88), (0.40, 0.75, 1.0)
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    if kind in ("sun", "partly"):
        sx, sy, sr = (cx, cy, 0.48 * s) if kind == "sun" else (cx - 0.3 * s, cy - 0.3 * s, 0.38 * s)
        ctx.set_source_rgb(*yellow)
        ctx.set_line_width(0.09 * s)
        for i in range(8):
            a = i * math.pi / 4
            ctx.move_to(sx + math.cos(a) * sr * 1.35, sy + math.sin(a) * sr * 1.35)
            ctx.line_to(sx + math.cos(a) * sr * 1.75, sy + math.sin(a) * sr * 1.75)
        ctx.stroke()
        ctx.arc(sx, sy, sr, 0, 2 * math.pi)
        ctx.fill()
        if kind == "partly":
            ctx.set_source_rgb(*white)
            cloud_shape(ctx, cx + 0.15 * s, cy + 0.2 * s, 0.75 * s)
            ctx.fill()
    elif kind == "moon":
        ctx.set_source_rgb(0.92, 0.93, 1.0)
        ctx.arc(cx, cy, 0.5 * s, 0, 2 * math.pi)
        ctx.arc_negative(cx + 0.28 * s, cy - 0.18 * s, 0.42 * s, 2 * math.pi, 0)
        ctx.fill()
    elif kind == "fog":
        ctx.set_source_rgb(*gray)
        ctx.set_line_width(0.13 * s)
        for i, w in enumerate((1.3, 1.0, 1.25)):
            y = cy - 0.35 * s + i * 0.35 * s
            ctx.move_to(cx - w / 2 * s, y)
            ctx.line_to(cx + w / 2 * s, y)
        ctx.stroke()
    else:
        ctx.set_source_rgb(*(gray if kind in ("rain", "storm", "cloud") else white))
        cloud_shape(ctx, cx, cy - 0.12 * s, 0.85 * s)
        ctx.fill()
        if kind == "rain":
            ctx.set_source_rgb(*blue)
            ctx.set_line_width(0.09 * s)
            for dx in (-0.4, 0, 0.4):
                ctx.move_to(cx + dx * s, cy + 0.42 * s)
                ctx.line_to(cx + dx * s - 0.12 * s, cy + 0.72 * s)
            ctx.stroke()
        elif kind == "snow":
            ctx.set_source_rgb(*white)
            for dx, dy in ((-0.4, 0.55), (0, 0.72), (0.4, 0.55)):
                ctx.arc(cx + dx * s, cy + dy * s, 0.08 * s, 0, 2 * math.pi)
                ctx.fill()
        elif kind == "storm":
            ctx.set_source_rgb(*yellow)
            ctx.move_to(cx + 0.05 * s, cy + 0.25 * s)
            ctx.line_to(cx - 0.22 * s, cy + 0.62 * s)
            ctx.line_to(cx - 0.02 * s, cy + 0.62 * s)
            ctx.line_to(cx - 0.15 * s, cy + 0.95 * s)
            ctx.line_to(cx + 0.25 * s, cy + 0.50 * s)
            ctx.line_to(cx + 0.04 * s, cy + 0.50 * s)
            ctx.close_path()
            ctx.fill()
    ctx.restore()


def background(theme):
    top, bot, _, _ = THEMES[theme]
    s = surf(W, H)
    c = cairo.Context(s)
    g = cairo.LinearGradient(0, 0, 0, H)
    g.add_color_stop_rgb(0, *top)
    g.add_color_stop_rgb(1, *bot)
    c.set_source(g)
    c.paint()
    v = cairo.RadialGradient(W / 2, H * 0.45, H * 0.2, W / 2, H * 0.45, H * 0.8)   # soft vignette
    v.add_color_stop_rgba(0, 0, 0, 0, 0)
    v.add_color_stop_rgba(1, 0, 0, 0, 0.45)
    c.set_source(v)
    c.paint()
    return s


class Motion:
    """Weather moving behind everything (rain streaks, snow, drifting clouds, sun rays, stars, fog)."""
    def __init__(self, style, seed):
        self.style = style
        r = random.Random(seed)
        n = {"rain": 140, "storm": 120, "snow": 110, "clouds": 7, "fog": 6, "stars": 90, "rays": 1}[style]
        self.p = [(r.random() * W, r.random() * H, r.random(), r.random()) for _ in range(n)]
        self.flash = sorted(r.uniform(4, 28) for _ in range(3)) if style == "storm" else []

    def draw(self, c, t):
        st = self.style
        if st in ("rain", "storm"):
            c.set_source_rgba(0.75, 0.85, 1.0, 0.28)
            c.set_line_width(2.4)
            for x, y, a, b in self.p:
                yy = (y + t * (1500 + 700 * a)) % (H + 80) - 40
                xx = (x - t * 260 - yy * 0.18) % W
                c.move_to(xx, yy)
                c.line_to(xx - 10, yy + 46 + 30 * b)
            c.stroke()
            for f in self.flash:
                if 0 <= t - f < 0.18:
                    c.set_source_rgba(1, 1, 1, 0.35 * (1 - (t - f) / 0.18))
                    c.paint()
        elif st == "snow":
            c.set_source_rgba(1, 1, 1, 0.75)
            for x, y, a, b in self.p:
                yy = (y + t * (110 + 120 * a)) % (H + 40) - 20
                xx = (x + math.sin(t * 1.3 + b * 6) * 26) % W
                c.arc(xx, yy, 3 + 5 * a, 0, 2 * math.pi)
                c.fill()
        elif st in ("clouds", "fog"):
            for x, y, a, b in self.p:
                xx = (x + t * (14 + 20 * a)) % (W + 700) - 350
                if st == "fog":
                    g = cairo.LinearGradient(0, y - 90, 0, y + 90)
                    g.add_color_stop_rgba(0, 1, 1, 1, 0)
                    g.add_color_stop_rgba(.5, 1, 1, 1, 0.10)
                    g.add_color_stop_rgba(1, 1, 1, 1, 0)
                    c.set_source(g)
                    c.rectangle(0, y - 90, W, 180)
                    c.fill()
                else:
                    c.set_source_rgba(1, 1, 1, 0.07 + 0.05 * b)
                    cloud_shape(c, xx, y * 0.9, 160 + 140 * a)
                    c.fill()
        elif st == "stars":
            for x, y, a, b in self.p:
                c.set_source_rgba(1, 1, 1, 0.25 + 0.45 * (0.5 + 0.5 * math.sin(t * (1 + 2 * a) + b * 9)))
                c.arc(x, y * 0.7, 1.5 + 2 * a, 0, 2 * math.pi)
                c.fill()
        elif st == "rays":
            c.save()
            c.translate(W * 0.85, -60)
            c.rotate(t * 0.05)
            for i in range(14):
                c.rotate(math.pi / 7)
                c.move_to(0, 0)
                c.line_to(-90, 1500)
                c.line_to(90, 1500)
                c.close_path()
                c.set_source_rgba(1, 0.95, 0.75, 0.035)
                c.fill()
            c.restore()


# ------------------------------------------------------------------ scenes
# A scene is a list of layers: (surface, x, y, appear_at_seconds). Layers slide up and fade in.

class Scene:
    def __init__(self, dur):
        self.dur = dur
        self.layers = []

    def layer(self, w, h, x, y, at=0.0):
        s = surf(w, h)
        self.layers.append((s, x, y, at))
        return cairo.Context(s)


def ease(f):
    f = max(0.0, min(1.0, f))
    return 1 - (1 - f) ** 3


def date_line(now):
    return now.strftime("%A, %B ") + str(now.day)


def scene_title(st, accent):
    sc = Scene(3.6)
    now = st["now"]
    c = sc.layer(W, 160, 0, 170, 0.0)
    draw_text(c, "DELMARVA WEATHER", W / 2, 70, 58, accent, align="center")
    draw_text(c, date_line(now), W / 2, 140, 46, DIM, bold=False, align="center")
    c = sc.layer(W, 420, 0, 640, 0.35)
    icon(c, st["rows"][5]["sky"] if st["theme"] not in ("storm", "snow", "rain") else st["theme"], W / 2, 210, 170)
    c = sc.layer(W, 520, 0, 1110, 0.7)
    lines = wrap(c, st["headline"], 92, W - 140)
    for i, ln in enumerate(lines[:3]):
        draw_text(c, ln, W / 2, 100 + i * 110, 92, INK, align="center")
    draw_text(c, st["sub"] or "", W / 2, 120 + len(lines[:3]) * 110, 50, accent, bold=False, align="center", max_w=W - 140)
    his = [r["hi"] for r in st["rows"] if r["hi"] is not None]
    los = [r["lo"] for r in st["rows"] if r["lo"] is not None]
    c = sc.layer(W, 130, 0, 1640, 1.0)
    card(c, 140, 0, W - 280, 120, 0.5, 30)
    parts = ([f"Highs {min(his)}°–{max(his)}°"] if his else []) + ([f"Lows {min(los)}°–{max(los)}°"] if los else [])
    draw_text(c, "   ·   ".join(parts), W / 2, 78, 46, INK, align="center", shadow=False)
    return sc


def scene_alerts(st, accent):
    sc = Scene(3.8 + 0.6 * len(st["alerts"]))
    c = sc.layer(W, 160, 0, 220, 0)
    w = draw_text(c, "WEATHER ALERTS", W / 2 + 50, 100, 70, (1.0, 0.82, 0.25), align="center")
    tx = W / 2 + 50 - w / 2 - 95                       # caution triangle
    c.move_to(tx + 38, 30); c.line_to(tx + 80, 104); c.line_to(tx - 4, 104); c.close_path()
    c.set_source_rgb(1.0, 0.82, 0.25); c.fill()
    c.set_source_rgb(*NAVY); c.rectangle(tx + 34, 52, 8, 30); c.fill(); c.arc(tx + 38, 93, 5, 0, 2 * math.pi); c.fill()
    y = 470
    for i, a in enumerate(st["alerts"]):
        c = sc.layer(W, 520, 0, y, 0.35 + 0.4 * i)
        card(c, 70, 10, W - 140, 480, 0.6)
        rrect(c, 70, 10, 22, 480, 11)
        c.set_source_rgb(*HOT)
        c.fill()
        lines = wrap(c, a["event"], 72, W - 260)
        for j, ln in enumerate(lines[:2]):
            draw_text(c, ln, 130, 120 + j * 86, 72, INK)
        yy = 150 + len(lines[:2]) * 86
        for j, ln in enumerate(wrap(c, short_counties(a["counties"]) if len(a["counties"]) >= 6 else plural_list(
                [x.replace(" (DE)", " (DE)") for x in a["counties"]]), 44, W - 260, bold=False)[:3]):
            draw_text(c, ln, 130, yy + j * 56, 44, DIM, bold=False)
        if a.get("ends"):
            try:
                e = dt.datetime.fromisoformat(a["ends"]).astimezone(TZ)
                draw_text(c, "Until " + e.strftime("%-I %p %A").replace("AM", "a.m.").replace("PM", "p.m."),
                          130, 450, 42, accent)
            except Exception:
                pass
        y += 560
    return sc


# map projection for the covered counties
LAT0, LAT1, LON0, LON1 = 37.08, 39.76, -76.48, -74.98
MAP_X, MAP_Y, MAP_H = 0, 250, 1420
KX = math.cos(math.radians(38.4))
_scale = MAP_H / (LAT1 - LAT0)
MAP_W = (LON1 - LON0) * KX * _scale


def proj(lat, lon):
    x = MAP_X + (W - 2 * MAP_X - MAP_W) / 2 + (lon - LON0) * KX * _scale
    y = MAP_Y + (LAT1 - lat) * _scale
    return x, y


def county_shapes():
    s = (ROOT / "web" / "counties.js").read_text()
    return json.loads(s[s.index("["):s.rindex("]") + 1])


def scene_map(st, accent, which="hi"):
    sc = Scene(6.8)
    rows = st["rows"]
    by_c = {r["county"]: r for r in rows}
    c = sc.layer(W, 200, 0, 90, 0)
    title = "TODAY'S HIGHS" if which == "hi" else "TONIGHT'S LOWS"
    draw_text(c, title, W / 2, 110, 76, accent, align="center")
    c = sc.layer(W, H - 300, 0, 0, 0.15)
    for cty in county_shapes():
        r = by_c.get(cty["n"])
        t = (r or {}).get(which)
        col = temp_color(t) if r else (0.35, 0.40, 0.46)
        for ring in cty["r"]:
            for i, (la, lo) in enumerate(ring):
                (c.move_to if i == 0 else c.line_to)(*proj(la, lo))
            c.close_path()
        c.set_source_rgba(*col, 0.80 if r else 0.35)
        c.fill_preserve()
        c.set_source_rgba(1, 1, 1, 0.9)
        c.set_line_width(2.2)
        c.set_line_join(cairo.LINE_JOIN_ROUND)
        c.stroke()
    # temperature labels in a column on each side, joined to the town by a line
    left = {"Chestertown", "Centreville", "Easton", "Cambridge", "Princess Anne", "Eastville"}
    for side in (True, False):
        col = sorted([r for r in rows if (r["name"] in left) == side and r.get(which) is not None], key=lambda r: -r["lat"])
        last = 250
        for i, r in enumerate(col):
            x, y = proj(r["lat"], r["lon"])
            ly = max(y - 60, last + 12)
            last = ly + 118
            bw, bh = 240, 118
            bx = 14 if side else W - bw - 14
            x0, y0 = min(bx, x) - 14, min(ly, y) - 14                    # layer = just the label and its line
            x1, y1 = max(bx + bw, x) + 14, max(ly + bh, y) + 14
            lc = sc.layer(x1 - x0, y1 - y0, x0, y0, 0.45 + i * 0.16 + (0 if side else 0.08))
            lc.translate(-x0, -y0)
            lc.set_source_rgba(1, 1, 1, 0.85)
            lc.set_line_width(2.5)
            ex = bx + bw if side else bx
            lc.move_to(ex, ly + bh / 2)
            lc.line_to(x, y)
            lc.stroke()
            lc.arc(x, y, 9, 0, 2 * math.pi)
            lc.set_source_rgb(*INK)
            lc.fill_preserve()
            lc.set_source_rgb(*NAVY)
            lc.set_line_width(3)
            lc.stroke()
            rrect(lc, bx, ly, bw, bh, 24)
            lc.set_source_rgba(*NAVY, 0.88)
            lc.fill()
            rrect(lc, bx if side else bx + bw - 12, ly, 12, bh, 6)         # color strip on the outer edge
            lc.set_source_rgb(*temp_color(r.get(which)))
            lc.fill()
            icon(lc, r["sky"] if which == "hi" else sky(r["fc_night"], True), bx + 58, ly + 50, 30)
            draw_text(lc, f"{r.get(which)}°", bx + bw - 22, ly + 70, 60, INK, align="right", shadow=False)
            draw_text(lc, r["name"], bx + bw / 2, ly + 104, 28, DIM, bold=False, align="center", max_w=bw - 30, shadow=False)
    c = sc.layer(W, 100, 0, H - 150, 1.0)
    if which == "hi" and st["warm"] and st["coolest"]:
        draw_text(c, f"Warmest {st['warm']['name']} {st['warm']['hi']}°  ·  Coolest {st['coolest']['name']} {st['coolest']['hi']}°",
                  W / 2, 60, 40, DIM, bold=False, align="center", max_w=W - 80)
    elif st["coldest_night"]:
        draw_text(c, f"Coldest: {st['coldest_night']['name']} {st['coldest_night']['lo']}°", W / 2, 60, 42, DIM,
                  bold=False, align="center")
    return sc


def scene_list(st, accent, rows, page, pages, layout):
    sc = Scene(5.2)
    c = sc.layer(W, 180, 0, 110, 0)
    draw_text(c, "COUNTY SEATS", W / 2, 80, 64, accent, align="center")
    draw_text(c, f"Today & tonight  ·  {page}/{pages}", W / 2, 150, 40, DIM, bold=False, align="center")
    top, gap = 330, 12
    rh = (H - top - 160) / len(rows) - gap
    for i, r in enumerate(rows):
        y = top + i * (rh + gap)
        c = sc.layer(W, rh + 4, 0, y, 0.25 + i * 0.12)
        card(c, 50, 0, W - 100, rh, 0.55, 28)
        icon(c, r["sky"], 140, rh / 2 + 4, 52)
        draw_text(c, r["name"], 225, rh / 2 - 6, 52, INK, max_w=470)
        sub = r["fc"] if layout != 1 else r["county"].replace(" (DE)", ", DE") + " County"
        draw_text(c, sub, 225, rh / 2 + 44, 32, DIM, bold=False, max_w=470, shadow=False)
        hi = f"{r['hi']}°" if r["hi"] is not None else "--"
        lo = f"{r['lo']}°" if r["lo"] is not None else "--"
        if layout == 2:      # big high, low underneath
            draw_text(c, hi, W - 90, rh / 2 + 18, 84, temp_color(r["hi"]), align="right")
            draw_text(c, "low " + lo, W - 90, rh / 2 + 62, 32, DIM, bold=False, align="right", shadow=False)
        else:
            draw_text(c, hi, W - 250, rh / 2 + 22, 70, temp_color(r["hi"]), align="right")
            draw_text(c, lo, W - 90, rh / 2 + 22, 56, DIM, bold=False, align="right")
        if r["pop"] >= 20:
            draw_text(c, f"{r['pop']}% rain", W - 250, rh / 2 + 66, 30, (0.45, 0.78, 1.0),
                      bold=False, align="right", shadow=False)
    return sc


def daylight(lat, lon, day):
    """Sunrise and sunset (local time) by the NOAA formula."""
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = 0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g) \
        - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g)
    la = math.radians(lat)
    ha = math.degrees(math.acos(math.cos(math.radians(90.833)) / (math.cos(la) * math.cos(decl)) - math.tan(la) * math.tan(decl)))
    noon_utc = 720 - 4 * lon - eqt
    base = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
    rise = (base + dt.timedelta(minutes=noon_utc - 4 * ha)).astimezone(TZ)
    sset = (base + dt.timedelta(minutes=noon_utc + 4 * ha)).astimezone(TZ)
    return rise, sset


def hm(t):
    return t.strftime("%-I:%M %p").replace("AM", "a.m.").replace("PM", "p.m.")


def scene_extra(st, accent, kind):
    sc = Scene(4.6)
    rows, now = st["rows"], st["now"]
    ref = next(r for r in rows if r["name"] == "Salisbury")
    head = {"weekend": "WEEKEND OUTLOOK", "week": "THE WEEK AHEAD", "wind": "WIND TODAY", "tonight": "TONIGHT",
            "daylight": "SUN & DAYLIGHT", "change": "SINCE YESTERDAY", "calls": "ON THE MAP: LAST 24 HOURS",
            "rain_timing": "RAIN CHANCES"}[kind]
    c = sc.layer(W, 160, 0, 200, 0)
    draw_text(c, head, W / 2, 100, 70, accent, align="center", max_w=W - 100)

    if kind in ("weekend", "week"):
        per = [p for p in ref["periods"] if p["isDaytime"]]
        if kind == "weekend":
            per = [p for p in per if p["name"] in ("Saturday", "Sunday")][:2] or per[1:3]
        else:
            per = per[:5]
        nights = {p["startTime"][:10]: p for p in ref["periods"] if not p["isDaytime"]}
        c = sc.layer(W, 120, 0, 340, 0.2)
        draw_text(c, "Salisbury & the Lower Shore", W / 2, 60, 40, DIM, bold=False, align="center")
        n = len(per)
        ch = min(300, (H - 640) / max(n, 1) - 22)
        for i, p in enumerate(per):
            y = 480 + i * (ch + 22)
            c = sc.layer(W, ch + 4, 0, y, 0.35 + i * 0.15)
            card(c, 60, 0, W - 120, ch, 0.55)
            icon(c, sky(p["shortForecast"]), 170, ch / 2, min(70, ch * 0.3))
            draw_text(c, p["name"], 290, ch / 2 - 4, 56, INK)
            draw_text(c, nice(p["shortForecast"]), 290, ch / 2 + 46, 34, DIM, bold=False, max_w=480, shadow=False)
            draw_text(c, f"{p['temperature']}°", W - 100, ch / 2 + 26, 84, temp_color(p["temperature"]), align="right")
            ni = nights.get(p["startTime"][:10])
            if ni:
                draw_text(c, f"low {ni['temperature']}°", W - 100, ch / 2 + 72, 30, DIM, bold=False, align="right", shadow=False)
    elif kind == "wind":
        top = sorted(rows, key=lambda r: -r["wind"])[:6]
        for i, r in enumerate(top):
            y = 440 + i * 210
            c = sc.layer(W, 200, 0, y, 0.25 + i * 0.12)
            card(c, 60, 0, W - 120, 180, 0.55)
            draw_text(c, r["name"], 110, 110, 56, INK)
            draw_text(c, f"{r['wdir']} {r['wind']} mph", W - 110, 112, 64, accent, align="right")
    elif kind == "tonight":
        lows = sorted([r for r in rows if r["lo"] is not None], key=lambda r: r["lo"])
        c = sc.layer(W, 360, 0, 400, 0.2)
        card(c, 60, 0, W - 120, 340, 0.55)
        cn = lows[0]
        icon(c, sky(cn["fc_night"], True), 200, 170, 90)
        draw_text(c, f"{cn['lo']}°", W - 110, 190, 150, temp_color(cn["lo"]), align="right")
        draw_text(c, f"Coldest: {cn['name']}", 330, 290, 44, DIM, bold=False)
        for i, r in enumerate(lows[1:6]):
            c = sc.layer(W, 150, 0, 820 + i * 160, 0.45 + i * 0.1)
            card(c, 60, 0, W - 120, 140, 0.5)
            draw_text(c, r["name"], 110, 90, 50, INK, max_w=560)
            draw_text(c, f"{r['lo']}°", W - 110, 94, 62, temp_color(r["lo"]), align="right")
        if cn["lo"] <= 32:
            c = sc.layer(W, 100, 0, H - 170, 1.1)
            draw_text(c, "Below freezing: protect pipes, pets and plants", W / 2, 60, 38, accent, bold=False,
                      align="center", max_w=W - 100)
    elif kind == "daylight":
        rise, sset = daylight(38.774, -76.076, now.date())
        r0, s0 = daylight(38.774, -76.076, now.date() - dt.timedelta(days=1))
        length = (sset - rise).total_seconds()
        delta = length - (s0 - r0).total_seconds() - 86400 * 0     # change since yesterday, seconds
        c = sc.layer(W, 900, 0, 430, 0.2)
        card(c, 60, 0, W - 120, 860, 0.55)
        icon(c, "sun", W / 2, 180, 110)
        draw_text(c, "Sunrise " + hm(rise), W / 2, 420, 70, INK, align="center")
        draw_text(c, "Sunset " + hm(sset), W / 2, 530, 70, INK, align="center")
        hrs, mins = int(length // 3600), int(length % 3600 // 60)
        draw_text(c, f"{hrs} hours {mins} minutes of daylight", W / 2, 650, 46, DIM, bold=False, align="center")
        m, s = divmod(int(abs(delta)), 60)
        word = "more" if delta > 0 else "less"
        msg = (f"{m} min {s} sec {word} than yesterday" if m else f"{s} seconds {word} than yesterday") if abs(delta) >= 1 else "About the same as yesterday"
        draw_text(c, msg, W / 2, 750, 44, accent, bold=False, align="center")
        c = sc.layer(W, 90, 0, 1330, 0.6)
        draw_text(c, "Easton, Md.", W / 2, 50, 36, DIM, bold=False, align="center")
    elif kind == "change":
        d = st["avg_delta"]
        c = sc.layer(W, 500, 0, 520, 0.2)
        card(c, 60, 0, W - 120, 460, 0.55)
        word = "warmer" if d > 0 else "colder" if d < 0 else "about the same"
        draw_text(c, (f"{'+' if d > 0 else ''}{d}°" if d else "±0°"), W / 2, 250, 190,
                  HOT if d > 0 else (0.45, 0.75, 1.0) if d < 0 else INK, align="center")
        draw_text(c, f"Highs {word} than yesterday" if d else "Highs about the same as yesterday", W / 2, 380, 50, INK,
                  bold=False, align="center", max_w=W - 180)
        c = sc.layer(W, 300, 0, 1080, 0.5)
        if st["warm"] and st["coolest"]:
            draw_text(c, f"Range today: {st['coolest']['hi']}° to {st['warm']['hi']}°", W / 2, 80, 46, DIM, bold=False, align="center")
    elif kind == "calls":
        n = yesterday_calls(now) or {}
        labels = [("crash", "Crashes", HOT), ("fire", "Fires & alarms", (1.0, 0.55, 0.2)),
                  ("medical", "Medical calls", (0.45, 0.78, 1.0)), ("other", "Other incidents", (0.75, 0.82, 0.9))]
        c = sc.layer(W, 200, 0, 340, 0.15)
        draw_text(c, f"{sum(n.values())} calls tracked", W / 2, 90, 78, INK, align="center")
        for i, (k, lab, col) in enumerate(labels):
            c = sc.layer(W, 190, 0, 600 + i * 210, 0.3 + i * 0.12)
            card(c, 60, 0, W - 120, 180, 0.55)
            draw_text(c, lab, 110, 112, 54, INK)
            draw_text(c, str(n.get(k, 0)), W - 110, 116, 80, col, align="right")
        c = sc.layer(W, 100, 0, H - 200, 1.0)
        draw_text(c, "Live 24/7 on Delmarva Incidents Now", W / 2, 60, 40, DIM, bold=False, align="center")
    elif kind == "rain_timing":
        wet = sorted(rows, key=lambda r: -r["pop"])[:6]
        for i, r in enumerate(wet):
            y = 430 + i * 210
            c = sc.layer(W, 200, 0, y, 0.25 + i * 0.12)
            card(c, 60, 0, W - 120, 180, 0.55)
            draw_text(c, r["name"], 110, 82, 50, INK, max_w=500)
            when = "today" if r["pop_day"] >= r["pop_night"] else "tonight"
            draw_text(c, f"Highest {when}", 110, 135, 32, DIM, bold=False, shadow=False)
            bar = (W - 760) * r["pop"] / 100
            rrect(c, 640, 70, W - 760, 44, 22)
            c.set_source_rgba(1, 1, 1, 0.15)
            c.fill()
            if bar > 10:
                rrect(c, 640, 70, bar, 44, 22)
                c.set_source_rgb(0.40, 0.75, 1.0)
                c.fill()
            draw_text(c, f"{r['pop']}%", W - 110, 165, 34, INK, bold=False, align="right", shadow=False)
    return sc


def scene_outro(st, accent):
    sc = Scene(3.0)
    c = sc.layer(W, 700, 0, 520, 0)
    card(c, 70, 0, W - 140, 640, 0.6)
    # the peninsula mark from the channel logo
    pts = [(40, 6), (56, 6), (58, 16), (64, 26), (74, 37), (80, 45), (79, 58), (76, 70), (70, 82), (62, 92), (56, 97),
           (53, 91), (47, 81), (39, 75), (28, 71), (34, 65), (22, 60), (30, 54), (20, 48), (32, 42), (26, 34), (36, 28),
           (33, 18), (38, 12)]
    k, ox, oy = 2.6, W / 2 - 52 * 2.6, 40
    for i, (x, y) in enumerate(pts):
        (c.move_to if i == 0 else c.line_to)(ox + x * k, oy + y * k)
    c.close_path()
    c.set_source_rgb(0.086, 0.192, 0.31)
    c.fill_preserve()
    c.set_source_rgb(0.31, 0.70, 0.91)
    c.set_line_width(5)
    c.stroke()
    c.set_source_rgb(*HOT)
    c.arc(ox + 54 * k, oy + 50 * k, 12, 0, 2 * math.pi)
    c.fill()
    draw_text(c, "Delmarva Incidents NOW", W / 2, 400, 66, INK, align="center", max_w=W - 200)
    draw_text(c, "Live map · 24/7 on YouTube", W / 2, 480, 46, accent, bold=False, align="center")
    draw_text(c, "Subscribe for tomorrow's forecast", W / 2, 570, 40, DIM, bold=False, align="center")
    c = sc.layer(W, 100, 0, H - 220, 0.5)
    draw_text(c, "Forecast: National Weather Service", W / 2, 60, 34, DIM, bold=False, align="center")
    return sc


def build_scenes(st):
    accent = THEMES[st["theme"]][2]
    now = st["now"]
    layout = now.timetuple().tm_yday % 3
    scenes = [scene_title(st, accent)]
    if st["alerts"]:
        scenes.append(scene_alerts(st, accent))
    lead_rain = "rain_timing" in st["extras"] and not st["alerts"] and st["theme"] in ("rain", "storm", "snow")
    if lead_rain:                              # rainy days lead with when and where
        scenes.append(scene_extra(st, accent, "rain_timing"))
    scenes.append(scene_map(st, accent, "hi" if st["rows"][0]["hi"] is not None else "lo"))
    rows = st["rows"]
    half = (len(rows) + 1) // 2
    if layout == 1:
        rows = sorted(rows, key=lambda r: -(r["hi"] if r["hi"] is not None else r["lo"] or 0))   # warmest first
    scenes.append(scene_list(st, accent, rows[:half], 1, 2, layout))
    scenes.append(scene_list(st, accent, rows[half:], 2, 2, layout))
    for x in st["extras"]:
        if x == "rain_timing" and lead_rain:
            continue
        scenes.append(scene_extra(st, accent, x))
    scenes.append(scene_outro(st, accent))
    return scenes


# ------------------------------------------------------------------ render

def render(st, out_mp4):
    bg = background(st["theme"])
    motion = Motion(THEMES[st["theme"]][3], st["now"].toordinal())
    scenes = build_scenes(st)
    total = sum(s.dur for s in scenes)
    frame = surf(W, H)
    ctx = cairo.Context(frame)
    tmp = out_mp4.with_suffix(".part.mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-shortest",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-threads", "1",
           "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(tmp)]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    t0, fi = 0.0, 0
    fade = 0.35
    for si, sc in enumerate(scenes):
        nf = int(round(sc.dur * FPS))
        for k in range(nf):
            t = k / FPS
            g = fi / FPS
            ctx.set_source_surface(bg, 0, 0)
            ctx.paint()
            motion.draw(ctx, g)
            out = max(0.0, (t - (sc.dur - fade)) / fade) if si < len(scenes) - 1 else 0.0
            for s, x, y, at in sc.layers:
                f = ease((t - at) / 0.45)
                if f <= 0:
                    continue
                a = f * (1 - out)
                if a <= 0.001:
                    continue
                ctx.set_source_surface(s, x, y + (1 - f) * 60 - out * 40)
                ctx.paint_with_alpha(a)
            frame.flush()
            ff.stdin.write(bytes(frame.get_data()))
            fi += 1
        t0 += sc.dur
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    tmp.replace(out_mp4)
    return total


def post_text(st):
    now = st["now"]
    title = f"Delmarva Weather {now.strftime('%a %b')} {now.day}: {st['headline']}"
    if len(title) > 95:
        title = f"Delmarva Weather {now.strftime('%b')} {now.day}: {st['headline']}"[:100]
    seats = ", ".join(f"{r['name']} {r['hi'] if r['hi'] is not None else r['lo']}°" for r in st["rows"])
    alerts = "".join(f"\nALERT: {a['event']}: {plural_list(a['counties'])}" for a in st["alerts"])
    desc = (f"{st['headline']}. {st['sub'] or ''}\n\nToday's forecast for every county seat on the Delmarva Peninsula "
            f"(Maryland's Eastern Shore, Delaware and Virginia's Eastern Shore).{alerts}\n\n{seats}\n\n"
            "Forecast data: National Weather Service. Watch the live Delmarva incident map 24/7 on our channel.\n\n"
            "#Delmarva #EasternShore #weather #forecast #Maryland #Delaware #Salisbury #Easton #Dover #Shorts")
    return title, desc


def main():
    now = dt.datetime.now(TZ)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    state = load_state()
    if "--sample" in sys.argv:
        seats, alerts = sample()
        if "--date" in sys.argv:
            now = dt.datetime.fromisoformat(sys.argv[sys.argv.index("--date") + 1]).replace(hour=6, tzinfo=TZ)
    else:
        seats, alerts = fetch(state)
    st = build_story(seats, alerts, state, now)
    name = now.strftime("%Y-%m-%d")
    out = OUT_DIR / f"{name}.mp4"
    t = time.time()
    secs = render(st, out)
    title, desc = post_text(st)
    (OUT_DIR / f"{name}.txt").write_text(f"{title}\n\n{desc}\n")
    if "--sample" not in sys.argv:
        state["last_highs"] = {r["name"]: r["hi"] for r in st["rows"] if r["hi"] is not None}
        (OUT_DIR / "state.json").write_text(json.dumps(state))
        for old in sorted(OUT_DIR.glob("20*.mp4"))[:-14]:        # keep two weeks
            old.unlink(missing_ok=True)
            old.with_suffix(".txt").unlink(missing_ok=True)
            old.with_suffix(".posted").unlink(missing_ok=True)
    print(f"{out}  {secs:.1f}s video, made in {time.time() - t:.0f}s  theme={st['theme']} extras={st['extras']}")
    print(title)
    # post it to YouTube, scheduled for SHORT_PUBLISH_AT, once the channel's sign-in is set up
    token = Path(os.environ.get("YT_TOKEN_FILE") or Path.home() / "youtube_token.json")
    if "--sample" not in sys.argv and "--no-upload" not in sys.argv and token.exists() and os.environ.get("YT_CLIENT_ID"):
        sys.path.insert(0, str(ROOT / "tools"))
        import youtube_upload
        posted = OUT_DIR / f"{name}.posted"
        if posted.exists():
            print("Already posted today:", posted.read_text().strip())
            return
        vid, local, status = youtube_upload.upload(out, OUT_DIR / f"{name}.txt")
        posted.write_text(f"https://youtube.com/shorts/{vid}  public at {local:%-I:%M %p} {local:%a %b %d}\n")
        print("Posted:", posted.read_text().strip(), status)


if __name__ == "__main__":
    main()
