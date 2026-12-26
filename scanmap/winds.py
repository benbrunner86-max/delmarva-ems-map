"""Reported winds and gusts for the wind maps, from official stations across Delmarva.

Two free public sources, no keys:
- National Weather Service stations (airport ASOS/AWOS and others), found by state through
  api.weather.gov and kept when they sit on the peninsula. The gust shown is the highest gust any
  report gave in the last hour (airports only list a gust in a report when it is gusting right then).
- NOAA Tides & Currents stations along the bays and the ocean (Lewes, Ocean City Inlet, Cambridge,
  Bishops Head, Kiptopeke, Wachapreague, Tolchester...), which measure wind every 6 minutes; the gust
  is the highest of the last hour.
"""
from __future__ import annotations

import json
import logging
import math
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .places import TOWNS

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
NWS_HEADERS = {"User-Agent": "DelmarvaEMSMap/1.0 (private incident dashboard)", "Accept": "application/geo+json"}
# NOAA Tides & Currents stations on or beside the peninsula (those without a wind sensor are skipped)
COOPS = ["8557380", "8570283", "8571892", "8571421", "8632200", "8631044", "8573364", "8573927",
         "8551762", "8551910", "8555889", "8537121", "8570280", "8635750", "8577330"]
MS_TO_MPH, KMH_TO_MPH = 2.23694, 0.621371
SPACING_KM = 10
# airports are named for the town they serve, not the nearest crossroads (KSBY sits by Parsonsburg)
AIRPORT_TOWN = {"KSBY": "Salisbury", "KESN": "Easton", "KDOV": "Dover AFB", "KGED": "Georgetown",
                "KOXB": "Ocean City", "KCGE": "Cambridge", "KW29": "Stevensville", "KWAL": "Wallops Island",
                "KMFV": "Melfa", "K33N": "Cheswold", "KEVY": "Middletown"}


def _counties():
    txt = (ROOT / "web" / "counties.js").read_text()
    data = json.loads(txt[txt.index("["): txt.rindex("]") + 1])
    return [c["r"] for c in data if c.get("c")]


def _in_ring(lat, lon, ring) -> bool:
    inside, j = False, len(ring) - 1
    for i in range(len(ring)):
        yi, xi = ring[i]
        yj, xj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


_RINGS = None


def on_delmarva(lat: float, lon: float) -> bool:
    """In a covered county, or within about 3 km of one (piers and inlets sit just offshore)."""
    global _RINGS
    if _RINGS is None:
        _RINGS = _counties()
    for dla, dlo in ((0, 0), (.03, 0), (-.03, 0), (0, .035), (0, -.035)):
        if any(_in_ring(lat + dla, lon + dlo, r) for rings in _RINGS for r in rings):
            return True
    return False


def _near_town(lat, lon, fallback):
    best = None
    for towns in TOWNS.values():
        for name, (la, lo) in towns.items():
            d = math.hypot((la - lat) * 111, (lo - lon) * 87)
            if best is None or d < best[0]:
                best = (d, name)
    return best[1] if best and best[0] < 12 else fallback


def _mph(q: dict | None) -> float | None:
    """An NWS speed value in mph, whatever unit the station reported it in."""
    if not q or q.get("value") is None:
        return None
    v, u = float(q["value"]), str(q.get("unitCode", "km_h-1"))
    if "m_s-1" in u:
        return v * MS_TO_MPH
    if u.endswith(":kn") or "knot" in u:
        return v * 1.15078
    return v * KMH_TO_MPH


def _age_s(ts: str) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds()
    except Exception:
        return 1e9


