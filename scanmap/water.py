"""Water main breaks and boil water advisories, shown as public safety alerts.

Read from what towns, water companies and local news publish as it happens: the town and county Alert Centers,
county alert mail and local news the map already reads, plus Ocean City, Salisbury, Sussex County and the State
of Delaware news feeds, and the live service-alert pages of Artesian Water and Tidewater Utilities.

Only notices naming a place on Delmarva count. One comes down when a newer notice says it was lifted or
repaired, when the water company takes it off its page, or on its own after 3 days (a break: 18 hours)."""
from __future__ import annotations

import asyncio
import datetime as dt
import email.utils
import html
import logging
import re
import time
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)

BOIL = re.compile(r"boil[- ](?:your |tap |the |all )?(?:drinking )?water|water[- ]boil|boil (?:advisory|notice|order)|do[- ]not[- ]drink|"
                  r"drinking[- ]water (?:advisory|warning|notice)", re.I)
MAIN = re.compile(r"water[- ]?(?:main|line)s? (?:break|broke|burst|leak|rupture|repair)|(?:broken|burst|ruptured|damaged|leaking) water[- ]?(?:main|line)|"
                  r"\bmain (?:break|burst)|water (?:service )?(?:outage|emergency)|(?:without|no) water\b|loss of water", re.I)
OVER = re.compile(r"\b(?:lifts?|lifted|rescinds?|rescinded|cancell?ed|no longer (?:in effect|needed|necessary|under)|(?:water is|now) safe to drink|"
                  r"all clear|service (?:has been |is |was )?(?:fully )?restored|(?:has|have) been (?:repaired|fixed|restored)|repairs? (?:are |is |were )?complete)", re.I)
NOT_YET = re.compile(r"\b(?:will|would|to|until|once|when|before|can|could|may|should|not|expected|expects?)\b[^.]{0,45}$", re.I)
NOT_NEWS = re.compile(r"how to boil|flushing|grant|funding|lawsuit|settlement|years? ago|last (?:year|month)|scheduled|planned|upcoming|"
                      r"replacement project|council|budget|rate (?:increase|hike)|infrastructure plan|anniversary|sewer main clean", re.I)
KEEP = {"boil": 72 * 3600, "main": 18 * 3600}
TITLE = {"boil": "BOIL WATER ADVISORY", "main": "WATER MAIN BREAK"}
ADVICE = {"boil": "Bring tap water to a full boil for at least one minute, then let it cool, before drinking, cooking, "
                  "making ice or brushing teeth. Follow your water provider's instructions.",
          "main": "Expect low pressure or no water nearby, and possible lane closures."}
FEEDS = [("Town of Ocean City", "https://oceancitymd.gov/oc/feed/"), ("City of Salisbury", "https://salisbury.md/feed"),
         ("State of Delaware", "https://news.delaware.gov/feed/"), ("Sussex County", "https://www.sussexcountyde.gov/rss.xml")]
# (company, page, where its current notices start, where they end): nothing old stays on these pages
PAGES = [("Artesian Water", "https://artesianwater.com/service-alerts/", r"Outages\s+and\s+A\s*lerts", r"Water Flushing and|Sewer Main|Holiday Schedule"),
         ("Tidewater Utilities", "https://www.middlesexwater.com/tidewater/", r"Service Alerts\s*⚠", r"Learn More|Read More|Flushing Information")]
TZ = ZoneInfo("America/New_York")


def place(text: str) -> tuple[str, str, float, float] | None:
    """(town, county, lat, lon) named in a notice; the town first named wins, else a county."""
    from .feeds import _ROAD_WORD
    from .places import TOWNS
    t = text.replace("’", "'")
    if re.search(r"\b(Baltimore|Anne Arundel|Howard|Harford|Frederick|Carroll|Montgomery|Prince George)", t):
        return None
    where = {n: (re.search(rf"\b{re.escape(n.replace(' (DE)', ''))}\s+(?:County|Co\.)", t, re.I) is not None) for n in TOWNS}
    if where["Kent"]:                                            # Kent County, Maryland or Delaware
        de = re.search(r"\b(Delaware|Del\.|DE|Dover)\b", t) is not None
        where["Kent"], where["Kent (DE)"] = not de, de
    found = []
    for county, towns in TOWNS.items():
        for town, at in towns.items():
            for m in re.finditer(rf"\b{re.escape(town)}\b", t):
                if town in ("Delaware", "Maryland") or _ROAD_WORD.match(t[m.end():].lstrip().lower()):
                    continue                                     # "Cambridge St" isn't Cambridge
                found.append((not where[county], m.start(), -len(town), town, county, *at))
                break
    if found:
        return min(found)[3:]
    for county, named in where.items():
        if named:
            pts = list(TOWNS[county].values())
            return "", county, sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    return None


def read(text: str) -> tuple[str, bool] | None:
    """('boil' or 'main', over?) for a notice about one of these, else None."""
    head = text[:900]
    kind = "boil" if BOIL.search(head) else "main" if MAIN.search(head) else None
    if not kind:
        return None
    over = any(not NOT_YET.search(head[:m.start()]) for m in OVER.finditer(head))
    if not over and NOT_NEWS.search(head[:220]):
        return None
    return kind, over


