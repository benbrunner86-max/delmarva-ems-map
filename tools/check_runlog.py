#!/usr/bin/env python3
"""Shows how the bot reads one fire company's run log: each call and the town/county it is put in.
Usage: python3 tools/check_runlog.py https://www.example.com/incidents [state]"""
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scanmap.feeds import parse_run_log, run_log_town   # noqa: E402

url = sys.argv[1]
state = sys.argv[2] if len(sys.argv) > 2 else ""
page = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "DelmarvaEMSMap/1.0"}).text
for r in parse_run_log(page)[:15]:
    where = (r["city"] or r["address"] or r["location"])[:45]
    print(f"{where:45} -> {run_log_town(r, '', state)}")
