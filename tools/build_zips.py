#!/usr/bin/env python3
"""Writes scanmap/zips.json: the center point of every Delmarva ZIP code, for placing power outages.

Source: the U.S. Census Bureau's ZIP Code Tabulation Area gazetteer (public domain). Run on the server
(the install script does it once): python3 tools/build_zips.py
"""
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

URLS = ["https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_zcta_national.zip",
        "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2023_Gazetteer/2023_Gaz_zcta_national.zip"]
# Maryland's Eastern Shore (216xx, 218xx, 219xx), Delaware (197xx-199xx), Virginia's Eastern Shore (233xx-234xx)
PREFIXES = ("216", "218", "219", "197", "198", "199", "233", "234")
BOX = (37.0, -76.5, 39.9, -74.9)       # Delmarva

out = Path(__file__).resolve().parent.parent / "scanmap" / "zips.json"
for url in URLS:
    try:
        raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DelmarvaEMSMap/1.0"}),
                                     timeout=60).read()
        break
    except Exception as e:
        print("  ", url, e)
else:
    sys.exit("Could not download the Census ZIP gazetteer.")
z = zipfile.ZipFile(io.BytesIO(raw))
text = z.read(z.namelist()[0]).decode("utf-8", "replace")
lines = text.splitlines()
head = [h.strip() for h in lines[0].split("\t")]
zi, la, lo = head.index("GEOID"), head.index("INTPTLAT"), head.index("INTPTLONG")
zips = {}
for ln in lines[1:]:
    p = [x.strip() for x in ln.split("\t")]
    if len(p) <= max(zi, la, lo) or not p[zi].startswith(PREFIXES):
        continue
    lat, lon = float(p[la]), float(p[lo])
    if BOX[0] <= lat <= BOX[2] and BOX[1] <= lon <= BOX[3]:
        zips[p[zi]] = [round(lat, 4), round(lon, 4)]
out.write_text(json.dumps(zips))
print(f"{len(zips)} Delmarva ZIP codes -> {out}")