class Water:
    def __init__(self):
        self.items: dict[tuple, dict] = {}
        self.over: dict[tuple, float] = {}           # what was lifted, and when: an older story can't bring it back
        self.on_change = None

    def see(self, text: str, src: str, ts: float | None = None, county: str = "", live: str = "") -> bool:
        """One notice. live: the name of a water company's page that shows only what's in effect now."""
        got = read(text or "")
        if not got:
            return False
        kind, over = got
        ts = min(ts or time.time(), time.time())
        if time.time() - ts > KEEP[kind]:
            return False
        at = place(text)
        if not at and county:
            at = place(f"{county.replace(' (DE)', '')} County{' Delaware' if '(DE)' in county else ''}")
        if not at:
            return False
        town, cty, lat, lon = at
        key = (kind, town or cty)
        if over:
            for k in ([key, ("main", key[1])] if kind == "boil" else [key]):
                self.over[k] = max(ts, self.over.get(k, 0))
                if k in self.items and self.items[k]["at"] <= ts:
                    self.items.pop(k); log.info("water notice over: %s", k)
                    self._tell()
            return True
        if ts <= self.over.get(key, 0):
            return True
        old = self.items.get(key)
        if old:
            old["at"] = max(old["at"], ts); old["live"] = old["live"] or live
            return True
        self.items[key] = {"at": ts, "first": ts, "town": town, "county": cty, "lat": lat, "lon": lon, "src": src, "live": live,
                           "headline": headline(text)}
        log.info("water notice: %s (%s)", key, src)
        self._tell()
        return True

    def _tell(self):
        if self.on_change:
            self.on_change()

    def page(self, name: str, text: str):
        """A water company's page as it is now: notices no longer on it have ended."""
        now = set()
        for bit in re.split(r"(?<=[.!])\s{2,}|\n+", text):
            if self.see(bit, name, live=name):
                got, at = read(bit), place(bit)
                if got and at and not got[1]:
                    now.add((got[0], at[0] or at[1]))
        for k in [k for k, i in self.items.items() if i["live"] == name and k not in now]:
            self.items.pop(k); self._tell()

    def active(self) -> list[dict]:
        t = time.time()
        for k in [k for k, i in self.items.items() if t - i["at"] > KEEP[k[0]]]:
            self.items.pop(k)
        out = []
        for (kind, where), i in sorted(self.items.items(), key=lambda x: (x[0][0] != "boil", -x[1]["first"])):
            if kind == "main" and ("boil", where) in self.items:
                continue                                         # the advisory says it all
            county = i["county"].replace(" (DE)", "") + " County"
            when = dt.datetime.fromtimestamp(i["first"], TZ).strftime("%a %-I:%M %p")
            spot = f"{i['town']}, {county}" if i["town"] else county
            out.append({"kind": "water", "title": TITLE[kind], "ends": None, "lat": round(i["lat"], 4), "lon": round(i["lon"], 4),
                        "place": spot, "text": f"{spot}: {i['headline']}. {ADVICE[kind]} Reported by {i['src']}, {when}."})
        return out


def headline(text: str) -> str:
    """The notice's first line, short; house numbers left out."""
    t = re.sub(r"\s+", " ", text).strip()
    t = re.split(r"(?<=[a-z\d])(?<!\bSt)(?<!\bRt)(?<!\bAve)(?<!\bRd)[.!] ", t, maxsplit=1)[0]
    t = re.sub(r"\b\d{2,5} (?=[A-Z][a-z]+ (?:St|Street|Rd|Road|Ave|Avenue|Dr|Drive|Ln|Lane|Ct|Court|Way|Blvd)\b)", "", t)
    return (t if len(t) <= 130 else re.sub(r"\s+\S*$", "", t[:130]) + "…").rstrip(" .:")


WATER = Water()


def rss_items(xml: bytes):
    for item in ET.fromstring(xml).iter("item"):
        title = html.unescape((item.findtext("title") or "").strip())
        desc = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", item.findtext("description") or "")).split())[:600]
        try:
            d = email.utils.parsedate_to_datetime(item.findtext("pubDate") or "")
            ts = (d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp()
        except Exception:
            continue                                             # no date: can't tell if it's current
        yield title, desc, ts


async def poll(every: int = 300):
    """The town, county and state feeds and the water companies' pages, every 5 minutes."""
    while True:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": "DelmarvaIncidentsNow/1.0 (live incident map)"}) as c:
            for name, url in FEEDS:
                try:
                    r = await c.get(url)
                    r.raise_for_status()
                    for title, desc, ts in sorted(rss_items(r.content), key=lambda x: x[2]):
                        WATER.see(f"{title}. {desc}", name, ts, county="Sussex" if name == "Sussex County" else "")
                except Exception as e:
                    log.warning("water: %s: %s", name, type(e).__name__)
                await asyncio.sleep(2)
            for name, url, start, end in PAGES:
                try:
                    r = await c.get(url)
                    r.raise_for_status()
                    t = html.unescape(re.sub(r"(?s)<(script|style).*?</\1>", " ", r.text))
                    t = re.sub(r"[ \t]+", " ", re.sub(r"</(?:p|div|li|h\d)>|<br\s*/?>", "\n", t))
                    t = re.sub(r"<[^>]+>", " ", t)
                    m = re.search(start, t)
                    now = t[m.end():m.end() + 6000] if m else ""
                    if not m and "Tidewater" not in name:
                        log.warning("water: %s: page has changed", name)
                    WATER.page(name, re.split(end, now)[0])
                except Exception as e:                           # page down: keep what we have
                    log.warning("water: %s: %s", name, type(e).__name__)
                await asyncio.sleep(2)
        await asyncio.sleep(every)
