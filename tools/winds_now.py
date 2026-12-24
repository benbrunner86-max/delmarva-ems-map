"""Print the current winds and last-hour peak gusts the wind maps use. Optional: town names to filter.

    python tools/winds_now.py Easton Salisbury
"""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scanmap.winds import Winds
from datetime import datetime
from zoneinfo import ZoneInfo

DIRS = ['N','NE','E','SE','S','SW','W','NW']


async def main():
    want = [a.lower() for a in sys.argv[1:]]
    for w in await Winds().read():
        if want and not any(x in w["town"].lower() for x in want):
            continue
        d = DIRS[round(w["dir"] / 45) % 8] if w.get("dir") is not None else "-"
        t = datetime.fromisoformat(w["time"]).astimezone(ZoneInfo("America/New_York")).strftime("%-I:%M %p") if w.get("time") else ""
        print(f'{w["town"]:<16} {w["station"]:<8} {w["src"]:<5} wind {d}{w["mph"]} mph  peak gust {w["gust"] or "-"} mph  ({t})')

asyncio.run(main())
