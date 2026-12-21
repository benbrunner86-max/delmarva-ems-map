"""Open incidents and the rules for clearing them."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import itertools
import time
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
_ids = itertools.count(1)
_run = format(int(time.time()) % 1000000, "x")      # keeps ids unique across restarts
log = logging.getLogger(__name__)


def street_name(street: str) -> str:
    """'600 block of Race Street' -> 'Race Street'  (no house numbers on the map)."""
    s = re.sub(r"^\s*\d+[a-z]?\s*(block\s+of\s+)?", "", street or "", flags=re.I)
    return s.strip(" ,").title() if s.strip() else ""


def local_time(ts: float) -> str:
    return datetime.fromtimestamp(ts, EASTERN).strftime("%I:%M %p").lstrip("0")


@dataclass
class Incident:
    county: str
    town: str
    nature: str
    category: str
    details: str
    street: str
    lat: float
    lon: float
    precision: str
    first_called: float
    id: str = field(default_factory=lambda: f"inc{_run}-{next(_ids)}")
    last_heard: float = field(default_factory=time.time)
    phase: str = "active"            # active | under_control | traffic
    business: str = ""               # name of the business/office, when the address is one
    cross_streets: str = ""          # crashes
    landmark: str = ""               # crashes
    source: str = "radio"            # radio / CHART / Facebook / Nextdoor
    chart_key: str = ""              # linked CHART traffic event, if any
    reports: list = field(default_factory=list)   # "Also reported" entries
    forget: bool = False             # unconfirmed slowdown: dropped from the 24-hour list when it clears
    alarm: int | None = None         # fires only: 1st, 2nd, 3rd alarm...
    traffic_impact: bool = False
    traffic_note: str = ""
    clear_at: float | None = None
    transcripts: list = field(default_factory=list)

    def label(self) -> str:
        if self.phase == "traffic":
            what = self.nature.lower()
            return f"Possible traffic impact because of {('an ' if what[:1] in 'aeiou' else 'a ')}{what}"
        return self.nature

    def public(self) -> dict:
        return {
            "id": self.id, "county": self.county, "town": self.town,
            "nature": self.nature, "category": self.category, "details": self.details,
            "lat": self.lat, "lon": self.lon, "precision": self.precision,
            "first_called": self.first_called, "first_called_local": local_time(self.first_called),
            "phase": self.phase, "label": self.label(), "traffic_note": self.traffic_note,
            "clear_at": self.clear_at, "alarm": self.alarm,
            # fires show the street name; crashes show cross streets + landmark; medical shows neither
            "business": self.business, "source": self.source, "reports": self.reports[-4:],
            "street_name": street_name(self.street) if self.category == "fire" else "",
            "cross_streets": self.cross_streets if (self.category == "crash" or self.source == "CHART") else "",
            "landmark": self.landmark if self.category == "crash" else "",
        }


class IncidentBoard:
    def __init__(self, map_cfg: dict, on_change):
        self.cfg = map_cfg
        self.items: dict[str, Incident] = {}
        self.removed_keys: set[str] = set()
        self._notify = on_change     # async callback(snapshot, focus_id)
        # every incident of the last 24 hours, cleared ones included (kept across restarts)
        import os
        from pathlib import Path
        self.history_file = Path(os.environ.get("HISTORY_FILE") or Path.home() / "history.json")
        self.history: dict[str, dict] = {}
        try:
            self.history = json.loads(self.history_file.read_text())
            # news stories are no longer a source: drop calls that came only from news
            self.history = {k: r for k, r in self.history.items()
                            if r.get("source") not in ("News", "Google News") and
                            not str(r.get("source", "")).lower().startswith("news")}
            saved = self.history_file.stat().st_mtime
            for rec in self.history.values():       # calls still open when the bot last stopped
                if not rec.get("cleared_at"):
                    rec["cleared_at"], rec["status"] = saved, "Ended"
        except Exception:
            pass

    async def on_change(self, snapshot, focus=None):
        now = time.time()
        for inc in self.items.values():
            rec = self.history.get(inc.id, {})
            self.history[inc.id] = {**inc.public(), "cleared_at": None, "reports": inc.reports[-6:],
                                    "status": "Under control" if inc.phase == "under_control" else
                                    "Traffic impact" if inc.phase == "traffic" else "Active",
                                    "first_seen": rec.get("first_seen", now)}
        cutoff = now - 24 * 3600
        self.history = {k: v for k, v in self.history.items()
                        if (v.get("cleared_at") or now) >= cutoff or v.get("first_called", now) >= cutoff}
        self._save()
        await self._notify(self.last_24h(), focus=focus)

    def _cleared(self, inc_id: str):
        rec = self.history.get(inc_id)
        if rec and not rec.get("cleared_at"):
            rec["cleared_at"] = time.time()
            rec["status"] = "Cleared"

    def _save(self):
        try:
            tmp = self.history_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.history))
            tmp.replace(self.history_file)
        except Exception as e:
            log.warning("Could not save incident history: %s", e)

    def last_24h(self) -> list[dict]:
        cutoff = time.time() - 24 * 3600
        out = []
        for v in self.history.values():
            if v.get("first_called", 0) < cutoff and (v.get("cleared_at") or time.time()) < cutoff:
                continue
            row = dict(v)
            if v.get("cleared_at"):
                row["cleared_local"] = local_time(v["cleared_at"])
                row["phase"] = "cleared"
            out.append(row)
        return sorted(out, key=lambda d: -d.get("first_called", 0))

    def on_map(self) -> list[dict]:
        return [i.public() for i in self.items.values() if i.phase in ("active", "traffic")]

    async def attach(self, inc_id: str, rep, summary: str):
        inc = self.items.get(inc_id)
        if not inc:
            return
        inc.last_heard = time.time()
        if rep.source == "CHART":
            inc.chart_key = rep.key
            if rep.lanes:
                inc.traffic_note = rep.lanes
                inc.traffic_impact = True
            if rep.closed:
                await self.chart_closed(rep.key)
                return
        entry = {"source": rep.source, "author": rep.author if rep.official else "Neighbor post",
                 "text": summary or rep.text[:140], "url": rep.url, "official": rep.official,
                 "time": local_time(rep.posted_at)}
        if not any(e["text"] == entry["text"] for e in inc.reports):
            inc.reports.append(entry)
        await self.on_change(self.snapshot(), focus=None)

    def similar(self, county: str, town: str, category: str, ts: float, window: float = 1800):
        """An open incident that is probably the same event (same county + town + kind, close in time)."""
        for i in self.items.values():
            if i.phase == "active" and i.county == county and (i.town or "").lower() == (town or "").lower() \
                    and i.category == category and abs(i.first_called - ts) < window:
                return i
        return None

    def by_chart(self, key: str):
        return next((i for i in self.items.values() if i.chart_key == key), None)

    async def chart_closed(self, key: str):
        """CHART says the road event is over."""
        inc = self.by_chart(key)
        if not inc:
            return
        if inc.source == "Speeds" and not any(r.get("source") != "Speeds" for r in inc.reports):
            # a slowdown nothing else confirmed: off the map and out of the 24-hour list 2 minutes after
            # speeds recover, as if it never happened
            inc.phase = "under_control"
            inc.traffic_note = "Traffic moving again"
            inc.forget = True
            inc.clear_at = time.time() + self.cfg.get("clear_unconfirmed_slowdown", 120)
        elif inc.source in ("CHART", "TomTom", "Speeds") or inc.phase == "traffic":
            inc.phase = "under_control"
            inc.traffic_note = "Road reopened"
            inc.clear_at = min(inc.clear_at or 1e18, time.time() + self.cfg.get("clear_after_under_control", 30))
        else:
            inc.traffic_note = "Road reopened"
        await self.on_change(self.snapshot(), focus=None)

    def open_in(self, county: str) -> list[dict]:
        return [dict(i.public(), street=i.street) for i in self.items.values()
                if i.county == county and i.phase == "active"]

    async def remove(self, inc_id: str) -> bool:
        """Taken off by hand (right-click -> Remove): gone from the map and the 24-hour list, and the
        same road event (CHART / DelDOT / TomTom / sensor key) isn't put back while it stays open."""
        inc = self.items.pop(inc_id, None)
        rec = self.history.pop(inc_id, None)
        key = (inc.chart_key if inc else (rec or {}).get("chart_key")) or ""
        if key:
            self.removed_keys.add(key)
        if not inc and not rec:
            return False
        log.info("Removed by hand: %s", inc_id)
        await self.on_change(self.snapshot(), focus=None)
        return True

    async def add(self, inc: Incident, transcript: str):
        if inc.chart_key and inc.chart_key in self.removed_keys:
            return                                       # removed by hand earlier
        inc.transcripts.append(transcript)
        self.items[inc.id] = inc
        await self.on_change(self.snapshot(), focus=inc.id)

    async def update(self, inc_id: str, info: dict, transcript: str):
        inc = self.items.get(inc_id)
        if not inc:
            return
        inc.last_heard = time.time()
        inc.transcripts = (inc.transcripts + [transcript])[-5:]
        for k in ("nature", "details", "category", "cross_streets", "landmark", "business"):
            if info.get(k):
                setattr(inc, k, info[k])
        try:
            a = int(info.get("alarm") or 0)
        except (TypeError, ValueError):
            a = 0
        if a and a > (inc.alarm or 0):
            inc.alarm = a
        if info.get("traffic_impact"):
            inc.traffic_impact = True
            inc.traffic_note = info.get("traffic_note") or inc.traffic_note
        if info.get("status") == "under_control" and inc.phase == "active":
            if inc.traffic_impact:
                inc.phase = "traffic"
                inc.clear_at = time.time() + self.cfg.get("clear_after_traffic_impact", 180)
            else:
                inc.phase = "under_control"
                inc.clear_at = time.time() + self.cfg.get("clear_after_under_control", 30)
        await self.on_change(self.snapshot(), focus=None)

    def snapshot(self) -> list[dict]:
        return sorted((i.public() for i in self.items.values()), key=lambda d: d["first_called"])

    async def sweeper(self):
        """Removes incidents whose clear time has passed, and stale ones."""
        stale = self.cfg.get("stale_after_minutes", 90) * 60
        while True:
            now, changed = time.time(), False
            for inc in list(self.items.values()):
                # road-feed pins (CHART, TomTom, speed sensors) clear when their feed says so (12 h at most)
                limit = 12 * 3600 if inc.source in ("CHART", "TomTom", "Speeds") else stale
                if (inc.clear_at and now >= inc.clear_at) or (inc.phase == "active" and now - inc.last_heard > limit):
                    del self.items[inc.id]
                    if getattr(inc, "forget", False):
                        self.history.pop(inc.id, None)          # unconfirmed slowdown: not kept in the list
                        self._save()
                    else:
                        self._cleared(inc.id)
                    changed = True
            tick = getattr(self, "_tick", 0) + 1
            self._tick = tick
            if changed or tick % 300 == 0:          # every 5 minutes, so calls older than 24 h drop off
                await self.on_change(self.snapshot(), focus=None)
            await asyncio.sleep(1)
