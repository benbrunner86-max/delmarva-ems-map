#!/usr/bin/env python3
"""Lists the fire-company run logs the map reads (county, state, town, name, url).  python3 tools/list_runlogs.py"""
import json
from pathlib import Path
p = Path(__file__).resolve().parent.parent / "scanmap" / "run_logs.json"
for r in sorted(json.loads(p.read_text()), key=lambda r: (r.get("county", ""), r.get("name", ""))):
    print(f"{r.get('county',''):14} {r.get('state',''):3} {r.get('town',''):18} {r.get('name','')[:34]:34} {r['url']}")