class Winds:
    def __init__(self):
        self.stations: list[dict] = []           # NWS stations on Delmarva
        self.found_at = 0.0

    CACHE = Path.home() / "wind_stations.json"

    async def _find_stations(self, c: httpx.AsyncClient):
        if self.stations and time.time() - self.found_at < 24 * 3600:
            return
        if not self.stations:
            try:                                 # last good list, so a slow NWS at startup doesn't blank the map
                self.stations = json.loads(self.CACHE.read_text())
            except Exception:
                pass
        out = []
        for st in ("MD", "DE", "VA"):
            url = f"https://api.weather.gov/stations?state={st}&limit=500"
            for _ in range(4):                       # follow pages
                r = await c.get(url, timeout=45)
                if r.status_code != 200:
                    break
                j = r.json()
                for f in j.get("features", []):
                    lon, lat = (f.get("geometry") or {}).get("coordinates", [None, None])[:2]
                    p = f.get("properties") or {}
                    if lat is not None and on_delmarva(lat, lon):
                        out.append({"id": p.get("stationIdentifier"), "name": p.get("name", ""), "lat": lat, "lon": lon})
                nxt = (j.get("pagination") or {}).get("next")
                if not nxt or not j.get("features"):
                    break
                url = nxt
        # keep the map readable: airports (K...) first, then others, at least ~10 km apart
        out.sort(key=lambda s: (not str(s["id"]).startswith("K"), s["id"]))
        thin = []
        for s in out:
            if not any(math.hypot((k["lat"] - s["lat"]) * 111, (k["lon"] - s["lon"]) * 87) < SPACING_KM for k in thin):
                thin.append(s)
        if thin:
            self.stations, self.found_at = thin, time.time()
            try:
                self.CACHE.write_text(json.dumps(thin))
            except Exception:
                pass
            log.info("wind stations: %d NWS stations on Delmarva, %d used (about %d km apart)", len(out), len(thin), SPACING_KM)

    async def _nws(self, c, s) -> dict | None:
        r = await c.get(f"https://api.weather.gov/stations/{s['id']}/observations", params={"limit": 8})
        if r.status_code != 200:
            return None
        obs = [f.get("properties") or {} for f in r.json().get("features", [])]
        obs = [o for o in obs if _age_s(o.get("timestamp") or "") < 2 * 3600]
        if not obs:
            return None
        now = obs[0]
        spd = _mph(now.get("windSpeed"))
        if spd is None:
            return None
        gusts = [_mph(o.get("windGust")) for o in obs if _age_s(o.get("timestamp") or "") < 3600]
        gusts = [g for g in gusts if g is not None]
        return {"town": AIRPORT_TOWN.get(s["id"]) or _near_town(s["lat"], s["lon"], s["name"]), "station": s["id"], "src": "NWS",
                "lat": s["lat"], "lon": s["lon"], "mph": round(spd),
                "gust": round(max(gusts)) if gusts else None,
                "dir": (now.get("windDirection") or {}).get("value"), "time": now.get("timestamp")}

    async def _coops(self, c, sid) -> dict | None:
        r = await c.get("https://api.tidesandcurrents.noaa.gov/api/prod/datagetter",
                        params={"product": "wind", "station": sid, "range": 1, "units": "metric",
                                "time_zone": "gmt", "format": "json", "application": "DelmarvaIncidentsNow"})
        if r.status_code != 200:
            return None
        j = r.json()
        meta, data = j.get("metadata") or {}, [d for d in j.get("data") or [] if d.get("s") not in (None, "")]
        if not meta or not data:
            return None
        lat, lon = float(meta["lat"]), float(meta["lon"])
        if not on_delmarva(lat, lon):
            return None
        last = data[-1]
        gusts = [float(d["g"]) for d in data if d.get("g") not in (None, "")]
        t = datetime.strptime(last["t"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).isoformat()
        return {"town": _near_town(lat, lon, meta.get("name", "")), "station": sid, "src": "NOAA",
                "lat": lat, "lon": lon, "mph": round(float(last["s"]) * MS_TO_MPH),
                "gust": round(max(gusts) * MS_TO_MPH) if gusts else None,
                "dir": float(last["d"]) if last.get("d") not in (None, "") else None, "time": t}

    async def read(self) -> list[dict]:
        out = []
        async with httpx.AsyncClient(timeout=15, headers=NWS_HEADERS) as c:
            try:
                await self._find_stations(c)
            except Exception as e:
                log.warning("wind station list failed: %s", e)
            for s in self.stations:
                try:
                    w = await self._nws(c, s)
                    if w:
                        out.append(w)
                except Exception as e:
                    log.debug("wind %s: %s", s["id"], e)
        async with httpx.AsyncClient(timeout=15, headers={"User-Agent": NWS_HEADERS["User-Agent"]}) as c:
            for sid in COOPS:
                try:
                    w = await self._coops(c, sid)
                    if w:
                        out.append(w)
                except Exception as e:
                    log.debug("wind coops %s: %s", sid, e)
        # drop broken sensors: sustained wind above its own gust, or far above every other station
        if out:
            sp = sorted(w["mph"] for w in out)
            med = sp[len(sp) // 2]
            bad = [w for w in out if (w["gust"] is not None and w["mph"] > w["gust"] + 5)
                   or w["mph"] > max(45, 2.5 * med + 15)]
            for w in bad:
                log.info("wind: ignoring %s %s (%s mph, gust %s, typical %s)", w["station"], w["town"], w["mph"], w["gust"], med)
            out = [w for w in out if w not in bad]
        # two stations within ~6 km: keep the one with a gust reading (or the stronger wind)
        out.sort(key=lambda w: (w["gust"] is None, -(w["gust"] or w["mph"])))
        kept = []
        for w in out:
            if not any(math.hypot((k["lat"] - w["lat"]) * 111, (k["lon"] - w["lon"]) * 87) < 6 for k in kept):
                kept.append(w)
        return kept
