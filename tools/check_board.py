#!/usr/bin/env python3
"""Lists one town's rows as the board would show them (runs the board's own last_24h).
   sudo python3 tools/check_board.py Milton  (run from /opt/delmarva-ems-map)"""
import asyncio, os, sys
from pathlib import Path
sys.path.insert(0, os.getcwd())
os.environ.setdefault("HISTORY_FILE", "/var/lib/delmarva/history.json")
import scanmap.incidents as m
print("module:", m.__file__)
async def noop(*a, **k): pass
b = m.IncidentBoard({}, noop)
b.history_file = Path("/nonexistent/x.json")        # never write
town = sys.argv[1] if len(sys.argv) > 1 else "Milton"
for r in b.last_24h():
    if (r.get("town") or "").lower() == town.lower():
        print(r.get("first_called_local"), r.get("nature"), repr(r.get("town")), r.get("county"), r.get("precision"), r.get("lat"))
