"""Maryland public safety alerts (AMBER, Silver, Purple, Blue, Yellow) with every detail police release.

Where the details come from:
- National Weather Service: AMBER ("Child Abduction Emergency") and Blue Alerts sent over the
  Emergency Alert System, with their full text (read in conditions.py).
- CHART highway message signs (read in conditions.py).
- News coverage found with Google News searches (feeds offered for personal feed readers). The AI
  reader pulls out the person, description, last-seen place and time, vehicle, plate and who to
  call, and notices when an alert is canceled or the person is found.

An alert stays on the map until a newer report says it was canceled or the person was found, or
until no new report has mentioned it for 72 hours.
"""
from __future__ import annotations

import email.utils
import json
import logging
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus

import httpx

log = logging.getLogger(__name__)

KINDS = ("amber", "silver", "purple", "blue", "yellow", "ebony", "endangered")
SEARCHES = [f'"{k.title()} Alert" Maryland when:3d' for k in ("amber", "silver", "purple", "blue", "yellow")]
KEEP_HOURS = 72

SYSTEM = """You read a news item about a Maryland public safety alert (AMBER, Silver, Purple, Blue, Yellow).
Return JSON only:
{"is_alert": true if this item is about a specific AMBER/Silver/Purple/Blue/Yellow alert issued in Maryland,
 "kind": "amber" | "silver" | "purple" | "blue" | "yellow",
 "status": "active" | "canceled" | "found",
 "name": full name of the missing person (or the suspect, for Blue/Yellow) or "",
 "age": "" or number as text,
 "description": physical description and clothing in one short line, or "",
 "condition": medical or cognitive condition mentioned, or "",
 "last_seen": place last seen (town, road), or "",
 "last_seen_time": when last seen, as written, or "",
 "vehicle": year, color, make, model, or "",
 "plate": license plate with state, or "",
 "direction": direction of travel or possible destination, or "",
 "suspect": person they may be with (AMBER), with description, or "",
 "agency": police agency handling it, or "",
 "phone": number to call with information, or "",
 "county": Maryland county where last seen, or ""}
Use only facts written in the item. Never guess."""


def _gnews(q: str) -> str:
    return f"https://news.google.com/rss/search?q={quote_plus(q)}&hl=en-US&gl=US&ceid=US:en"


def compose(a: dict) -> str:
    """One crawl line holding every detail released."""
    who = a.get("name") or "Missing person"
    if a.get("age"):
        who += f", {a['age']}"
    bits = [who]
    if a.get("condition"):
        bits.append(a["condition"])
    seen = ", ".join(x for x in (a.get("last_seen"), a.get("last_seen_time")) if x)
    if seen:
        bits.append(f"last seen {seen}")
    if a.get("description"):
        bits.append(a["description"])
    car = ", ".join(x for x in (a.get("vehicle"), a.get("plate") and f"tag {a['plate']}") if x)
    if car:
        bits.append(f"vehicle: {car}")
    if a.get("direction"):
        bits.append(a["direction"])
    if a.get("suspect"):
        bits.append(f"may be with {a['suspect']}")
    call = "call 911" + (f" or {a['agency']}" if a.get("agency") else "") + (f" at {a['phone']}" if a.get("phone") else "")
    bits.append(f"If seen, {call}")
    def tidy(b: str) -> str:
        b = b.strip()
        return b if b.lower().endswith((".m.", "jr.", "sr.")) else b.rstrip(".")
    return " · ".join(tidy(b) for b in bits if b)


class StateAlerts:
    def __init__(self, extractor=None):
        self.extractor = extractor
        self.seen: set[str] = set()
        self.alerts: dict[str, dict] = {}          # key -> details

    def _key(self, a: dict) -> str:
        name = (a.get("name") or "").lower().strip()
        return f"{a.get('kind')}:{name or a.get('plate') or a.get('last_seen', '')}"

    async def poll(self):
        """Google News: catches new alerts and cancellations (headlines only)."""
        if not self.ready():
            return
        import re as _re
        items = []
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": "DelmarvaEMSMap/1.0 (RSS reader)"}) as c:
            for q in SEARCHES:
                try:
                    root = ET.fromstring((await c.get(_gnews(q))).content)
                except Exception as e:
                    log.warning("Alert search failed: %s", e)
                    continue
                for it in root.iter("item"):
                    link = (it.findtext("link") or "").strip()
                    if not link or link in self.seen:
                        continue
                    try:
                        ts = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
                    except Exception:
                        ts = time.time()
                    desc = " ".join(_re.sub(r"<[^>]+>", " ", it.findtext("description") or "").split())
                    items.append((ts, link, f"{(it.findtext('title') or '').strip()}. {desc}"[:1500]))
        for ts, link, text in sorted(items):                      # oldest first, so "found" wins
            self.seen.add(link)
            if time.time() - ts <= KEEP_HOURS * 3600:
                await self.ingest(text, ts)

    def ready(self) -> bool:
        return self.extractor is not None and bool(getattr(self.extractor, "client", None))

    async def ingest(self, text: str, ts: float | None = None):
        """Read one post or article (MCMUP/MSP posts carry the full alert text)."""
        if not self.ready():
            return
        ts = ts or time.time()
        try:
            raw = await self.extractor._ask(SYSTEM, text[:3000])
            a = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        except Exception as e:
            log.warning("Alert read failed: %s", e)
            return
        if not a.get("is_alert") or a.get("kind") not in KINDS:
            return
        key = self._key(a)
        match = next((k for k in self.alerts if k == key or (a.get("plate") and
                      self.alerts[k].get("plate") == a.get("plate"))), key)
        if a.get("status") in ("canceled", "found"):
            if self.alerts.pop(match, None):
                log.info("Alert cleared: %s", match)
            return
        old = self.alerts.get(match, {})
        merged = {**old, **{k: v for k, v in a.items() if v}}         # later reports fill in details
        merged["last_report"] = max(ts, old.get("last_report", 0))
        merged.setdefault("first_report", ts)
        self.alerts[match] = merged
        log.info("Alert: %s", match)

    def active(self) -> list[dict]:
        cutoff = time.time() - KEEP_HOURS * 3600
        for k in [k for k, a in self.alerts.items() if a["last_report"] < cutoff]:
            self.alerts.pop(k)
        return [{"kind": a["kind"], "title": f"{a['kind'].upper()} ALERT", "text": compose(a),
                 "name": a.get("name", ""), "plate": a.get("plate", ""), "ends": None,
                 "details": {k: v for k, v in a.items() if k not in ("is_alert", "status")}}
                for a in sorted(self.alerts.values(), key=lambda a: -a["last_report"])]
