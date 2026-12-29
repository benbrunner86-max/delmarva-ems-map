"""Road and weather conditions for the map.

- Traffic speeds: Maryland CHART speed sensors. Colors follow CHART's own legend:
  red 0–29 mph, yellow 30–49 mph, green 50+ mph.
- Temperatures: current temperature for towns in each county (Open-Meteo, free, no key).
- Public safety alerts (AMBER, Silver, Blue, Purple...): AMBER and Blue Alerts come through the
  NWS alert system as "Child Abduction Emergency" / "Blue Alert". Maryland posts Silver and the
  other alerts on CHART's highway message signs, so the sign feed is checked for them too.
- Severe weather: active National Weather Service watches and warnings for the covered
  counties (api.weather.gov). Warnings come with storm polygons. Watches cover whole
  counties, so their county outlines are fetched from NWS.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

import httpx

from .places import TOWNS, in_area

log = logging.getLogger(__name__)
NWS_HEADERS = {"User-Agent": "DelmarvaEMSMap/1.0 (private incident dashboard)",
               "Accept": "application/geo+json"}

# NWS county codes (SAME/FIPS) for the covered counties
COUNTY_FIPS = {"024011": "Caroline", "024019": "Dorchester", "024029": "Kent", "024035": "Queen Anne's",
               "024039": "Somerset", "024041": "Talbot", "024045": "Wicomico", "024015": "Cecil",
               "024047": "Worcester", "010001": "Kent (DE)", "010003": "New Castle", "010005": "Sussex",
               "051001": "Accomack", "051131": "Northampton"}
NWS_AREAS = ("MD", "DE", "VA")
# NWS airport weather stations for the crawl's temperatures, north to south: (town, county, station)
CRAWL_STATIONS = [("Dover", "Kent (DE)", "KDOV"),
                  ("Stevensville", "Queen Anne's", "KW29"), ("Easton", "Talbot", "KESN"),
                  ("Cambridge", "Dorchester", "KCGE"), ("Georgetown", "Sussex", "KGED"),
                  ("Salisbury", "Wicomico", "KSBY"), ("Ocean City", "Worcester", "KOXB"),
                  ("Wallops Island", "Accomack", "KWAL"), ("Melfa", "Accomack", "KMFV")]

# where those stations are, for the wind map
STATION_LL = {"KDOV": (39.130, -75.466), "KW29": (38.977, -76.330), "KESN": (38.804, -76.069),
              "KCGE": (38.539, -76.030), "KGED": (38.689, -75.359), "KSBY": (38.340, -75.510),
              "KOXB": (38.310, -75.124), "KWAL": (37.940, -75.466), "KMFV": (37.647, -75.761)}

CRAWL_TOWNS = {
    "Talbot": ["Easton", "St. Michaels"], "Queen Anne's": ["Centreville", "Stevensville"],
    "Caroline": ["Denton", "Federalsburg"], "Kent": ["Chestertown", "Rock Hall"],
    "Dorchester": ["Cambridge", "Hurlock"], "Wicomico": ["Salisbury", "Delmar"],
    "Somerset": ["Princess Anne", "Crisfield"], "Cecil": ["Elkton", "North East"],
    "Worcester": ["Ocean City", "Snow Hill", "Pocomoke City"], "New Castle": ["Newark"],
    "Kent (DE)": ["Dover", "Milford", "Smyrna"], "Sussex": ["Georgetown", "Rehoboth Beach", "Seaford"],
    "Accomack": ["Accomac", "Chincoteague"], "Northampton": ["Eastville", "Cape Charles"],
}


_MILES = {"1/16": "1/16", "one sixteenth": "1/16", "one eighth": "1/8", "1/8": "1/8", "one quarter": "1/4", "a quarter": "1/4", "quarter": "1/4",
          "1/4": "1/4", "one half": "1/2", "a half": "1/2", "half": "1/2", "1/2": "1/2", "three quarters": "3/4", "3/4": "3/4",
          "one": "1", "two": "2", "three": "3"}


def fog_note(text: str) -> str:
    """'Visibility one-quarter mile or less in dense fog' -> 'visibility 1/4 mile or less' (from the alert's own words)."""
    import re
    t = re.sub(r"[\s-]+", " ", (text or "").lower())
    m = re.search(r"visibilit(?:y|ies)\b[^.]{0,60}?\b(less than |below |under |near |as low as |at or below )?(?:to )?"
                  r"(" + "|".join(sorted(map(re.escape, _MILES), key=len, reverse=True)) + r"|\d+(?:\.\d+)?)(?: of a)? "
                  r"(nm|nautical miles?|statute miles?|miles?)\b( or less)?", t)
    if not m:
        return ""
    n = _MILES.get(m.group(2), m.group(2))
    unit = ("nautical mile" if m.group(3).startswith("n") else "mile") + ("" if "/" in n or n == "1" else "s")
    before = (m.group(1) or "").strip()
    return f"visibility {before + ' ' if before else ''}{n} {unit}{' or less' if m.group(4) else ''}"


def surge_note(text: str) -> str:
    """'...one to two feet of inundation above ground level' -> '1 to 2 feet of water above ground' (surge, coastal floods)."""
    import re
    n = {"one half": "1/2", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}
    num = r"(\d+(?:\.\d+)?|" + "|".join(n) + r")"
    t = re.sub(r"[\s-]+", " ", (text or "").lower())
    m = re.search(num + r"(?: to " + num + r")? (foot|feet|ft)\b(?: of)?(?: \w+){0,2}? above ground", t)
    if not m:
        return ""
    a, b = n.get(m.group(1), m.group(1)), n.get(m.group(2), m.group(2))
    return f"{a + ' to ' + b if b else a} {'foot' if not b and a in ('1', '1/2') else 'feet'} of water above ground"


_SMALL = {"a", "an", "and", "at", "between", "by", "due", "for", "from", "in", "is", "near", "of", "on", "or", "the", "to", "until", "with"}
_DATES = {d.lower(): d for d in ("Mon Tue Wed Thu Fri Sat Sun Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec Monday Tuesday Wednesday "
                                 "Thursday Friday Saturday Sunday January February April June July August September October November December").split()}


def no_house_number(text: str) -> str:
    """Road advisories sometimes place things by a house number, which the map never shows:
    'FLOODING ON CHESTNUT ST NEAR 36 CHESTNUT ST' -> 'FLOODING ON CHESTNUT ST', 'TREE AT 681 DELANEY RD' -> 'TREE ON DELANEY RD'."""
    def fix(m):
        street = " ".join(m.group(2).split())
        return "" if street.lower() in text[:m.start()].lower() else f" on {street}" if text != text.upper() else f" ON {street}"
    return re.sub(r"\s+(?:near|at|in front of)\s+(\d{1,5})\s+((?:[A-Za-z][\w.'-]*\s+){1,4}?(?:st|street|rd|road|ave|avenue|dr|drive|ln|lane|ct|court|blvd|hwy|highway|pike|way|cir|circle|pl|place|ter|trl|trail)\b\.?)",
                  fix, text, flags=re.I)


def weather_road(code: str, text: str, impact: str) -> tuple[str, str, str] | None:
    """(kind, where, detail) for a DelDOT weather advisory that closes or floods a road; None for the rest (lower speed limits)."""
    if code != "W":
        return None
    text = no_house_number(" ".join(str(text or "").split()))
    up = text.upper()
    flood = bool(re.search(r"\bFLOOD|HIGH WATER|WATER (ON|OVER) (THE )?ROAD", up))
    closed = bool(re.search(r"\bCLOSED\b", up)) and not re.search(r"\bLANES?\b[^:]*\bCLOSED", up)
    if not (flood or closed):
        return None
    where, _, rest = text.partition(":")
    where = re.sub(r"^\s*(ROADWAY )?FLOODING (ON|AT|ALONG|NEAR)\s+", "", where, flags=re.I).strip()
    note = "" if re.search(r"FLOOD", where, re.I) or not flood else "FLOODING ON THE ROAD. "
    if rest.strip() and not re.fullmatch(r"\s*(ROADWAY )?FLOODING( ON (THE )?ROAD(WAY)?)?\.?\s*", rest, re.I):
        note = rest.strip().rstrip(".") + ". "
    return ("closure" if closed else "flood", road_words(where), road_words(note + str(impact or ""), sentence=True))


def snow_emergency(rows: list, names: dict) -> dict | None:
    """Maryland's snow emergency plans (declared by the State Police, listed by MDOT SHA) as one alert for all the covered
    counties that have one. Adding or lifting a county makes it a new alert, so it comes up on screen again."""
    on = sorted({names[n] for r in rows or [] if (r.get("timeLifted") or -1) <= 0
                 for n in [re.sub(r"\s+county$", "", str(r.get("name") or "").strip().lower())] if n in names})
    return on and {"id": "snow-emergency:" + ",".join(on), "event": "Snow Emergency", "kind": "warning", "counties": on,
                   "marine": False, "where": "", "zones": True, "note": "", "ends": None, "shapes": [],
                   "headline": "No parking on snow emergency routes. Snow tires, all-weather tires or chains required."} or None


def md_weather_road(x: dict) -> dict:
    """A Maryland 'Weather Service Event' as a road condition."""
    where = re.sub(r"^\s*Weather Service Event\s*@\s*", "", x["text"])
    where = no_house_number(" ".join(re.sub(r"\s*\((MM [^)]*|[NSEW]B)\)", "", where).split()))
    flood = re.search(r"FLOOD|HIGH WATER|WATER (ON|OVER)", where, re.I)
    return {"id": f"mdwx:{x['id']}", "kind": "flood" if flood else "weather", "where": road_words(where),
            "detail": "Weather is affecting this road. Use caution.", "county": x["county"], "lat": x["lat"], "lon": x["lon"]}


def road_words(text: str, sentence: bool = False) -> str:
    """'DE-9 (TAYLORS BRIDGE RD) IS CLOSED FOR ROAD WORK' -> 'DE-9 (Taylors Bridge Rd) is closed for road work'
    for a place line; sentence=True leaves only the first word, route names, days and months with a capital."""
    plain = {"closed", "flooding", "flooded", "road work", "roadwork", "lane", "lanes", "construction"}
    out, start = [], True
    words = re.split(r"(\s+)", str(text or "").strip())
    for k, w in enumerate(words):
        if not w or w.isspace():
            out.append(w); continue
        core = re.sub(r"^\W+|\W+$", "", w); low = core.lower()
        nxt = next((x for x in words[k + 1:] if x.strip()), "").strip(".,;:()").lower()
        prev = next((x for x in reversed(words[:k]) if x.strip()), "").strip(".,;:()").lower()
        if re.fullmatch(r"(us|md|de|va|sr|i)(-\d+\w*)?(/((us|md|de|va|sr|i)-?)?\d+)*", low) and (("-" in low) or nxt[:1].isdigit()):
            new = core.upper()
        elif re.fullmatch(r"(us|md|de|va|sr)\d+", low):                 # "MD290"
            new = low[:2].upper() + " " + low[2:]
        elif low in ("nb", "sb", "eb", "wb") or (len(low) == 1 and low.isalpha() and low != "a"):
            new = core.upper()
        elif low in _DATES or (low == "may" and re.match(r"\d", nxt)):
            new = _DATES.get(low, "May")
        elif low in _SMALL and not start:
            new = low
        elif not start and (sentence or low in plain or (low == "work" and prev == "road") or (low == "road" and nxt == "work")):
            new = low
        else:
            new = re.sub(r"(^|[/-])([a-z])", lambda m: m.group(1) + m.group(2).upper(), low)
        out.append(w.replace(core, new, 1) if core else w)
        start = bool(re.search(r"[.!?]$", w)) and len(core) > 3
    return "".join(out)


def storm_track(params: dict) -> dict | None:
    """Where the storm was, which way it's heading and how fast, from the warning itself:
    '2026-12-27T05:15:00-00:00...storm...264DEG...30KT...38.33,-75.62' (264 is where it comes FROM)."""
    for v in params.get("eventMotionDescription") or []:
        m = re.match(r"\s*(\S+?)\.\.\.\w+\.\.\.(\d+)DEG\.\.\.(\d+)KT\.\.\.(.+)", str(v))
        pts = [(float(a), float(b)) for a, b in re.findall(r"(-?\d+\.\d+),\s*(-?\d+\.\d+)", m.group(4))] if m else []
        if not pts:
            continue
        try:
            at = datetime.fromisoformat(m.group(1).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        return {"at": at, "toward": (int(m.group(2)) + 180) % 360, "mph": round(int(m.group(3)) * 1.15078),
                "lat": round(sum(p[0] for p in pts) / len(pts), 4), "lon": round(sum(p[1] for p in pts) / len(pts), 4)}
    return None


def air_note(text: str) -> str:
    """'CODE ORANGE AIR QUALITY ALERT ...' -> 'Code Orange: unhealthy for sensitive groups'."""
    import re
    m = re.search(r"\bcode (orange|red|purple|maroon)\b", text or "", re.I)
    level = {"orange": "unhealthy for sensitive groups", "red": "unhealthy for everyone", "purple": "very unhealthy",
             "maroon": "hazardous"}
    return f"Code {m.group(1).title()}: {level[m.group(1).lower()]}" if m else ""


def fog_miles(p: dict):
    """Measured visibility in miles at a weather station, when it's a mile or less because of fog; else None."""
    v = (p.get("visibility") or {}).get("value")
    if v is None:
        return None
    seen = " ".join([str(p.get("textDescription") or "")] +
                    [f"{w.get('weather')} {w.get('rawString')}" for w in p.get("presentWeather") or [] if isinstance(w, dict)])
    mi = float(v) / 1609.344
    return round(mi, 2) if mi <= 1.01 and ("fog" in seen.lower() or " FG" in seen or " BR" in seen) else None


# NOAA tide-prediction stations on Delmarva's rivers: station, river, place (top of the page, in rotation)
TIDE_STATIONS = [
    ("8571892", "Choptank River", "Cambridge"), ("8571773", "Nanticoke River", "Vienna"),
    ("8571616", "Wicomico River", "Salisbury"), ("8573343", "Chester River", "Chestertown"),
    ("8571359", "Pocomoke River", "Snow Hill"), ("8572342", "Miles River", "St. Michaels"),
    ("8572296", "Tred Avon River", "Easton Point"), ("8558814", "Indian River", "Rosedale Beach"),
    ("8573006", "Corsica River", "Centreville"), ("8573704", "Sassafras River", "Betterton"),
    ("8571858", "Nanticoke River", "Sharptown"), ("8572669", "Tuckahoe Creek", "Hillsboro"),
    ("8571091", "Little Annemessex River", "Crisfield"), ("8571269", "Manokin River", "Teague Creek"),
    ("8556198", "Mispillion River", "its mouth"), ("8555388", "Murderkill River", "its mouth"),
    ("8554038", "Leipsic River", "Leipsic"), ("8573968", "North East River", "Charlestown"),
]


def crawl_points() -> list[tuple]:
    """(county, town, lat, lon) of each crawl town. A town missing from its county's list is skipped with a
    warning: one wrong entry must not stop the ice check or the temperatures."""
    out = []
    for cty, ts in CRAWL_TOWNS.items():
        for t in ts:
            if t in TOWNS.get(cty, {}):
                out.append((cty, t, *TOWNS[cty][t]))
            else:
                log.warning("%s isn't listed as a town in %s: left out of the weather checks", t, cty)
    return out


PUBLIC_EVENTS = {"Child Abduction Emergency": "amber", "Blue Alert": "blue"}
# Other civil emergency messages sent over the Emergency Alert System; shown when they cover our counties
CIVIL_EVENTS = {"Law Enforcement Warning": "police", "Civil Danger Warning": "civil",
                "Civil Emergency Message": "civil", "Shelter In Place Warning": "civil",
                "Evacuation Immediate": "civil", "Local Area Emergency": "civil",
                "911 Telephone Outage Emergency": "civil", "Hazardous Materials Warning": "civil",
                "Radiological Hazard Warning": "civil", "Nuclear Power Plant Warning": "civil"}


def _clean(t: str, limit: int = 600) -> str:
    return " ".join((t or "").split())[:limit]


# Rough box around the 14 Delmarva counties and the waters beside them
NEAR_BOX = (37.00, 39.85, -76.45, -74.70)   # south, north, west, east (the peninsula and its waters)


_SHORE_GRID: dict | None = None


def _shore_grid() -> dict:
    """County outline points of the 14 Delmarva counties, bucketed in 0.05-degree cells."""
    global _SHORE_GRID
    if _SHORE_GRID is None:
        import json
        from pathlib import Path
        grid: dict = {}
        try:
            txt = (Path(__file__).resolve().parent.parent / "web" / "counties.js").read_text()
            for c in json.loads(txt[txt.index("["): txt.rindex("]") + 1]):
                for ring in c["r"]:
                    for la, lo in ring:
                        grid.setdefault((int(la / .05), int(lo / .05)), []).append((la, lo))
        except Exception as e:
            log.warning("county outlines not loaded: %s", e)
        _SHORE_GRID = grid
    return _SHORE_GRID


# Bay Bridge conditions read from MDTA/CHART highway message signs near the bridge
_BB_KINDS = [("closure", r"BRIDGE CLOSED|ALL LANES CLOSED|TRAFFIC HOLD|TRAFFIC (IS )?(BEING )?HELD|BRIDGE IS CLOSED"),
             ("wind", r"WIND (WARNING|RESTRICTION)|HIGH WIND|NO HOUSE TRAILERS|NO EMPTY"),
             ("twoway", r"2[- ]?WAY|TWO[- ]WAY|CONTRAFLOW"),
             ("crash", r"CRASH|ACCIDENT|INCIDENT|DISABLED|COLLISION"),
             ("lanes", r"LANE(S)? CLOSED|RIGHT LANE|LEFT LANE|ONE LANE|SINGLE LANE"),
             ("delay", r"DELAY|CONGESTION|BACKUP|STOP AND GO|SLOW TRAFFIC")]


def _bay_bridge_signs(rows) -> list[dict]:
    import re
    out, seen = [], set()
    for row in rows or []:
        a = row.get("attributes", row) if isinstance(row, dict) else {}
        low = {str(k).lower(): v for k, v in a.items()}
        text = low.get("msgplain") or " ".join(str(v) for k, v in low.items()
                                               if isinstance(v, str) and ("message" in k or "text" in k))
        text = _clean(str(text).replace("[nl]", " ").replace("[np]", " "))
        up = text.upper()
        try:
            la, lo = float(low.get("lat") or low.get("latitude")), float(low.get("lon") or low.get("longitude"))
            near = 38.80 <= la <= 39.20 and -76.70 <= lo <= -76.00
        except (TypeError, ValueError):
            near = False
        names_bridge = re.search(r"BAY\s*BR(IDGE|DG|\.)?\b|\bBB\b|CHES(APEAKE)?\s*BAY\s*BR", up)
        if not (names_bridge or (near and re.search(r"WIND (WARNING|RESTRICTION)|2[- ]?WAY|TWO[- ]WAY", up))):
            continue
        kind = next((k for k, pat in _BB_KINDS if re.search(pat, up)), None)
        if not kind or up in seen:
            continue                                     # travel times and routine signs are left out
        seen.add(up)
        out.append({"kind": kind, "text": text.title() if text.isupper() else text})
    order = [k for k, _ in _BB_KINDS]
    return sorted(out, key=lambda x: order.index(x["kind"]))


def _center_on_delmarva(geom) -> bool:
    """True when the middle of a land zone's outline lies in one of the covered counties."""
    from .winds import on_delmarva
    pts, stack = [], [(geom or {}).get("coordinates")]
    while stack:
        x = stack.pop()
        if isinstance(x, list) and len(x) >= 2 and all(isinstance(v, (int, float)) for v in x[:2]):
            pts.append(x)
        elif isinstance(x, list):
            stack.extend(x)
    if not pts:
        return False
    lo = sum(p[0] for p in pts) / len(pts)
    la = sum(p[1] for p in pts) / len(pts)
    return on_delmarva(la, lo)


def _touches_delmarva(geom, km: float = 4.0) -> bool:
    """True when a marine zone reaches within about 4 km of the peninsula's shore (so the
    Chesapeake, Choptank, Tangier Sound, Delaware Bay and ocean zones count, but not Baltimore
    Harbor, the Potomac or the Rappahannock on the far side of the Bay)."""
    grid = _shore_grid()
    if not grid:
        return _near_us(geom)
    d = km / 111.0
    stack = [(geom or {}).get("coordinates")]
    while stack:
        x = stack.pop()
        if isinstance(x, list) and len(x) >= 2 and all(isinstance(v, (int, float)) for v in x[:2]):
            lo, la = x[0], x[1]
            ci, cj = int(la / .05), int(lo / .05)
            for i in (ci - 1, ci, ci + 1):
                for j in (cj - 1, cj, cj + 1):
                    for pla, plo in grid.get((i, j), ()):
                        if abs(pla - la) < d and abs(plo - lo) * 0.78 < d:
                            return True
        elif isinstance(x, list):
            stack.extend(x)
    return False


def _near_us(geom) -> bool:
    """True when any point of a GeoJSON shape falls inside NEAR_BOX."""
    s, n, w, e = NEAR_BOX
    stack = [(geom or {}).get("coordinates")]
    while stack:
        x = stack.pop()
        if isinstance(x, list) and len(x) >= 2 and all(isinstance(v, (int, float)) for v in x[:2]):
            if s <= x[1] <= n and w <= x[0] <= e:
                return True
        elif isinstance(x, list):
            stack.extend(x)
    return False


def speed_level(mph) -> str:
    if mph is None:
        return "unknown"
    return "red" if mph < 30 else "yellow" if mph < 50 else "green"


# What's normal at a Maryland speed sensor is learned from its own readings: one every 10 minutes, the last two days.
# Slower than that is a slowdown (red under 75% of normal, yellow under 87%). Until a sensor has six hours of readings
# (after which "normal" is the speed it beats 30% of the time) the plain speed cutoffs above are used.
NORMAL_EVERY, NORMAL_KEEP, NORMAL_MIN = 600, 288, 36


def level_for(mph: float, past: list) -> str:
    if len(past) < NORMAL_MIN:
        return speed_level(mph)
    normal = sorted(past)[int(len(past) * .7)]
    return "red" if mph < normal * .75 else "yellow" if mph < normal * .87 else "green"


# Spots on main roads where neither state has a public speed reading, looked up with TomTom's Flow Segment Data: 20,000 free
# lookups a month, on an allowance of its own; past it TomTom refuses, it never bills. 22 spots every 45 minutes by day and
# every 2.5 hours overnight is about 570 a day; the caps below hold it under the free amount whatever happens.
FLOW_SPOTS = [("I-95 near North East", 39.63561, -75.94975), ("US 40 in Elkton", 39.59868, -75.82221),
              ("US 40 near Perryville", 39.5769, -76.05062), ("MD 213 near Chesapeake City", 39.54286, -75.80475),
              ("MD 272 in North East", 39.60262, -75.94279),
              ("US 13 north of Salisbury", 38.41598, -75.56611), ("US 13 Business, Salisbury", 38.38492, -75.58226),
              ("US 50 Business, Salisbury", 38.367, -75.6), ("US 13 near Fruitland", 38.30477, -75.61335),
              ("MD 12 south of Salisbury", 38.32384, -75.55795), ("MD 349 west of Salisbury", 38.36857, -75.65892),
              ("US 13 near Princess Anne", 38.20443, -75.69886), ("US 13 near Westover", 38.13059, -75.69767),
              ("MD 413 toward Crisfield", 38.03317, -75.78083), ("US 50 in Cambridge", 38.56582, -76.06509),
              ("MD 16 near East New Market", 38.59893, -75.92562), ("MD 331 near Hurlock", 38.62223, -75.86074),
              ("US 13 near Oak Hall", 37.92046, -75.54943), ("US 13 near Onley", 37.70393, -75.70262),
              ("US 13 near Exmore", 37.54023, -75.82133), ("VA 175 toward Chincoteague", 37.93525, -75.46009),
              ("US 13 near Cheriton", 37.29579, -75.97099)]
FLOW_DAY, FLOW_MONTH = 630, 19000
FLOW = {"at": 0, "roads": []}             # served at flow.json


def flow_road(name: str, d: dict) -> dict | None:
    """One road from a TomTom answer; None when it isn't a live reading."""
    now, free = d.get("currentSpeed"), d.get("freeFlowSpeed")
    pts = [[round(p["latitude"], 5), round(p["longitude"], 5)] for p in (d.get("coordinates") or {}).get("coordinate") or []]
    if not now or not free or (d.get("confidence") or 0) < 0.75 or d.get("roadClosure") or len(pts) < 2:
        return None
    step = max(1, -(-len(pts) // 39))
    return {"name": name, "mph": round(now), "normal": round(free), "line": pts[::step] + ([pts[-1]] if (len(pts) - 1) % step else []),
            "level": "red" if now < free * .75 else "yellow" if now < free * .87 else "green"}


MD_COUNTIES = {n.lower(): n for n in ("Cecil", "Kent", "Queen Anne's", "Talbot", "Caroline", "Dorchester", "Wicomico",
                                      "Somerset", "Worcester")}


def thin(geom: dict, tol: float = 0.003) -> dict:
    """The same outline with far fewer points (off by at most about 300 yards): NWS coastal zones trace every
    marsh and can be megabytes each. Small outlines, like storm warnings, are left exactly as issued."""
    def ring(r):
        if len(r) < 60:
            return r
        keep, stack = {0, len(r) // 2, len(r) - 1}, [(0, len(r) // 2), (len(r) // 2, len(r) - 1)]
        while stack:
            a, b = stack.pop()
            (x1, y1), (x2, y2) = r[a][:2], r[b][:2]
            dx, dy, far, at = x2 - x1, y2 - y1, tol, None
            n = (dx * dx + dy * dy) ** 0.5
            for i in range(a + 1, b):
                x, y = r[i][0] - x1, r[i][1] - y1
                d = abs(dx * y - dy * x) / n if n else (x * x + y * y) ** 0.5
                if d > far:
                    far, at = d, i
            if at is not None:
                keep.add(at); stack += [(a, at), (at, b)]
        return [[round(r[i][0], 4), round(r[i][1], 4)] for i in sorted(keep)]

    def size(r):
        return max(p[0] for p in r) - min(p[0] for p in r) + max(p[1] for p in r) - min(p[1] for p in r)

    def poly(p):                                       # holes and islands too small to see are dropped
        return [ring(p[0])] + [ring(h) for h in p[1:] if size(h) > 0.02]
    if geom.get("type") == "Polygon":
        return {"type": "Polygon", "coordinates": poly(geom["coordinates"])}
    if geom.get("type") == "MultiPolygon":
        ps = geom["coordinates"]
        big = [p for p in ps if size(p[0]) > 0.02] or ps
        return {"type": "MultiPolygon", "coordinates": [poly(p) for p in big]}
    if geom.get("type") == "GeometryCollection":
        return dict(geom, geometries=[thin(g) for g in geom.get("geometries") or []])
    return geom


class Conditions:
    def __init__(self, cfg: dict, publish, extractor=None):
        from .statealerts import StateAlerts
        self.state_alerts = StateAlerts(extractor)
        self._news_public: list[dict] = []
        self.cfg = cfg or {}
        self.publish = publish          # async callback(dict)
        self.state = {"speeds": [], "temps": [], "alerts": [], "public_alerts": [],
                      "ice": {"spots": [], "counties": []}, "roadwork": [], "tides": [], "fog": [], "updated": None}
        self._tides_at: dict[str, float] = {}        # station -> when its predictions were last read
        self._nws_public: list[dict] = []
        self._sign_public: list[dict] = []
        self.on_slowdown = None          # async callback(event: dict, cleared: bool)
        self._speed_hist: dict[str, list[float]] = {}
        self._slow: dict[str, dict] = {}
        self.normal_file = Path(os.environ.get("SPEED_NORMAL_FILE", "/var/lib/delmarva/speed_normal.json"))
        self._normal_at = 0.0
        self._snow: dict | None = None
        self._routes_at = self._flow_next = 0.0
        try:
            self._normal: dict[str, list] = json.loads(self.normal_file.read_text())
        except Exception:
            self._normal = {}
        self.zone_cache: dict[str, dict] = {}
        self.last_file = Path(os.environ.get("CONDITIONS_FILE", "/var/lib/delmarva/conditions_last.json"))
        self._saved = 0.0
        self._started = time.time()

    def remember(self):
        """Keep a copy of the board's weather and roads, at most every 30 seconds."""
        if time.time() - self._saved < 30:
            return
        self._saved = time.time()
        try:
            tmp = self.last_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state)); tmp.replace(self.last_file)
        except OSError:
            pass

    def recall(self) -> bool:
        """After a restart: start from the last copy, so the crawl and map aren't blank until every source has
        been read again. Alerts that have ended since are dropped; public safety alerts are always read afresh."""
        from datetime import datetime
        try:
            if time.time() - self.last_file.stat().st_mtime > 1800:
                return False
            old = json.loads(self.last_file.read_text())
        except (OSError, ValueError):
            return False

        def still(a):
            try:
                return datetime.fromisoformat(a["ends"]).timestamp() > time.time()
            except (KeyError, TypeError, ValueError):
                return True
        old["alerts"] = [a for a in old.get("alerts") or [] if still(a)]
        old["public_alerts"] = []
        self.state.update(old)
        return True

    async def run(self):
        if self.recall():
            await self.publish(self.state)
        await asyncio.gather(self._loop(self.speeds, 60), self._loop(self.temps, 600),
                             self._loop(self.alerts, 60), self._loop(self.signs, 60),
                             self._loop(self.ice, 600), self._loop(self.news_alerts, 300),
                             self._loop(self.roadwork, 300), self._loop(self.winds, 600),
                             self._loop(self.flow_spots, 60), self._loop(self.routes, 180),
                             self._loop(self.cameras, 3600), self._loop(self.tides, 900))

    async def tides(self) -> bool:
        """High and low tide predictions for the rivers, from NOAA (free, official). Four days are read at a
        time and refreshed twice a day, so an outage at NOAA doesn't empty the display."""
        now, got = time.time(), {t["id"]: t for t in self.state.get("tides") or []}
        due = [s for s in TIDE_STATIONS if now - self._tides_at.get(s[0], 0) > 12 * 3600]
        if not due:
            return False
        from datetime import datetime, timedelta, timezone
        begin = (datetime.now(timezone.utc) - timedelta(hours=12)).strftime("%Y%m%d %H:%M")
        failed = []
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "DelmarvaIncidentsNow/1.0"}) as c:
            for sid, river, place in due:
                try:
                    r = await c.get("https://api.tidesandcurrents.noaa.gov/api/prod/datagetter", params={
                        "product": "predictions", "application": "DelmarvaIncidentsNow", "datum": "MLLW", "station": sid,
                        "time_zone": "gmt", "units": "english", "interval": "hilo", "format": "json",
                        "begin_date": begin, "range": 96})
                    ev = [{"t": int(datetime.strptime(p["t"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()),
                           "k": p["type"][0]} for p in r.json()["predictions"]]
                    if ev:
                        got[sid] = {"id": sid, "river": river, "place": place, "tides": ev}
                        self._tides_at[sid] = now
                except Exception as e:
                    failed.append(f"{place}: {type(e).__name__}")
                await asyncio.sleep(0.3)
        if failed:                                       # those are tried again in 15 minutes
            log.warning("tides: %d of %d stations failed (%s)", len(failed), len(due), "; ".join(failed)[:160])
        self.state["tides"] = [got[s[0]] for s in TIDE_STATIONS if s[0] in got]
        log.info("tides: %d rivers", len(self.state["tides"]))
        return len(failed) < len(due)

    async def news_alerts(self) -> bool:
        return self.refresh_alerts()        # drops alerts that have gone 72 hours without a new report

    def refresh_alerts(self) -> bool:
        self._news_public = self.state_alerts.active()
        self._merge_public()
        return True

    async def _loop(self, fn, every):
        while True:
            try:
                if await fn():
                    self.state["updated"] = time.time()
                    await self.publish(self.state)
                    if self.state["alerts"] or time.time() - self._started > 180:      # not before the alerts are in
                        self.remember()
            except Exception as e:
                log.warning("%s update failed: %s", fn.__name__, e)
            await asyncio.sleep(every)

    # ------------------------------------------------------------- speeds
    async def speeds(self) -> bool:
        url = self.cfg.get("speed_url")
        if not url:
            return False
        async with httpx.AsyncClient(timeout=20) as c:
            data = (await c.get(url)).json()
        rows = data.get("features") if isinstance(data, dict) else data
        if isinstance(data, dict) and not rows:
            rows = data.get("data") or []
        b = (37.85, 39.85, -76.5, -75.0)
        out = []
        learn = time.time() - self._normal_at >= NORMAL_EVERY - 5
        for row in rows or []:
            a = row.get("attributes", row)
            g = row.get("geometry") or {}
            low = {str(k).lower(): v for k, v in a.items()}
            lat = low.get("lat") or low.get("latitude") or g.get("y")
            lon = low.get("lon") or low.get("longitude") or g.get("x")
            if lat is None or lon is None or not (b[0] <= float(lat) <= b[1] and b[2] <= float(lon) <= b[3]):
                continue
            # CHART reports speed per direction in "zones"; values of 0 or 200+ mean "no reading"
            speeds = [float(z.get("speed")) for z in (a.get("zones") or [])
                      if isinstance(z.get("speed"), (int, float)) and 0 < z.get("speed") < 120]
            if not a.get("zones"):
                for k in ("speed", "avgspeed", "avg_speed", "average_speed"):
                    v = low.get(k)
                    if isinstance(v, (int, float)) and 0 < v < 120:
                        speeds.append(float(v))
            if not speeds:
                continue
            mph = min(speeds)                          # worst direction decides the color
            past = self._normal.setdefault(f"{float(lat):.4f},{float(lon):.4f}", [])
            if learn:
                past.append(round(mph))
                del past[:-NORMAL_KEEP]
            out.append({"lat": float(lat), "lon": float(lon), "mph": round(mph),
                        "level": level_for(mph, past), "desc": str(low.get("description") or low.get("name") or "")})
        self.state["speeds"] = out
        if learn and out:
            self._normal_at = time.time()
            try:
                self.normal_file.write_text(json.dumps(self._normal))
            except OSError as e:
                log.warning("normal speeds not saved: %s", e)
        from .feeds import ChartFeed, HereCrashFeed
        self.state["backups"] = ChartFeed.backups         # backups Maryland's highway operators report
        # congestion HERE reports, good until its next two checks
        self.state["jams"] = HereCrashFeed.jams if time.time() - HereCrashFeed.jams_at < 2700 else []
        await self._check_slowdowns(out)
        return True

    async def routes(self) -> bool:
        """Maryland's travel times on US 50 between the Bay Bridge and Ocean City (MDOT SHA), each with its average speed."""
        async with httpx.AsyncClient(timeout=20) as c:
            rows = (await c.get("https://chartexp1.sha.maryland.gov/CHARTExportClientService/getTravelRouteDataJSON.do")).json().get("data") or []
        out, learn = [], time.time() - self._routes_at >= NORMAL_EVERY - 5
        for r in rows:
            name, mph = str(r.get("name") or ""), r.get("speed")
            if not re.match(r"US 50 (East|West), ", name) or re.search(r"I-\d", name) or not isinstance(mph, (int, float)) or not 0 < mph < 100:
                continue
            past = self._normal.setdefault("route:" + name, [])
            if learn:
                past.append(round(mph))
                del past[:-NORMAL_KEEP]
            out.append({"name": name, "mph": round(mph), "level": level_for(mph, past)})
        if learn:
            self._routes_at = time.time()
        self.state["routes"] = out
        return bool(out)

    async def flow_spots(self) -> bool:
        key = os.environ.get("TOMTOM_API_KEY") or self.cfg.get("tomtom_api_key", "")
        from zoneinfo import ZoneInfo
        now, local = time.time(), datetime.now(ZoneInfo("America/New_York"))
        if not key or now < self._flow_next:
            return False
        self._flow_next = now + (2700 if 6 <= local.hour < 22 else 9000)
        f = self.normal_file.with_name("flow_usage.json")
        try:
            u = json.loads(f.read_text())
        except Exception:
            u = {}
        utc = time.gmtime(now)
        day, month = time.strftime("%Y-%m-%d", utc), time.strftime("%Y-%m", utc)
        u = {"day": day, "month": month, "today": u.get("today", 0) if u.get("day") == day else 0,
             "total": u.get("total", 0) if u.get("month") == month else 0}
        if u["today"] + len(FLOW_SPOTS) > FLOW_DAY or u["total"] + len(FLOW_SPOTS) > FLOW_MONTH:
            return False
        u["today"] += len(FLOW_SPOTS); u["total"] += len(FLOW_SPOTS)
        try:
            f.write_text(json.dumps(u))                  # counted before asking; if it can't be saved, don't ask
        except OSError as e:
            log.warning("road speeds: count not saved, skipped (%s)", e)
            return False
        roads = []
        async with httpx.AsyncClient(timeout=15) as c:
            for name, la, lo in FLOW_SPOTS:
                try:
                    r = await c.get("https://api.tomtom.com/traffic/services/4/flowSegmentData/absolute/10/json",
                                    params={"point": f"{la},{lo}", "unit": "MPH", "key": key})
                    if r.status_code in (402, 403, 429):
                        log.warning("road speeds: TomTom answered %s; trying again in 6 hours", r.status_code)
                        self._flow_next = now + 6 * 3600
                        break
                    x = flow_road(name, r.json().get("flowSegmentData") or {})
                    if x:
                        roads.append(x)
                except Exception as e:
                    log.warning("road speeds: %s: %s", name, type(e).__name__)
                await asyncio.sleep(0.3)
        if roads:
            FLOW.update(at=int(now), roads=roads)
        log.info("road speeds: %d of %d spots live (%d lookups this month)", len(roads), len(FLOW_SPOTS), u["total"])
        return False                                      # the page reads flow.json by itself

    async def _check_slowdowns(self, readings: list[dict]):
        """A sensor that read 50+ mph for the last 10 minutes and suddenly reads under 25 mph on two
        readings in a row usually means a crash or a lane blocked just ahead. Cleared at 45+ mph."""
        if not self.on_slowdown:
            return
        for r in readings:
            key = f"{r['lat']:.4f},{r['lon']:.4f}"
            hist = self._speed_hist.setdefault(key, [])
            hist.append(r["mph"])
            del hist[:-14]
            before = sorted(hist[:-2])
            if key not in self._slow:
                if len(before) >= 8 and before[len(before) // 2] >= 50 and max(hist[-2:]) < 25:
                    ev = {"key": f"slow:{key}", "lat": r["lat"], "lon": r["lon"], "mph": r["mph"],
                          "normal": before[len(before) // 2], "desc": r.get("desc", "")}
                    self._slow[key] = ev
                    try:
                        await self.on_slowdown(ev, False)
                    except Exception as e:
                        log.warning("slowdown report failed: %s", e)
            elif min(hist[-2:]) >= 45:
                ev = self._slow.pop(key)
                try:
                    await self.on_slowdown(ev, True)
                except Exception as e:
                    log.warning("slowdown clear failed: %s", e)

    # ------------------------------------------------------------- cameras
    async def cameras(self) -> bool:
        """Public traffic cameras on Delmarva (MD CHART and DelDOT live video), so the page can show
        the nearest one under the call list. Both agencies publish these streams for public viewing."""
        import httpx
        from .winds import on_delmarva
        out = []
        async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "DelmarvaIncidentsNow/1.0"}) as c:
            try:
                r = await c.get("https://chartexp1.sha.maryland.gov/CHARTExportClientService/getCameraMapDataJSON.do")
                for x in r.json().get("data") or []:
                    la, lo = x.get("lat"), x.get("lon")
                    if la is None or lo is None or not on_delmarva(la, lo):
                        continue
                    if x.get("commMode") != "ONLINE" or not x.get("cctvIp") or not x.get("id"):
                        continue
                    out.append({"lat": la, "lon": lo, "title": str(x.get("description") or "").title(),
                                "src": "MD CHART",
                                "hls": f"https://{x['cctvIp']}/rtplive/{x['id']}/playlist.m3u8"})
            except Exception as e:
                log.warning("CHART cameras failed: %s", e)
            try:
                r = await c.get("https://tmc.deldot.gov/json/videocamera.json")
                for x in r.json().get("videoCameras") or []:
                    la, lo = x.get("lat"), x.get("lon")
                    url = (x.get("urls") or {}).get("m3u8s")
                    if la is None or lo is None or not url or not x.get("enabled") or not on_delmarva(la, lo):
                        continue
                    out.append({"lat": la, "lon": lo, "title": str(x.get("title") or "").title(),
                                "src": "DelDOT", "hls": url.replace(":443/", "/")})
            except Exception as e:
                log.warning("DelDOT cameras failed: %s", e)
        if not out:
            return False
        self.state["cameras"] = out
        log.info("cameras: %d on Delmarva", len(out))
        return True

    # --------------------------------------------------------------- winds
    async def winds(self) -> bool:
        """Winds and peak gusts of the last hour for the wind maps (see winds.py for the sources)."""
        from .winds import Winds
        if not hasattr(self, "_winds"):
            self._winds = Winds()
        w = await self._winds.read()
        self.state["winds"] = w
        log.info("winds: %d stations, strongest %s mph, top gust %s mph", len(w),
                 max((x["mph"] for x in w), default="-"), max((x["gust"] or 0 for x in w), default="-"))
        return True

    # --------------------------------------------------------------- temps
    async def temps(self) -> bool:
        """Current temperatures for the crawl, from the National Weather Service's airport weather
        stations around the peninsula (official readings, no daily limit). Open-Meteo is only the
        backup, because its free daily allowance is shared with the ice check."""
        out, winds, fog = [], [], []
        kmh = lambda q: round(q["value"] * 0.621371) if isinstance(q, dict) and q.get("value") is not None else None
        async with httpx.AsyncClient(timeout=15, headers=NWS_HEADERS) as c:
            for town, county, st in CRAWL_STATIONS:
                try:
                    r = await c.get(f"https://api.weather.gov/stations/{st}/observations/latest")
                    p = (r.json().get("properties") or {}) if r.status_code == 200 else {}
                    v = (p.get("temperature") or {}).get("value")
                    ts = p.get("timestamp") or ""
                    from datetime import datetime, timezone
                    fresh = ts and (datetime.now(timezone.utc) - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() < 3 * 3600
                    mi = fog_miles(p) if fresh else None
                    if mi is not None:
                        ll = STATION_LL.get(st) or (None, None)
                        fog.append({"town": town, "county": county, "mi": mi, "lat": ll[0], "lon": ll[1], "at": ts})
                    if v is not None and fresh:
                        out.append({"town": town, "county": county, "f": round(v * 9 / 5 + 32)})
                except Exception as e:
                    log.debug("station %s: %s", st, e)
        self.state["fog"] = fog
        if len(out) < 4:                                   # most stations quiet: try Open-Meteo
            try:
                pts = crawl_points()
                params = {"latitude": ",".join(str(p[2]) for p in pts), "longitude": ",".join(str(p[3]) for p in pts),
                          "current": "temperature_2m", "temperature_unit": "fahrenheit"}
                async with httpx.AsyncClient(timeout=20) as c:
                    data = (await c.get("https://api.open-meteo.com/v1/forecast", params=params)).json()
                data = data if isinstance(data, list) else [data]
                om = [{"town": p[1], "county": p[0], "f": round(d["current"]["temperature_2m"])}
                      for p, d in zip(pts, data) if isinstance(d, dict) and d.get("current")]
                if len(om) > len(out):
                    out = om
            except Exception as e:
                log.warning("temperatures backup failed: %s", e)
        if out:
            self.state["temps"] = out
        return bool(out)

    # ------------------------------------------------------ road closures and work zones
    async def roadwork(self) -> bool:
        """Road closures and work zones on Delmarva: Maryland CHART's Active Road Closures feed and
        DelDOT's travel advisories (construction, road closures). Shoulder-only work is left out."""
        from .places import COUNTIES
        import re
        out = []
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "DelmarvaIncidentsNow/1.0"}) as c:
            url = self.cfg.get("closures_url") or \
                "https://chartexp1.sha.maryland.gov/CHARTExportClientService/getActiveClosureMapDataJSON.do"
            try:
                rows = (await c.get(url)).json()
                rows = rows.get("data") or rows.get("features") or [] if isinstance(rows, dict) else rows
                md = {x.lower() for x in COUNTIES}
                for r in rows:
                    a = r.get("attributes", r)
                    county = str(a.get("county") or "").replace(" County", "")
                    from .places import on_bay_bridge
                    if on_bay_bridge(a.get("lat"), a.get("lon")):
                        county = "Queen Anne's"
                    if county.lower() not in md or a.get("closed") or a.get("lat") is None:
                        continue
                    lanes = str(a.get("lanesStatus") or a.get("lanesClosed") or "")
                    low = lanes.lower()
                    if lanes and "lane" not in low and "all" not in low and "ramp" not in low:
                        continue                                       # shoulder work only
                    full = "all lanes closed" in low or "road closed" in low
                    where = re.sub(r"^\s*(Active Closure|Closure)\s*@\s*", "", str(a.get("description") or a.get("name") or ""))
                    where = re.sub(r"\s*\(MM [^)]*\)", "", where).strip()
                    out.append({"id": f"md:{a.get('id')}", "kind": "closure" if full else "work",
                                "where": road_words(where),
                                "detail": lanes, "county": county, "lat": float(a["lat"]), "lon": float(a["lon"])})
            except Exception as e:
                log.warning("CHART closures failed: %s", e)
            try:
                d = (await c.get("https://tmc.deldot.gov/json/advisory.json")).json()
                cmap = {"N": "New Castle", "K": "Kent (DE)", "S": "Sussex"}
                for a in d.get("advisories") or []:
                    code = (a.get("type") or {}).get("code")
                    w = a.get("where") or {}
                    text = " ".join(str(w.get("location") or "").split())
                    if w.get("lat") is None or not text:
                        continue
                    up = text.upper()
                    wx = weather_road(code, text, a.get("impact"))
                    if wx:
                        out.append({"id": f"de:{a.get('id')}", "kind": wx[0], "where": wx[1], "detail": wx[2],
                                    "county": cmap.get(((w.get("county") or {}).get("code") or ""), ""),
                                    "lat": float(w["lat"]), "lon": float(w["lon"])})
                        continue
                    if code == "RC" or (code == "ST" and "CLOSED" in up):
                        kind = "closure"
                    elif code == "C":
                        kind = "closure" if re.search(r"\bRD\b.*\bCLOSED BETWEEN|IS CLOSED|ROAD CLOSED", up) and "LANE" not in up else "work"
                    else:
                        continue
                    where, _, detail = text.partition(":")
                    out.append({"id": f"de:{a.get('id')}", "kind": kind, "where": road_words(where),
                                "detail": road_words(detail.strip() or str(a.get("impact") or ""), sentence=True),
                                "county": cmap.get(((w.get("county") or {}).get("code") or ""), ""),
                                "lat": float(w["lat"]), "lon": float(w["lon"])})
            except Exception as e:
                log.warning("DelDOT advisories failed: %s", e)
        from .feeds import ChartFeed
        out += [md_weather_road(x) for x in ChartFeed.weather]
        out.sort(key=lambda x: ({"closure": 0, "flood": 1, "weather": 2}.get(x["kind"], 3), x["county"], x["where"]))
        self.state["roadwork"] = out
        log.info("roadwork: %d closures, %d flooded, %d work zones", *(sum(r["kind"] == k for r in out) for k in ("closure", "flood", "work")))
        return True

    # -------------------------------------------------------------- alerts
    async def _zone_shape(self, c: httpx.AsyncClient, url: str):
        return (await self._zone(c, url))[0]

    async def _zone(self, c: httpx.AsyncClient, url: str):
        """(geometry, name) of an NWS zone, cached."""
        if url not in self.zone_cache:
            r = await c.get(url)
            j = r.json() if r.status_code == 200 else {}
            if not j.get("geometry"):
                return None, ""                          # busy or missing: try again next time, don't remember it
            self.zone_cache[url] = (j.get("geometry"), (j.get("properties") or {}).get("name", ""))
        return self.zone_cache[url]

    async def alerts(self) -> bool:
        async with httpx.AsyncClient(timeout=20, headers=NWS_HEADERS) as c:
            feats = []
            for st in NWS_AREAS:                         # the peninsula spans three states
                feats += (await c.get("https://api.weather.gov/alerts/active", params={"area": st})).json().get("features", [])
            try:      # marine watches/warnings (bays, sounds, rivers, ocean waters) — kept only if near us
                r = await c.get("https://api.weather.gov/alerts/active", params={"area": "AN"})
                marine = [f for f in r.json().get("features", []) if r.status_code == 200]
            except Exception as e:                       # land alerts still show if this fails
                log.warning("marine alerts failed: %s", e)
                marine = []
            out, public, seen = [], [], set()
            for f, is_marine in [(f, False) for f in feats] + [(f, True) for f in marine]:
                p = f.get("properties", {})
                event = p.get("event", "")
                if not is_marine:
                    pa = PUBLIC_EVENTS.get(event)
                    if pa:                                       # AMBER / Blue Alerts on the Eastern Shore, full text
                        from .statealerts import on_shore
                        # areaDesc lists every county for statewide alerts, so only the alert's own words count
                        if not on_shore(" ".join(str(p.get(k) or "") for k in ("description", "headline", "instruction"))):
                            continue
                        public.append({"kind": pa, "title": f"{pa.upper()} ALERT",
                                       "text": _clean(" ".join(x for x in (p.get("description") or p.get("headline"),
                                                                            p.get("instruction")) if x), 1500),
                                       "ends": p.get("ends") or p.get("expires")})
                        continue
                    ce = CIVIL_EVENTS.get(event)
                    if ce:                                       # only when it covers our counties
                        fips = set((p.get("geocode") or {}).get("SAME") or [])
                        if any(x in COUNTY_FIPS for x in fips):           # (statewide DE/VA messages too)
                            public.append({"kind": ce, "title": event.upper(),
                                           "text": _clean(" ".join(x for x in (p.get("description") or p.get("headline"),
                                                                                p.get("instruction")) if x), 1500),
                                           "ends": p.get("ends") or p.get("expires")})
                        continue
                elif event in PUBLIC_EVENTS or event in CIVIL_EVENTS:
                    continue
                # every weather warning, watch and advisory (statements are left out)
                kind = ("warning" if ("Warning" in event or "Emergency" in event) else "watch" if "Watch" in event
                        else "advisory" if "Advisory" in event or event == "Air Quality Alert" else None)
                if not kind or p.get("id") in seen or p.get("status", "Actual") != "Actual":
                    continue
                if is_marine:
                    counties = []
                else:
                    fips = set((p.get("geocode") or {}).get("SAME") or [])
                    counties = sorted({COUNTY_FIPS[x] for x in fips if x in COUNTY_FIPS})
                    if not counties:
                        continue
                shapes, where, zone_based = [], "", False
                if is_marine:
                    # marine alerts often cover many zones: keep only the waters around Delmarva,
                    # and name only those
                    if f.get("geometry"):
                        shapes = [f["geometry"]] if _touches_delmarva(f["geometry"]) else []
                        where = _clean(p.get("areaDesc") or "", 600) if shapes else ""
                    else:
                        names = []
                        for z in p.get("affectedZones", [])[:30]:
                            g, nm = await self._zone(c, z)
                            if g and _touches_delmarva(g):
                                shapes.append(g)
                                names.append(nm)
                        where = "; ".join(n for n in names if n)
                    if not shapes:
                        continue
                else:
                    shapes = [f["geometry"]] if f.get("geometry") else []
                    zone_based = not shapes                    # the page draws these from its own county outlines
                seen.add(p.get("id"))
                words = " ".join(str(p.get(k) or "") for k in ("headline", "description", "instruction"))
                note = air_note(words) if event == "Air Quality Alert" else \
                    fog_note(p.get("description") or "") if "Fog" in event else \
                    surge_note(p.get("description") or "") if ("Storm Surge" in event or "Coastal Flood" in event) else ""
                out.append({"id": p.get("id"), "note": note, "event": event, "kind": kind, "counties": counties,
                            "marine": is_marine, "where": where, "zones": (not is_marine) and zone_based,
                            "headline": p.get("headline", ""), "ends": p.get("ends") or p.get("expires"),
                            # the page draws county-wide alerts from its own county lines, so their outlines aren't sent
                            "shapes": [] if zone_based and counties else [thin(g) for g in shapes]})
                if event == "Tornado Warning":
                    out[-1]["track"] = storm_track(p.get("parameters") or {})
            try:
                rows = (await c.get("https://chartexp1.sha.maryland.gov/CHARTExportClientService/getSEPMapDataJSON.do")).json()
                self._snow = snow_emergency(rows.get("data") if isinstance(rows, dict) else rows, MD_COUNTIES)
            except Exception as e:                       # keep the last one through an outage
                log.warning("snow emergency plans failed: %s", e)
            if self._snow:
                out.append(self._snow)
        # advisories first, then watches, then warnings, so the most serious draw on top
        out.sort(key=lambda a: ({"advisory": 0, "watch": 1, "warning": 2}[a["kind"]], a["event"]))
        self.state["alerts"] = out
        self._nws_public = public
        self._merge_public()
        return True

    # ------------------------------------------- highway message signs (Silver etc.)
    async def signs(self) -> bool:
        url = self.cfg.get("message_sign_url")
        if not url:
            return False
        async with httpx.AsyncClient(timeout=20) as c:
            data = (await c.get(url)).json()
        rows = (data.get("features") or data.get("data") or []) if isinstance(data, dict) else data
        found = {}
        for row in rows or []:
            a = row.get("attributes", row) if isinstance(row, dict) else {}
            text = a.get("msgPlain") or " ".join(
                str(v) for k, v in a.items()
                if isinstance(v, str) and any(w in str(k).lower() for w in ("message", "text")))
            text = _clean(text.replace("[nl]", " ").replace("[np]", " "))
            up = text.upper()
            from .statealerts import on_shore
            for kind in ("AMBER", "SILVER", "BLUE", "PURPLE", "YELLOW"):
                if f"{kind} ALERT" in up and on_shore(text):           # only alerts naming a Shore place
                    found.setdefault((kind, up), {"kind": kind.lower(), "title": f"{kind} ALERT",
                                                  "text": text, "ends": None})
        self._sign_public = list(found.values())
        self._merge_public()
        self.state["baybridge"] = _bay_bridge_signs(rows)
        return True

    def _merge_public(self):
        """Official EAS text first, then alerts read from MCMUP posts and news, then highway signs.
        The same alert seen in several places is shown once."""
        seen, out = set(), []
        nws_text = " ".join(a["text"].upper() for a in self._nws_public)
        news = [a for a in self._news_public if not (a.get("name") and a["name"].upper() in nws_text)]
        import re as _re
        plates = {_re.sub(r"^(MD|DE|VA|PA)(?=[A-Z0-9]{4})", "", _re.sub(r"[^A-Z0-9]", "", a["plate"].upper()))
                  for a in news if a.get("plate")}
        names = {w for a in news for w in (a.get("name") or "").upper().split() if len(w) > 3}
        from .water import WATER
        for a in self._nws_public + news + WATER.active() + self._sign_public:
            if a in self._sign_public:
                flat = _re.sub(r"[^A-Z0-9]", "", a["text"].upper())
                if any(p and p in flat for p in plates) or any(n in a["text"].upper() for n in names):
                    continue                            # the sign repeats an alert we already show in full
            k = (a["kind"], a["text"][:60].upper())
            if k not in seen:
                seen.add(k)
                out.append({k2: v for k2, v in a.items() if k2 not in ("plate", "name")})
        self.state["public_alerts"] = out


def _deg(v):
    """'34F' -> 34.0 ; '30F to 34F' -> 30.0 (lowest) ; '' -> None"""
    import re as _re
    nums = [float(x) for x in _re.findall(r"-?\d+(?:\.\d+)?", str(v or ""))]
    return min(nums) if nums else None


def _ice_weather(temp, dew, rh, wet_now: str, wet_recent: float):
    """Is ice possible at this temperature (pavement if known, else air)? Needs a freezing surface AND
    moisture: precipitation falling now, rain or snow in the last 3 hours that can refreeze, or frost
    (dew point within 1°F of the surface temperature, or humidity 92%+). Returns a reason or None."""
    if temp is None or temp > 32:
        return None
    if wet_now:
        return wet_now
    if wet_recent and wet_recent >= 0.01:
        return f"{wet_recent:.2f} in. of precipitation in the last 3 hours could refreeze"
    if dew is not None and dew >= temp - 1:
        return "frost forming"
    if rh is not None and rh >= 92:
        return "frost or freezing fog possible"
    return None


async def _open_meteo(c: httpx.AsyncClient, pts: list[tuple[float, float]]) -> list[dict]:
    """Current temperature, dew point, humidity, precipitation now and over the last 3 hours."""
    if not pts:
        return []
    r = await c.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": ",".join(f"{a:.4f}" for a, _ in pts), "longitude": ",".join(f"{b:.4f}" for _, b in pts),
        "current": "temperature_2m,dew_point_2m,relative_humidity_2m,precipitation,rain,snowfall,showers",
        "hourly": "precipitation", "past_hours": 3, "forecast_hours": 0,
        "temperature_unit": "fahrenheit", "precipitation_unit": "inch", "timezone": "America/New_York"})
    data = r.json()
    data = data if isinstance(data, list) else [data]
    out = []
    for d in data:
        cur = d.get("current") or {}
        snow, rain = cur.get("snowfall") or 0, (cur.get("rain") or 0) + (cur.get("showers") or 0)
        now = "snow falling" if snow > 0 else "rain or drizzle falling" if rain > 0 else \
              "precipitation falling" if (cur.get("precipitation") or 0) > 0 else ""
        out.append({"t": cur.get("temperature_2m"), "dew": cur.get("dew_point_2m"),
                    "rh": cur.get("relative_humidity_2m"), "now": now,
                    "recent": sum(x or 0 for x in ((d.get("hourly") or {}).get("precipitation") or []))})
    return out


async def ice(self) -> bool:
    """Blue 'Ice possible' roads, shown only where the weather on that road favors ice right now:
    - road weather stations: pavement at/below 32°F plus moisture (see _ice_weather); stations without
      their own moisture sensors use the weather at that spot
    - roads near towns whose air is at/below 32°F with moisture (no pavement sensor there)
    - maintenance shops reporting snow/ice coverage, drawn only on that county's roads near a spot
      where the weather favors ice."""
    spots, areas, counties = [], [], {}
    b = (37.85, 39.85, -76.5, -75.0)
    async with httpx.AsyncClient(timeout=20) as c:
        stations = []
        if self.cfg.get("road_weather_url"):
            rows = (await c.get(self.cfg["road_weather_url"])).json().get("data") or []
            for r in rows:
                lat, lon = r.get("lat"), r.get("lon")
                if lat is None or not (b[0] <= lat <= b[1] and b[2] <= lon <= b[3]) or not in_area(lat, lon):
                    continue                                     # the box also takes in Harford County and beyond
                stations.append(r)
        towns = crawl_points()
        # only ask the weather service when it could be freezing somewhere (saves requests)
        cold_station = any((_deg(r.get("pavementTemp")) or 99) <= 34 or (_deg(r.get("airTemp")) or 99) <= 34
                           for r in stations)
        cold_town = any((t.get("f") if isinstance(t, dict) else 99) <= 34 for t in self.state.get("temps") or [])
        if not (cold_station or cold_town or not self.state.get("temps")):
            self.state["ice"] = {"spots": [], "areas": [], "counties": []}
            return True
        wx = await _open_meteo(c, [(r["lat"], r["lon"]) for r in stations] + [(t[2], t[3]) for t in towns])
        st_wx, town_wx = wx[:len(stations)], wx[len(stations):]
        for r, w in zip(stations, st_wx):
            pave = _deg(r.get("pavementTemp"))
            temp = pave if pave is not None else w.get("t")
            precip = str(r.get("precipitationType") or "").strip()
            falling = precip if precip and precip.lower() not in ("none", "n/a", "unknown", "no data available") else ""
            dew = _deg(r.get("dewPoint"))
            rh = _deg(r.get("relativeHumidity"))
            why = _ice_weather(temp, dew if dew is not None else w.get("dew"), rh if rh is not None else w.get("rh"),
                               falling.lower() or w.get("now", ""), w.get("recent", 0))
            if why:
                label = "pavement" if pave is not None else "air"
                spots.append({"lat": r["lat"], "lon": r["lon"],
                              "desc": f"Ice possible on {r.get('description', 'this road')}: {label} {int(temp)}°F, {why}"})
        for (cty, town, lat, lon), w in zip(towns, town_wx):
            why = _ice_weather(w.get("t"), w.get("dew"), w.get("rh"), w.get("now", ""), w.get("recent", 0))
            if why:
                areas.append({"lat": lat, "lon": lon, "county": cty,
                              "desc": f"Ice possible on roads near {town}: air {round(w['t'])}°F, {why}"})
        if self.cfg.get("road_conditions_url"):
            rows = (await c.get(self.cfg["road_conditions_url"])).json().get("data") or []
            for r in rows:
                county = str(r.get("county") or "").replace(" County", "")
                if county not in COUNTY_FIPS.values():
                    continue
                bad = [f"{k}: {(r.get(k) or {}).get('description')}" for k in ("interstate", "primary", "secondary")
                       if isinstance(r.get(k), dict) and (r[k].get("group") or 0) >= 1
                       and "coverage" in str(r[k].get("description", "")).lower()]
                near = [{"lat": x["lat"], "lon": x["lon"]} for x in spots + areas]
                if bad and near:
                    counties[county] = {"desc": "; ".join(bad), "near": near}
    self.state["ice"] = {"spots": spots, "areas": areas,
                         "counties": [{"county": k, **v} for k, v in counties.items()]}
    return True


Conditions.ice = ice
