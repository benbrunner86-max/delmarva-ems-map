"""What road a call is on and which cross streets it is between, from OpenStreetMap road data.

Uses the public Overpass API (light use: one lookup per call with a street-level location, cached,
at most one request every 2 seconds). Road data (c) OpenStreetMap contributors.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time

import httpx

log = logging.getLogger(__name__)

OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter"]   # public mirrors, tried in turn when one is busy
HEADERS = {"User-Agent": "DelmarvaIncidentsNow/1.0 (live incident map)"}
ROADS = "motorway|trunk|primary|secondary|tertiary|unclassified|residential|motorway_link|trunk_link|primary_link|secondary_link|living_street"

_ABBR = {"street": "st", "road": "rd", "avenue": "ave", "drive": "dr", "lane": "ln", "boulevard": "blvd",
         "highway": "hwy", "court": "ct", "place": "pl", "circle": "cir", "parkway": "pkwy", "terrace": "ter",
         "north": "n", "south": "s", "east": "e", "west": "w", "route": "rt", "saint": "st"}


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    s = re.sub(r"\b(md|de|va|us|sr|rt|route|state route|hwy)\s*(\d+)", r"#\2", s)
    return " ".join(_ABBR.get(w, w) for w in s.split())


def _label(tags: dict) -> str:
    name, ref = tags.get("name", ""), tags.get("ref", "")
    if name and ref and not any(ch.isdigit() for ch in name):
        return f"{name} ({ref.split(';')[0]})"
    return name or ref.split(";")[0]


def _xy(lat0, lat, lon):                     # metres on a local flat grid
    return (lon * 111320 * math.cos(math.radians(lat0)), lat * 110540)


class Streets:
    def __init__(self):
        self.cache: dict[str, dict] = {}
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def describe(self, lat: float, lon: float, hint: str = "") -> dict | None:
        """{road, between} for a point. between is 'between A and B', 'at A' or 'near A' (or '').
        None if no road-data server answered (try again later)."""
        key = f"{lat:.4f},{lon:.4f}|{_norm(hint)}"
        if key in self.cache:
            return self.cache[key]
        q = (f'[out:json][timeout:20];way(around:700,{lat},{lon})[highway~"^({ROADS})$"]'
             f'[~"^(name|ref)$"~"."];out body geom;')
        async with self._lock:
            wait = 2.0 - (time.time() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            ways = None
            async with httpx.AsyncClient(timeout=30, headers=HEADERS) as c:
                for url in OVERPASS:
                    try:
                        r = await c.post(url, data={"data": q})
                        if r.status_code == 200:
                            ways = [w for w in r.json().get("elements", [])
                                    if w.get("type") == "way" and w.get("geometry")]
                            break
                    except Exception as e:
                        log.debug("road data from %s failed: %s", url, e)
            self._last = time.time()
            if ways is None:
                log.warning("cross-street lookup failed: every road-data server was busy")
                return None
        out = self._work(lat, lon, hint, ways)
        self.cache[key] = out
        if len(self.cache) > 5000:
            self.cache.pop(next(iter(self.cache)))
        return out

    @staticmethod
    def _work(lat, lon, hint, ways) -> dict:
        if not ways:
            return {}
        P = _xy(lat, lat, lon)

        def seg_info(w):                      # nearest distance from the call to this way, and the direction there
            g = [_xy(lat, p["lat"], p["lon"]) for p in w["geometry"]]
            best = (1e18, (1.0, 0.0), P)
            for a, b in zip(g, g[1:]):
                dx, dy = b[0] - a[0], b[1] - a[1]
                L2 = dx * dx + dy * dy or 1e-9
                t = max(0.0, min(1.0, ((P[0] - a[0]) * dx + (P[1] - a[1]) * dy) / L2))
                q = (a[0] + t * dx, a[1] + t * dy)
                d = math.hypot(P[0] - q[0], P[1] - q[1])
                if d < best[0]:
                    n = math.sqrt(L2)
                    best = (d, (dx / n, dy / n), q)
            return best

        info = {id(w): seg_info(w) for w in ways}
        # the call's road: the one the dispatcher named, if it's here; otherwise the nearest one
        h = _norm(hint)
        named = [w for w in ways if h and (h in _norm(w["tags"].get("name", "")) or
                                           h in _norm(w["tags"].get("ref", "")) or
                                           _norm(w["tags"].get("name", "")) and _norm(w["tags"].get("name", "")) in h)]
        pool = [w for w in named if info[id(w)][0] < 400] or ways
        main = min(pool, key=lambda w: info[id(w)][0])
        if info[id(main)][0] > 250:
            return {}
        road = _label(main["tags"])
        mkey = (main["tags"].get("name") or main["tags"].get("ref"))
        same = [w for w in ways if (w["tags"].get("name") or w["tags"].get("ref")) == mkey]
        road_nodes = {}
        for w in same:
            for nid, p in zip(w.get("nodes", []), w["geometry"]):
                road_nodes[nid] = p
        _, direc, foot = info[id(main)]
        hits = {}                              # cross-street name -> (signed distance along the road, distance)
        for w in ways:
            nm = _label(w["tags"])
            k = w["tags"].get("name") or w["tags"].get("ref")
            if not nm or k == mkey or w["tags"].get("highway", "").endswith("_link"):
                continue
            for nid in w.get("nodes", []):
                if nid not in road_nodes:
                    continue
                p = road_nodes[nid]
                x, y = _xy(lat, p["lat"], p["lon"])
                along = (x - foot[0]) * direc[0] + (y - foot[1]) * direc[1]
                d = math.hypot(x - P[0], y - P[1])
                if nm not in hits or d < hits[nm][1]:
                    hits[nm] = (along, d)
        if not hits:
            return {"road": road, "between": ""}
        at = min(hits.items(), key=lambda kv: kv[1][1])
        if at[1][1] < 45:
            return {"road": road, "between": f"at {at[0]}"}
        ahead = [kv for kv in hits.items() if kv[1][0] > 0 and kv[1][1] < 1600]
        behind = [kv for kv in hits.items() if kv[1][0] <= 0 and kv[1][1] < 1600]
        a = min(ahead, key=lambda kv: kv[1][0]) if ahead else None
        b = max(behind, key=lambda kv: kv[1][0]) if behind else None
        if a and b and a[0] != b[0]:
            return {"road": road, "between": f"between {b[0]} and {a[0]}"}
        one = a or b
        return {"road": road, "between": f"near {one[0]}" if one else ""}
