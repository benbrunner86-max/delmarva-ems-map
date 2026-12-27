#!/usr/bin/env python3
"""Tries run-log pages by hand: robots.txt, status, how many calls are readable, and the newest one.
  python3 tools/check_logs.py https://www.hurlockvfc.org/incidents ..."""
import re
import sys
import time
import urllib.robotparser
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scanmap.feeds import parse_run_log, run_log_time   # noqa: E402

UA = "DelmarvaEMSMap/1.0 (private dashboard)"
with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
    for url in sys.argv[1:]:
        base = re.match(r"https?://[^/]+", url).group(0)
        try:
            rb = c.get(base + "/robots.txt")
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(rb.text.splitlines() if rb.status_code == 200 else [])
            if not rp.can_fetch(UA, url):
                print(f"{url}: robots.txt says no")
                continue
            time.sleep(1)
            r = c.get(url)
            recs = parse_run_log(r.text)
            ts = [t for t in map(run_log_time, recs) if t]
            links = sorted({m for m in re.findall(r'href="([^"]{1,90})"', r.text) if re.search(r"incident|run-?log|dispatch|calls", m, re.I)})[:4]
            print(f"{url}: {r.status_code}, {len(recs)} calls, newest {time.strftime('%Y-%m-%d', time.localtime(max(ts))) if ts else '-'}"
                  + (f", e.g. {recs[0]['nature'][:30]} / {recs[0]['address'][:30]}" if recs else f", links {links}"))
        except Exception as e:
            print(f"{url}: {type(e).__name__}")
        time.sleep(1)
