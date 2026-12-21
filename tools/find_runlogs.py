#!/usr/bin/env python3
"""Finds Delmarva fire companies that post a public "Live Run Log" and writes scanmap/run_logs.json.

Most volunteer fire companies on the peninsula use the same website builder (Chief Web Design), whose
"Live Run Log" page lists each call's time, nature, town and address. This script starts from a few of
those sites, follows their "Links" pages to the other fire companies, and keeps each site that:
  - allows robots to read its run-log page (robots.txt),
  - has a run log the bot can read, with calls in the last 30 days,
  - is mostly in one of the 14 Delmarva counties (the county most of its calls are in).
It reads each site slowly (one page a second). Run it on the server:  python3 tools/find_runlogs.py
"""
import collections
import json
import re
import sys
import time
import urllib.robotparser
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scanmap.feeds import parse_run_log, run_log_state, run_log_time, run_log_town   # noqa: E402
from scanmap.places import COUNTIES                                   # noqa: E402

UA = "DelmarvaEMSMap/1.0 (private dashboard)"
SEEDS = [
    "https://www.stmichaelsfd.org", "https://www.selbyville88.com", "https://www.gumborovfc.com",
    "https://www.irvfc.com", "https://www.blades71.com", "https://www.feltonfirecompany.org",
    "https://www.southbowers57.com", "https://www.ofc424.com", "https://www.ppvfc.org",
    "https://www.wmvfc.com", "https://www.rehobothbeachfire.com", "https://www.ht20fc.com",
    "https://www.minquas23.com", "https://www.memorialfire89.com", "https://www.christianafc.org",
    "https://www.delmar74fire.com",
]
LINK_PAGES = ("/links", "/links.cfm", "/Links")
SKIP = re.compile(r"facebook|twitter|instagram|youtube|google|broadcastify|weather|\.gov\b|\.mil\b|"
                  r"wikipedia|chiefweb|paypal|amazon|apple|microsoft|linkedin|tiktok|x\.com", re.I)


def site_of(url):
    m = re.match(r"https?://(?:www\.)?([^/:]+)", url.strip())
    return m.group(1).lower() if m else None


def main():
    c = httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": UA})

    def get(url):
        time.sleep(1)
        try:
            r = c.get(url)
            return r.text if r.status_code == 200 else None
        except httpx.HTTPError:
            return None

    todo = collections.deque(site_of(u) for u in SEEDS)
    seeds = set(todo)
    seen, kept = set(), []
    while todo and len(seen) < 300:
        dom = todo.popleft()
        if not dom or dom in seen:
            continue
        seen.add(dom)
        base = f"https://www.{dom}" if dom.count(".") == 1 else f"https://{dom}"
        rp = urllib.robotparser.RobotFileParser()
        robots = get(base + "/robots.txt")
        rp.parse((robots or "").splitlines())
        page, url, ok = None, None, False
        for path in ("/incidents", "/Incidents"):
            if robots is not None and not rp.can_fetch(UA, base + path):
                print(f"  {dom}: robots.txt says no")
                break
            page = get(base + path)
            if page and _RL_HINT.search(page):
                url = base + path
                break
            page = None
        if page:
            recs = parse_run_log(page)
            now = time.time()
            times = [t for t in (run_log_time(r) for r in recs) if t]
            states = collections.Counter(x for x in (run_log_state(r) for r in recs) if x)
            state = states.most_common(1)[0][0] if states else ""
            county = ""
            for _ in range(2):                  # second pass: ties go to the county most calls are in
                counties = collections.Counter(run_log_town(r, county, state)[1] for r in recs)
                counties.pop("", None)
                county = counties.most_common(1)[0][0] if counties else ""
            towns = collections.Counter(t for t, c in (run_log_town(r, county, state) for r in recs) if t and c == county)
            town = towns.most_common(1)[0][0] if towns else ""
            newest = max(times) if times else 0
            title = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
            name = re.split(r"\s+[-|–]\s+", " ".join(title.group(1).split()))[0] if title else dom
            if name.lower().startswith("live run log") and title:
                parts = re.split(r"\s+[-|–]\s+", " ".join(title.group(1).split()))
                name = parts[1] if len(parts) > 1 else dom
            ok = len(recs) >= 3 and county in COUNTIES and now - newest < 30 * 86400
            print(f"  {dom}: {len(recs)} calls, {state or '?'}, {town or '?'}, county {county or '?'}, newest "
                  f"{time.strftime('%m/%d', time.localtime(newest)) if newest else '-'}{'  KEPT' if ok else ''}")
            if ok:
                kept.append({"name": name[:60], "url": url, "county": county, "state": state, "town": town})
        # follow the links page of a seed or a Delmarva fire company to other fire companies
        for lp in (LINK_PAGES if dom in seeds or ok else ()):
            links = get(base + lp)
            if links and len(links) > 2000:
                for href in re.findall(r'href="(https?://[^"]+)"', links):
                    d = site_of(href)
                    if d and d not in seen and not SKIP.search(d):
                        todo.append(d)
                break
    out = Path(__file__).resolve().parent.parent / "scanmap" / "run_logs.json"
    out.write_text(json.dumps(kept, indent=1))
    print(f"{len(kept)} fire-company run logs kept -> {out}")


_RL_HINT = re.compile(r"Nature\s*:", re.I)

if __name__ == "__main__":
    main()
