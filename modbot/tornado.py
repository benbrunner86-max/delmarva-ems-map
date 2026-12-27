"""Tornado Warnings in the live chat: which county, where the storm is, until when, and to take shelter.

Read straight from the National Weather Service every 15 seconds (10 during a warning), separately from the chat moderation, so a
quiet chat or a busy day never delays one. YouTube allows 200 characters a message, so each warning is
a few messages posted one after another.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from zoneinfo import ZoneInfo

from scanmap.conditions import COUNTY_FIPS, NWS_HEADERS
from scanmap.places import MAIN_TOWNS

URL = "https://api.weather.gov/alerts/active"
SHELTER = ("TAKE SHELTER IMMEDIATELY! Get to the lowest and innermost area of the building you are in. "
           "If you are in a mobile home, move to a more secure structure if it is safe.")
LIMIT = 200


async def active(http) -> list[dict]:
    """The Tornado Warnings in effect now for the covered counties."""
    r = await http.get(URL, params={"event": "Tornado Warning", "area": "MD,DE,VA", "status": "actual"}, headers=NWS_HEADERS)
    r.raise_for_status()
    out = []
    for f in r.json().get("features", []):
        p = f.get("properties") or {}
        same = (p.get("geocode") or {}).get("SAME") or []
        counties = sorted({COUNTY_FIPS[c] for c in same if c in COUNTY_FIPS})
        ends = p.get("ends") or p.get("expires")
        if p.get("event") != "Tornado Warning" or p.get("status") != "Actual" or p.get("messageType") == "Cancel" or _action(p) == "CAN" \
                or not counties or not ends:
            continue
        end = dt.datetime.fromisoformat(ends.replace("Z", "+00:00"))
        if end <= dt.datetime.now(dt.timezone.utc):
            continue
        out.append({"key": _key(p), "expiring": _action(p) == "EXP", "id": p.get("id"), "counties": counties, "ends": end,
                    "text": p.get("description") or "", "params": p.get("parameters") or {}})
    live = {w["key"] for w in out if not w["expiring"]}
    return [w for w in out if not w["expiring"] or w["key"] not in live]


def _action(p: dict) -> str:
    """NEW, CON (continued), EXT..., or CAN / EXP: 'the storm has weakened, the warning will be allowed to expire'."""
    for v in (p.get("parameters") or {}).get("VTEC") or []:
        m = re.match(r"/\w\.([A-Z]{3})\.[A-Z]{4}\.TO\.W\.", v)
        if m:
            return m.group(1)
    return ""


def _key(p: dict) -> str:
    """The warning's own number (office + number), the same through all its updates."""
    for v in (p.get("parameters") or {}).get("VTEC") or []:
        m = re.search(r"\.([A-Z]{4})\.TO\.W\.(\d{4})", v)
        if m:
            return f"{m.group(1)}.{m.group(2)}.{str(p.get('sent') or '')[:4]}"
    return str(p.get("id"))


def _clock(text: str) -> str:
    """'1215 AM EST' -> '12:15 AM'"""
    return re.sub(r"\b(\d{1,2})(\d{2}) ([AP]M)(?: E[SD]T)?\b", r"\1:\2 \3", text)


def _flat(text: str) -> str:
    return " ".join(text.replace("*", " ").split())


def _pieces(text: str) -> list[str]:
    """Cut into messages of at most 200 characters, between words."""
    out = []
    while len(text) > LIMIT:
        cut = text.rfind(" ", 0, LIMIT - 2)
        cut = cut if cut > 0 else LIMIT - 3
        out.append(text[:cut].rstrip(" ,") + "...")
        text = text[cut:].strip()
    return out + ([text] if text else [])


