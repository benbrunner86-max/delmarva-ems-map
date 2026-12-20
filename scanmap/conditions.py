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
import logging
import time

import httpx

from .places import TOWNS

log = logging.getLogger(__name__)
NWS_HEADERS = {"User-Agent": "DelmarvaEMSMap/1.0 (private incident dashboard)",
               "Accept": "application/geo+json"}

# NWS county codes (SAME/FIPS) for the covered counties
COUNTY_FIPS = {"024011": "Caroline", "024019": "Dorchester", "024029": "Kent", "024035": "Queen Anne's",
               "024039": "Somerset", "024041": "Talbot", "024045": "Wicomico"}

CRAWL_TOWNS = {
    "Talbot": ["Easton", "St. Michaels"], "Queen Anne's": ["Centreville", "Stevensville"],
    "Caroline": ["Denton", "Federalsburg"], "Kent": ["Chestertown", "Rock Hall"],
    "Dorchester": ["Cambridge", "Hurlock"], "Wicomico": ["Salisbury", "Delmar"],
    "Somerset": ["Princess Anne", "Crisfield"],
}


PUBLIC_EVENTS = {"Child Abduction Emergency": "amber", "Blue Alert": "blue"}


def _clean(t: str) -> str:
    return " ".join((t or "").split())[:600]


def speed_level(mph) -> str:
    if mph is None:
        return "unknown"
    return "red" if mph < 30 else "yellow" if mph < 50 else "green"


class Conditions:
    def __init__(self, cfg: dict, publish):
        self.cfg = cfg or {}
        self.publish = publish          # async callback(dict)
        self.state = {"speeds": [], "temps": [], "alerts": [], "public_alerts": [],
                      "ice": {"spots": [], "counties": []}, "updated": None}
        self._nws_public: list[dict] = []
        self._sign_public: list[dict] = []
        self.zone_cache: dict[str, dict] = {}

    async def run(self):
        await asyncio.gather(self._loop(self.speeds, 60), self._loop(self.temps, 600),
                             self._loop(self.alerts, 60), self._loop(self.signs, 60),
                             self._loop(self.ice, 120))

    async def _loop(self, fn, every):
        while True:
            try:
                if await fn():
                    self.state["updated"] = time.time()
                    await self.publish(self.state)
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
            out.append({"lat": float(lat), "lon": float(lon), "mph": round(mph),
                        "level": speed_level(mph), "desc": str(low.get("description") or low.get("name") or "")})
        self.state["speeds"] = out
        return True

    # --------------------------------------------------------------- temps
    async def temps(self) -> bool:
        pts = [(c, t, *TOWNS[c][t]) for c, towns in CRAWL_TOWNS.items() for t in towns]
        params = {"latitude": ",".join(str(p[2]) for p in pts), "longitude": ",".join(str(p[3]) for p in pts),
                  "current": "temperature_2m", "temperature_unit": "fahrenheit"}
        async with httpx.AsyncClient(timeout=20) as c:
            data = (await c.get("https://api.open-meteo.com/v1/forecast", params=params)).json()
        data = data if isinstance(data, list) else [data]
        self.state["temps"] = [{"town": p[1], "county": p[0], "f": round(d["current"]["temperature_2m"])}
                               for p, d in zip(pts, data) if d.get("current")]
        return True

    # -------------------------------------------------------------- alerts
    async def _zone_shape(self, c: httpx.AsyncClient, url: str):
        if url not in self.zone_cache:
            r = await c.get(url)
            self.zone_cache[url] = r.json().get("geometry") if r.status_code == 200 else None
        return self.zone_cache[url]

    async def alerts(self) -> bool:
        async with httpx.AsyncClient(timeout=20, headers=NWS_HEADERS) as c:
            data = (await c.get("https://api.weather.gov/alerts/active", params={"area": "MD"})).json()
            out, public = [], []
            for f in data.get("features", []):
                p = f.get("properties", {})
                event = p.get("event", "")
                pa = PUBLIC_EVENTS.get(event)
                if pa:                                       # statewide: AMBER / Blue Alerts
                    public.append({"kind": pa, "title": f"{pa.upper()} ALERT",
                                   "text": _clean(p.get("description") or p.get("headline") or ""),
                                   "ends": p.get("ends") or p.get("expires")})
                    continue
                kind = "warning" if "Warning" in event else "watch" if "Watch" in event else None
                if not kind:
                    continue                                   # advisories/statements skipped
                fips = set((p.get("geocode") or {}).get("SAME") or [])
                counties = sorted({COUNTY_FIPS[x] for x in fips if x in COUNTY_FIPS})
                if not counties:
                    continue
                shapes = [f["geometry"]] if f.get("geometry") else []
                if not shapes:                                 # watches: use county/zone outlines
                    for z in p.get("affectedZones", [])[:12]:
                        if "/county/" in z or "/forecast/" in z:
                            g = await self._zone_shape(c, z)
                            if g:
                                shapes.append(g)
                out.append({"id": p.get("id"), "event": event, "kind": kind, "counties": counties,
                            "headline": p.get("headline", ""), "ends": p.get("ends") or p.get("expires"),
                            "shapes": shapes})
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
            for kind in ("AMBER", "SILVER", "BLUE", "PURPLE", "YELLOW"):
                if f"{kind} ALERT" in up:
                    found.setdefault((kind, up), {"kind": kind.lower(), "title": f"{kind} ALERT",
                                                  "text": text, "ends": None})
        self._sign_public = list(found.values())
        self._merge_public()
        return True

    def _merge_public(self):
        seen, out = set(), []
        for a in self._nws_public + self._sign_public:
            k = (a["kind"], a["text"][:60].upper())
            if k not in seen:
                seen.add(k)
                out.append(a)
        self.state["public_alerts"] = out


