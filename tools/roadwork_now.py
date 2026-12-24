"""Fetch road closures and work zones once and print what the map would get (for checking the feeds)."""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scanmap.conditions import Conditions


async def main():
    c = Conditions({}, publish=None)
    await c.roadwork()
    rows = c.state.get("roadwork") or []
    print("roadwork items:", len(rows), "closures:", sum(r.get("kind") == "closure" for r in rows),
          "work zones:", sum(r.get("kind") == "work" for r in rows))
    for r in rows[:5]:
        print(" -", r.get("kind"), "|", r.get("county"), "|", str(r.get("where"))[:70])

asyncio.run(main())
