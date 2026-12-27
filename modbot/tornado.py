"""Tornado Warnings in the live chat: which county, where the storm is, until when, and to take shelter.

Read straight from the National Weather Service every 30 seconds, separately from the chat moderation, so a
quiet chat or a busy day never delays one. YouTube allows 200 characters a message, so each warning is
a few messages posted one after another.
"""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

from scanmap.conditions import COUNTY_FIPS, NWS_HEADERS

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
        if p.get("event") != "Tornado Warning" or p.get("status") != "Actual" or p.get("messageType") == "Cancel" \
                or not counties or not ends:
            continue
        end = dt.datetime.fromisoformat(ends.replace("Z", "+00:00"))
        if end <= dt.datetime.now(dt.timezone.utc):
            continue
        out.append({"key": _key(p), "id": p.get("id"), "counties": counties, "ends": end,
                    "text": p.get("description") or "", "params": p.get("parameters") or {}})
    return out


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
