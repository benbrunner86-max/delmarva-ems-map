#!/usr/bin/env python3
"""Shows how calls in one town are saved and listed (county, pin).  python3 tools/check_town.py Milton"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scanmap.places import fix_county, town_counties
town = sys.argv[1] if len(sys.argv) > 1 else "Milton"
print("counties with", town, "->", town_counties(town), "| Dorchester fixed to", fix_county(town, "Dorchester"))
h = json.loads(Path("/var/lib/delmarva/history.json").read_text())
for k, v in h.items():
    if (v.get("town") or "").lower() == town.lower():
        print(k, v.get("county"), v.get("source"), v.get("first_called_local"), v.get("nature"), v.get("lat"), "cleared" if v.get("cleared_at") else "open")