def messages(w: dict) -> list[str]:
    text = w["text"]
    places = [c.replace(" (DE)", ", DE") if "(DE)" in c else c for c in w["counties"]]
    where = f"{places[0].replace(', DE', '')} County" + (", DE" if places[0].endswith(", DE") else "") if len(places) == 1 \
        else "; ".join(places) + " Counties"
    end = w["ends"].astimezone(ZoneInfo("America/New_York"))
    threat = " ".join(w["params"].get("tornadoDamageThreat") or []).upper()
    title = "TORNADO EMERGENCY" if "CATASTROPHIC" in threat or "TORNADO EMERGENCY" in text.upper() else "TORNADO WARNING"
    head = f"{title}: {where}, in effect until {end:%-I:%M %p}."
    out = _pieces(head)
    paras = [_flat(x) for x in re.split(r"\n\s*\n", text)]
    # "At 1215 AM EST, a severe thunderstorm capable of producing a tornado was located over Fruitland, moving east..."
    spot = next((x for x in paras if re.match(r"At \d{3,4} [AP]M\b", x)), "")
    seen = " ".join(w["params"].get("tornadoDetection") or []).lower()
    if spot:
        out += _pieces(_clock(spot))
    elif seen:
        out.append("A tornado has been observed." if "observed" in seen else "Radar shows rotation that may be a tornado.")
    # the places in its path
    path = next((x for x in paras if re.match(r"(?:This|The)\b.*\b(?:storm|tornado|thunderstorm)\b.*\bwill (?:be near|remain)|"
                                              r"Locations impacted include|Other locations", x, re.I)), "")
    if path:
        out += _pieces(re.sub(r"\.\.\.\s*", ": ", _clock(path), count=1))[:2]
    return out + [SHELTER]


# ---------------------------------------------------------------- where the storm is between updates
_POINTS = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]


def _compass(deg: float) -> str:
    return _POINTS[round(deg % 360 / 45) % 8]


def motion(params: dict) -> dict | None:
    """The storm track the weather service sends with each warning, such as
    '2026-12-27T05:15:00-00:00...storm...264DEG...30KT...38.33,-75.62' (264 is where it comes FROM)."""
    for v in params.get("eventMotionDescription") or []:
        m = re.match(r"\s*(\S+?)\.\.\.\w+\.\.\.(\d+)DEG\.\.\.(\d+)KT\.\.\.(.+)", v)
        pts = [(float(a), float(b)) for a, b in re.findall(r"(-?\d+\.\d+),\s*(-?\d+\.\d+)", m.group(4))] if m else []
        if not pts:
            continue
        try:
            at = dt.datetime.fromisoformat(m.group(1).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        return {"at": at, "toward": (int(m.group(2)) + 180) % 360, "mph": int(m.group(3)) * 1.15078,
                "lat": sum(p[0] for p in pts) / len(pts), "lon": sum(p[1] for p in pts) / len(pts)}
    return None


def estimate(mo: dict, now: float) -> str:
    """One message: about where the storm should be now, if it kept the course and speed last reported.
    Empty when that report is too old to go by (20 minutes) or the storm is far from any town."""
    age = now - mo["at"]
    if not 0 <= age <= 20 * 60:
        return ""
    far, th = mo["mph"] * age / 3600, math.radians(mo["toward"])
    lat = mo["lat"] + far * math.cos(th) / 69.0
    lon = mo["lon"] + far * math.sin(th) / (69.17 * math.cos(math.radians(mo["lat"])))
    best = min((math.hypot((lat - la) * 69.0, (lon - lo) * 69.17 * math.cos(math.radians(la))), t, la, lo)
               for ts in MAIN_TOWNS.values() for t, (la, lo) in ts.items())
    miles, town, la, lo = best
    if miles > 15:
        return ""
    if miles < 1.5:
        where = f"near {town}"
    else:
        way = _compass(math.degrees(math.atan2((lon - lo) * math.cos(math.radians(la)), lat - la)))
        where = f"about {round(miles)} miles {way} of {town}"
    move = f"moving {_compass(mo['toward'])} at {round(mo['mph'] / 5) * 5} mph" if mo["mph"] >= 3 else "nearly stationary"
    clock = dt.datetime.fromtimestamp(now, ZoneInfo("America/New_York"))
    return f"TORNADO WARNING, estimated storm position at {clock:%-I:%M %p}: {where}, {move}. Take shelter now if you are in its path."


def over(counties: list[str]) -> str:
    names = ", ".join(c.replace(" (DE)", ", DE") for c in counties)
    return (f"The Tornado Warning for {names} is no longer in effect. "
            "Stay alert: other warnings may still be active.")[:LIMIT]
