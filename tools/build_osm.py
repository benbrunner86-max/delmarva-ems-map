"""Build the map's full road network and town list for the whole Delmarva peninsula from OpenStreetMap.

Run on the map server (it needs internet access to the Overpass API):

    python3 tools/build_osm.py

Writes:
  web/roads-full.js          every interstate, US route, state route and main local road
  web/places-full.js         every city, town, village and hamlet
  scanmap/places_osm.json    the same towns by county, so the bot can place calls in them

Map data © OpenStreetMap contributors (ODbL). Run it again now and then to pick up changes.
"""
from __future__ import annotations

import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BBOX = (37.00, -76.45, 39.86, -74.98)          # south, west, north, east
SERVERS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
CLASS = {"motorway": 0, "trunk": 0, "primary": 1, "secondary": 2, "tertiary": 3}
PLACE_RANK = {"city": 3, "town": 2, "village": 1, "hamlet": 0}


def overpass(q: str) -> dict:
    data = urllib.parse.urlencode({"data": q}).encode()
    last = None
    for url in SERVERS:
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=data, headers={"User-Agent": "DelmarvaIncidentsNow/1.0 (map build)"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    return json.loads(r.read())
            except Exception as e:                      # busy server: wait and try again
                last = e
                print(f"  {url}: {e}; retrying", file=sys.stderr)
                time.sleep(20 * (attempt + 1))
    raise SystemExit(f"Overpass failed: {last}")


def counties() -> list[tuple[str, list]]:
    """County outlines from web/counties.js: [(name, rings)]."""
    txt = (ROOT / "web" / "counties.js").read_text()
    data = json.loads(txt[txt.index("["): txt.rindex("]") + 1])
    return [(c["n"], c["r"]) for c in data]


def in_ring(lat, lon, ring) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        yi, xi = ring[i]
        yj, xj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def county_of(lat, lon, cs) -> str | None:
    for name, rings in cs:
        if any(in_ring(lat, lon, r) for r in rings):
            return name
    return None


def simplify(pts, tol_m=25.0):
    """Douglas-Peucker in meters."""
    if len(pts) < 3:
        return pts
    k = math.cos(math.radians(38.5))

    def dist(p, a, b):
        ax, ay, bx, by, px, py = a[1] * k, a[0], b[1] * k, b[0], p[1] * k, p[0]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        t = 0 if L2 == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L2))
        return math.hypot(ax + t * dx - px, ay + t * dy - py) * 111320

    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        best, idx = 0.0, None
        for m in range(i + 1, j):
            d = dist(pts[m], pts[i], pts[j])
            if d > best:
                best, idx = d, m
        if idx is not None and best > tol_m:
            keep[idx] = True
            stack += [(i, idx), (idx, j)]
    return [p for p, kk in zip(pts, keep) if kk]


def main():
    cs = counties()
    s, w, n, e = BBOX
    print("Downloading roads…")
    roads = overpass(f'[out:json][timeout:280];way["highway"~"^(motorway|trunk|primary|secondary|tertiary)$"]'
                     f'({s},{w},{n},{e});out tags geom;')
    out, kept_pts = [], 0
    for el in roads.get("elements", []):
        g = el.get("geometry") or []
        if len(g) < 2:
            continue
        t = el.get("tags", {})
        pts = [(round(p["lat"], 5), round(p["lon"], 5)) for p in g]
        # keep roads with any point on the peninsula (the bridges and tunnels to it included)
        if not any(county_of(la, lo, cs) for la, lo in pts[:: max(1, len(pts) // 6)] + [pts[-1]]):
            continue
        k = CLASS[t.get("highway")]
        pts = simplify(pts, 15 if k <= 1 else 25)
        kept_pts += len(pts)
        out.append([k, t.get("ref", ""), t.get("name", ""), [list(p) for p in pts]])
    (ROOT / "web" / "roads-full.js").write_text(
        "// Roads of the Delmarva peninsula. Map data © OpenStreetMap contributors (ODbL).\n"
        "const ROADS_FULL=" + json.dumps(out, separators=(",", ":")) + ";\n")
    print(f"  {len(out)} roads, {kept_pts} points")

    print("Downloading towns…")
    places = overpass(f'[out:json][timeout:120];node["place"~"^(city|town|village|hamlet)$"]({s},{w},{n},{e});out;')
    labels, by_county = [], {}
    for el in places.get("elements", []):
        t = el.get("tags", {})
        name = t.get("name")
        if not name:
            continue
        la, lo = round(el["lat"], 4), round(el["lon"], 4)
        c = county_of(la, lo, cs)
        if not c:
            continue
        labels.append([name, la, lo, PLACE_RANK.get(t.get("place"), 0), c])
        by_county.setdefault(c, {})[name] = [la, lo]
    labels.sort(key=lambda x: -x[3])
    (ROOT / "web" / "places-full.js").write_text(
        "// Towns of the Delmarva peninsula. Map data © OpenStreetMap contributors (ODbL).\n"
        "const PLACES_FULL=" + json.dumps(labels, separators=(",", ":")) + ";\n")
    (ROOT / "scanmap" / "places_osm.json").write_text(json.dumps(by_county, indent=0))
    print(f"  {len(labels)} places in {len(by_county)} counties")


if __name__ == "__main__":
    main()