def _deg(v):
    """'34F' -> 34.0 ; '30F to 34F' -> 30.0 (lowest) ; '' -> None"""
    import re as _re
    nums = [float(x) for x in _re.findall(r"-?\d+(?:\.\d+)?", str(v or ""))]
    return min(nums) if nums else None


async def ice(self) -> bool:
    """Blue 'ice reported' overlay. Shown only when something actually reports bad roads:
    - a road weather station with pavement at/below freezing AND precipitation falling, or
      frost forming (dew point at/above the pavement temperature)
    - a maintenance shop reporting snow/ice coverage on roads in its county
    - a CHART traffic event describing ice."""
    spots, counties = [], {}
    b = (37.85, 39.85, -76.5, -75.0)
    async with httpx.AsyncClient(timeout=20) as c:
        if self.cfg.get("road_weather_url"):
            rows = (await c.get(self.cfg["road_weather_url"])).json().get("data") or []
            for r in rows:
                lat, lon = r.get("lat"), r.get("lon")
                if lat is None or not (b[0] <= lat <= b[1] and b[2] <= lon <= b[3]):
                    continue
                pave, dew = _deg(r.get("pavementTemp")), _deg(r.get("dewPoint"))
                precip = str(r.get("precipitationType") or "").strip()
                falling = precip and precip.lower() not in ("none", "n/a", "unknown")
                if pave is not None and pave <= 32 and (falling or (dew is not None and dew >= pave)):
                    spots.append({"lat": lat, "lon": lon,
                                  "desc": f"{r.get('description', '')}: pavement {int(pave)}°F" +
                                          (f", {precip.lower()}" if falling else ", frost likely")})
        if self.cfg.get("road_conditions_url"):
            rows = (await c.get(self.cfg["road_conditions_url"])).json().get("data") or []
            for r in rows:
                county = str(r.get("county") or "").replace(" County", "")
                if county not in COUNTY_FIPS.values():
                    continue
                bad = [f"{k}: {(r.get(k) or {}).get('description')}" for k in ("interstate", "primary", "secondary")
                       if isinstance(r.get(k), dict) and (r[k].get("group") or 0) >= 1
                       and "coverage" in str(r[k].get("description", "")).lower()]
                if bad:
                    counties[county] = "; ".join(bad)
    self.state["ice"] = {"spots": spots, "counties": [{"county": k, "desc": v} for k, v in counties.items()]}
    return True


Conditions.ice = ice
