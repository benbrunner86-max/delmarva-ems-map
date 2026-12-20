"""Turns 'street + town + county' into map coordinates.

Uses OpenStreetMap's free Nominatim service, limited to the Delmarva area, and
falls back to the town center (then county center) if the street can't be found
or lands somewhere implausible.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time

import httpx

from .places import DELMARVA_BOUNDS, county_center, town_lookup

log = logging.getLogger(__name__)

NOMINATIM = "https://nominatim.openstreetmap.org/search"
HEADERS = {"User-Agent": "DelmarvaEMSMap/1.0 (private incident dashboard)"}


def miles_between(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(d))


def _clean_street(street: str) -> str:
    # "100 block of Goldsborough Street" -> "100 Goldsborough Street"
    s = re.sub(r"\bblock of\b", "", street or "", flags=re.I)
    s = re.sub(r"\b(north|south|east|west)bound\b", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" ,")


class Geocoder:
    def __init__(self):
        self.cache: dict[str, tuple] = {}
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def _nominatim(self, q: str):
        if q in self.cache:
            return self.cache[q]
        async with self._lock:                       # Nominatim allows 1 request/second
            wait = 1.1 - (time.time() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            b = DELMARVA_BOUNDS
            params = {"q": q, "format": "json", "limit": 1, "countrycodes": "us", "bounded": 1,
                      "viewbox": f"{b['west']},{b['north']},{b['east']},{b['south']}"}
            try:
                async with httpx.AsyncClient(timeout=10, headers=HEADERS) as c:
                    r = await c.get(NOMINATIM, params=params)
                self._last = time.time()
                data = r.json()
            except Exception as e:
                log.warning("Geocode failed for %r: %s", q, e)
                return None
        res = (float(data[0]["lat"]), float(data[0]["lon"])) if data else None
        self.cache[q] = res
        return res

    async def nearby(self, lat: float, lon: float) -> dict:
        """Nearest road and, if there is one right there, a named place (for crash pins)."""
        key = f"rev:{lat:.4f},{lon:.4f}"
        if key in self.cache:
            return self.cache[key]
        async with self._lock:
            wait = 1.1 - (time.time() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                async with httpx.AsyncClient(timeout=10, headers=HEADERS) as c:
                    r = await c.get("https://nominatim.openstreetmap.org/reverse",
                                    params={"lat": lat, "lon": lon, "format": "json", "zoom": 18,
                                            "addressdetails": 1, "namedetails": 1})
                self._last = time.time()
                data = r.json()
            except Exception as e:
                log.warning("Reverse geocode failed: %s", e)
                return {}
        addr = data.get("address", {}) if isinstance(data, dict) else {}
        name = (data.get("name") or "").strip() if isinstance(data, dict) else ""
        road = addr.get("road", "")
        biz_classes = ("shop", "amenity", "office", "tourism", "leisure", "craft", "healthcare", "club")
        out = {"road": road,
               "business": name if name and name != road and data.get("class") in biz_classes else "",
               "landmark": f"near {name}" if name and name != road and data.get("class") not in ("highway", "place", "boundary") else ""}
        self.cache[key] = out
        return out

    async def locate(self, street: str, town: str, county: str) -> dict:
        """Returns {lat, lon, precision: 'street'|'town'|'county', town, county}."""
        town_hit = town_lookup(town, county)
        if town_hit:
            town, county = town_hit[2], town_hit[3]
        anchor = town_hit[:2] if town_hit else county_center(county)

        street = _clean_street(street)
        if street:
            # intersections like "Route 50 at Route 13" -> "Route 50 & Route 13"
            q_street = re.sub(r"\s+(at|and|near)\s+", " & ", street, flags=re.I)
            for q in (f"{q_street}, {town}, Maryland" if town else None,
                      f"{q_street}, {county} County, Maryland"):
                if not q:
                    continue
                hit = await self._nominatim(q)
                if hit and (anchor is None or miles_between(hit, anchor) < 15):
                    return {"lat": hit[0], "lon": hit[1], "precision": "street",
                            "town": town, "county": county}
        if town_hit:
            return {"lat": town_hit[0], "lon": town_hit[1], "precision": "town",
                    "town": town, "county": county}
        if town:
            hit = await self._nominatim(f"{town}, {county} County, Maryland")
            if hit:
                return {"lat": hit[0], "lon": hit[1], "precision": "town", "town": town, "county": county}
        c = county_center(county)
        return {"lat": c[0], "lon": c[1], "precision": "county", "town": town or "", "county": county}
