#!/usr/bin/env python3
"""Shows what the chat bot would post for the latest real Tornado Warnings anywhere in the country. Posts nothing."""
import datetime as dt
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modbot import tornado as T  # noqa: E402

r = httpx.get("https://api.weather.gov/alerts", params={"event": "Tornado Warning", "limit": 40, "status": "actual"},
              headers=T.NWS_HEADERS, timeout=30)
rows = [f["properties"] for f in r.json().get("features", []) if f["properties"].get("messageType") != "Cancel" and T._action(f["properties"]) not in ("EXP", "CAN")]
bad = 0
for n, p in enumerate(rows):
    w = {"counties": [x.split(",")[0].strip() for x in p["areaDesc"].split(";")], "text": p.get("description") or "",
         "ends": dt.datetime.fromisoformat(p.get("ends") or p["expires"]), "params": p.get("parameters") or {}}
    m, mo = T.messages(w), T.motion(w["params"])
    ok = len(m) >= 3 and all(len(x) <= 200 for x in m) and m[-1] == T.SHELTER and mo and any(x.startswith("At ") for x in m)
    bad += not ok
    if n in (0, 7, 15) or not ok and bad < 3:
        print(f"[{p['messageType']}{'' if ok else ' CHECK'}]", *m[:-1], f"track: {mo and (mo['toward'], round(mo['mph']))}", sep="\n  ")
print(len(rows), "real warnings read;", bad, "need a look")
