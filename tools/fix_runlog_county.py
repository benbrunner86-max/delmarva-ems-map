"""Correct the county (and state) of one fire company in scanmap/run_logs.json.

Usage: python tools/fix_runlog_county.py <domain> <county> [state]
       python tools/fix_runlog_county.py <domain> remove      (drop a company that isn't on Delmarva)
Example: python tools/fix_runlog_county.py georgetown77.com Sussex DE
"""
import json
import sys
from pathlib import Path

path = Path(__file__).resolve().parent.parent / "scanmap" / "run_logs.json"
dom, county = sys.argv[1].lower(), sys.argv[2]
state = sys.argv[3] if len(sys.argv) > 3 else ""
rows = json.loads(path.read_text())
if county == "remove":
    keep = [r for r in rows if dom not in r.get("url", "").lower()]
    print(f"{dom}: removed {len(rows) - len(keep)}")
    path.write_text(json.dumps(keep, indent=1))
    sys.exit()
hits = 0
for r in rows:
    if dom in r.get("url", "").lower():
        r["county"] = county
        if state:
            r["state"] = state
        hits += 1
        print(f"{r['name']}: now {county}{' ' + state if state else ''}")
if hits:
    path.write_text(json.dumps(rows, indent=1))
else:
    print(f"{dom}: not in {path.name}")
