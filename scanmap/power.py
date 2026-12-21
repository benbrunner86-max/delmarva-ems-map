"""Power outages on Maryland's Eastern Shore, by ZIP code, from the State of Maryland's open data.

The Maryland Department of Emergency Management collects outage counts from the utilities (Delmarva
Power, Choptank Electric, Easton Utilities, ...) every 15 minutes and publishes them on Maryland's open
data portal as "Power Outages - Zipcode" (opendata.maryland.gov, dataset nktk-ei6p). The counts are
customers (meters) without power, not people. The state feed has no restoration estimate or cause, so
the map shows how long each outage has been going on instead.
"""
import json
import logging
import time
from pathlib import Path

import httpx

from .feeds import Report, _Poller

log = logging.getLogger(__name__)

API = "https://opendata.maryland.gov/resource/nktk-ei6p.json"
SHORE_ZIPS = ("216", "218", "2190", "2191", "2192")     # Maryland's Eastern Shore (Cecil included)


class MarylandPowerFeed(_Poller):
    every = 15 * 60

    def __init__(self, min_customers: int = 20, every_minutes: int = 15):
        super().__init__()
        self.min = int(min_customers)
        self.every = max(int(every_minutes), 15) * 60
        self.open: dict[str, dict] = {}            # zip -> {"out": n, "since": ts}
        try:
            self.zips = json.loads(Path(__file__).with_name("zips.json").read_text())
        except Exception:
            self.zips = {}
            log.warning("Power outages: scanmap/zips.json missing (run tools/build_zips.py); outages not placed")

    async def fetch(self) -> list[Report]:
        if not self.zips:
            return []
        async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "DelmarvaEMSMap/1.0"}) as c:
            latest = (await c.get(API, params={"$select": "max(dt_stamp) AS t"})).json()
            stamp = (latest[0] if latest else {}).get("t")
            if not stamp:
                return []
            where = f"dt_stamp='{stamp}' AND (" + " OR ".join(f"starts_with(area, '{p}')" for p in SHORE_ZIPS) + ")"
            rows = (await c.get(API, params={"$where": where, "$limit": 1000})).json()
        now, out, seen = time.time(), [], {}
        for r in rows:
            z = str(r.get("area", "")).strip()[:5]
            try:
                n = int(float(r.get("outages") or 0))
            except ValueError:
                continue
            if n >= self.min and z in self.zips:
                seen[z] = n
        for z, n in seen.items():
            lat, lon = self.zips[z]
            prev = self.open.get(z)
            since = prev["since"] if prev else now
            if prev and prev["out"] == n:
                continue                                    # nothing new
            self.open[z] = {"out": n, "since": since}
            out.append(Report("Power", "Maryland outage data", f"{n:,} customers without power in ZIP {z}",
                              lat=lat, lon=lon, posted_at=since, key=f"power:{z}",
                              fields={"zip": z, "out": n, "before": prev["out"] if prev else 0}))
        for z in list(self.open):
            if z not in seen:                               # restored (or below the threshold)
                lat, lon = self.zips[z]
                out.append(Report("Power", "Maryland outage data", f"Power restored in ZIP {z}", lat=lat,
                                  lon=lon, key=f"power:{z}", closed=True, fields={"zip": z, "out": 0}))
                del self.open[z]
        # the full list of open outages, so the map also clears ones it kept from before a restart
        out.append(Report("Power", "Maryland outage data", "", key="power:all",
                          fields={"open": [f"power:{z}" for z in self.open]}))
        return out
