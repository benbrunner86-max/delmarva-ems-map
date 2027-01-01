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

from .places import in_coverage as _covered

EASTERN = ZoneInfo("America/New_York")
_ids = itertools.count(1)
_run = format(int(time.time()) % 1000000, "x")      # keeps ids unique across restarts
log = logging.getLogger(__name__)


# dispatch shorthand spelled out for viewers (run logs list fire dispatches as "EFD")
_SPELL_OUT = [(re.compile(r"\bEFD\b", re.I), "Fire Dispatch")]


# public safety notices: "avoid the area", police activity, shelter in place, evacuations, flooding
_SAFETY = re.compile(r"avoid the (?:area|vicinity|road|roadway|intersection)|police activity|heavy police presence"
                     r"|shelter[- ]in[- ]place|evacuat|(?:flood|flooding|high water)\b.{0,40}\b(?:closed|avoid|impassable)"
                     r"|(?:closed|impassable)\b.{0,30}\b(?:flood|flooding|high water)|public safety (?:alert|notice)", re.I)


def is_safety_notice(*texts: str) -> bool:
    return bool(_SAFETY.search(" ".join(t or "" for t in texts)))


# where a fire company's website takes over from the call: its menu, footer, page numbers, radio player.
# The last call on a run-log page can run into these.
_SITE = re.compile(r"\s*(?:\bMembers?\s+(?:Links|Only|Login)\b|\bLinks\s+Backstage\b|\bBackstage\b|\bDEMRS\b|\bE-?mail\s+Follow\b"
                   r"|\b(?:Follow|Like|Find|Visit) us on\b|\bP\.?\s?O\.? Box\b|©|\bCopyright\b|\bAll rights reserved\b|\bPowered by\b"
                   r"|\bWeb ?site (?:by|design)|\bPrivacy Policy\b|\bSite ?map\b|\bL ?ive D ?ispatch\b|\bListen to live\b|\bLive fireground\b).*$", re.I | re.S)
_PAGES = re.compile(r"(?:^|\s+)1 2 3 4(?: \d{1,2})*(?=,|\s*$)")      # "1 2 3 4 5 6": links to more pages of the log


def trim_site(text: str) -> str:
    return _PAGES.sub("", _SITE.sub("", text or "")).rstrip(" ,|·:-")


# calls a family shouldn't learn about from a public map: shown as "Medical Emergency", with no dispatch level.
# The whole phrase goes ("Bravo Obvious Death" in "Bravo Obvious Death, Main St, Dover"), the place stays.
_PRIVATE = re.compile(r"[^,:·|]*\b(?:deaths?|deceased|d\.?o\.?a|dead (?:body|person|on arrival)|body found|miscarriages?|still ?birth|pregnan\w*"
                      r"|child ?birth|suicid\w*|self[- ]harm|(?:by|attempted) hanging|strangulation|sexual(?:ly)? assault\w*|rape)\b[^,:·|]*", re.I)


def keep_private(text: str) -> str:
    return _PRIVATE.sub(lambda m: (" " if m.group(0)[:1] == " " else "") + "Medical Emergency", text)


def spell_out(text: str) -> str:
    text = trim_site(text) if _SITE.search(text or "") or _PAGES.search(text or "") else text
    for pat, words in _SPELL_OUT:
        text = pat.sub(words, text or "")
    return keep_private(text)


NO_DETAILS = "Incident - no details available"
_VAGUE = re.compile(r"other(?: (?:incident|call|event|emergency|type))?"
                    r"|(?:(?:nature|type|call|call type|incident|incident type|details?|information|info)(?: of call)?(?: is)? )?with+held(?: .*)?", re.I)


def title_text(nature: str) -> str:
    """The title viewers see: a feed's "Other" or "Nature Withheld" says that no details are available.
    Titles that say more ("Other Fire", "Brother Injured") stay as they are."""
    nature = spell_out(nature)
    return NO_DETAILS if _VAGUE.fullmatch(" ".join(re.findall(r"[A-Za-z]+", nature))) else nature


def clean_details(text: str) -> str:
    """The line under the title, without a leading "Nature Withheld" (the title already says so)."""
    text = spell_out(text).strip()
    # "0 vehicles involved" only means the number isn't known yet
    text = re.sub(r"(?<![\d,.])0 vehicles?(?: (?:are |is )?involved)?\b\.?(?:\s*·\s*|\s*$)", "", text, flags=re.I).strip(" ·")
    m = re.match(r"(.+?)(?:, | at (?=[A-Z0-9])|$)", text)
    if m and _VAGUE.fullmatch(" ".join(re.findall(r"[A-Za-z]+", m.group(1)))):
        text = text[m.end():].strip(" ,")
    return text


def is_vague(nature: str) -> bool:
    return title_text(nature) == NO_DETAILS


def says_what(nature: str) -> bool:
    """The title says what the incident is (not vague, a bare "Incident", or a guess from traffic speeds)."""
    n = (nature or "").strip().lower()
    return bool(n) and not is_vague(n) and "possible" not in n and \
        n not in ("incident", "call", "ems call", "traffic incident", "medical call", "unknown")


_SUFFIX = {"street": "st", "road": "rd", "avenue": "ave", "drive": "dr", "lane": "ln", "court": "ct", "circle": "cir",
           "boulevard": "blvd", "highway": "hwy", "place": "pl", "north": "n", "south": "s", "east": "e", "west": "w"}


def _road_key(street: str) -> str:
    return " ".join(_SUFFIX.get(w, w) for w in re.findall(r"[a-z0-9]+", street_name(street).lower()))


def same_call(a, b) -> bool:
    """Is one listing (its nature withheld) the same call as another that says what it is? Strict, because a wrong
    match would put a wrong title on the call: the same road within 10 minutes, or, where an address is
    withheld too, the same town and the very same dispatch minute in the call logs."""
    if _get(a, "county") != _get(b, "county"):
        return False
    town = (_get(a, "town") or "").lower() == (_get(b, "town") or "").lower() != ""
    dt = abs((_get(a, "first_called") or 0) - (_get(b, "first_called") or 0))
    sa, sb = (_get(x, "street") or _get(x, "match_street") or "" for x in (a, b))
    if _road_key(sa) and _road_key(sb):
        ba, bb = hundred_block(sa), hundred_block(sb)
        return town and _road_key(sa) == _road_key(sb) and dt <= 600 and not (ba and bb and ba != bb)
    return town and dt < 60 and _get(a, "source") == _get(b, "source") == "Calls"


def street_name(street: str) -> str:
    """'600 block of Race Street' -> 'Race Street'  (no house numbers on the map)."""
    s = re.sub(r"^\s*\d+[a-z]?\s*(block\s+of\s+)?", "", street or "", flags=re.I)
    return s.strip(" ,").title() if s.strip() else ""


def hundred_block(street: str) -> str:
    """'612 Race Street' or '600 block of Race St' -> '600 block' ('1-99 block' below 100). Never the house number."""
    m = re.match(r"^\s*(\d{1,6})[a-z]?\s+(block\s+of\s+)?(.*)$", street or "", flags=re.I)
    if not m:
        return ""
    rest = [w for w in re.findall(r"[a-z]+", m.group(3).lower())
            if w not in ("north", "south", "east", "west", "northbound", "southbound", "eastbound", "westbound",
                         "nb", "sb", "eb", "wb", "at", "and", "near", "by", "mile", "marker", "exit")]
    if not rest or re.match(r"^\s*(&|and|at|@|/)", m.group(3), flags=re.I):
        return ""                                  # a route number ("301 northbound", "50 at 13"), not an address
    n = int(m.group(1)) // 100 * 100
    return f"{n} block" if n else "1-99 block"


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
    extra_keys: list = field(default_factory=list)   # road-feed events merged into this one
    alarm: int | None = None         # fires only: 1st, 2nd, 3rd alarm...
    traffic_impact: bool = False
    traffic_note: str = ""
    clear_at: float | None = None
    transcripts: list = field(default_factory=list)
    road: str = ""                   # the road the call is on (from map data, or the dispatcher's street)
    between: str = ""                # "between A and B" / "at A" / "near A"
    geo_tried: bool = False          # road lookup done
    hand: dict = field(default_factory=dict)   # wording set by hand (title, details, lanes): feeds don't change it back

    def label(self) -> str:
        if self.phase == "traffic":
            if title_text(self.nature) == NO_DETAILS:
                return "Possible traffic impact because of an incident"
            what = self.nature.lower()
            return f"Possible traffic impact because of {('an ' if what[:1] in 'aeiou' else 'a ')}{what}"
        return self.nature

    def confirm(self, nature: str, category: str = "", details: str = "") -> bool:
        """A call with no details gets its real title once a report says what it is."""
        if not is_vague(self.nature) or not says_what(nature):
            return False
        log.info("Now known: %s in %s is %s", self.id, self.town, nature)
        self.nature = title_text(nature)
        if category:
            self.category = category
            if category == "fire" and not self.alarm:
                self.alarm = 1
        if details:
            self.details = clean_details(details)
        return True

    def needs_details(self) -> bool:
        """Nothing under the title yet, or only the note that a slowdown isn't confirmed."""
        return not clean_details(self.details) or "Not confirmed" in self.details

    def public(self) -> dict:
        d = self._public()
        d.update(self.hand)
        if "nature" in self.hand and self.phase != "traffic":
            d["label"] = self.hand["nature"]
        for k in ("nature", "details", "label"):
            d[k] = clean_details(d[k]) if k == "details" else title_text(d[k])
        d["reports"] = self.updates(4)
        d["reports"] = [{**e, **{k: spell_out(e[k]) for k in ("text", "details") if isinstance(e.get(k), str)}}
                        if isinstance(e, dict) else e for e in d["reports"]]
        return d

    def updates(self, n: int) -> list:
        """The latest updates. When the wording was set by hand, the road feed's own lane notes are left out."""
        return [e for e in self.reports if not (self.hand and isinstance(e, dict) and e.get("source") == "CHART")][-n:]

    def _public(self) -> dict:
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
            "match_street": (self.street or "").lower(),          # for spotting duplicates; not shown
            # every call: the road, the hundred block (never the house number) and the cross streets
            "road": self.road or street_name(self.street), "block": hundred_block(self.street),
            "between": self.between,
        }


def _get(x, k, default=None):
    return x.get(k, default) if isinstance(x, dict) else getattr(x, k, default)


def same_event(a, b) -> bool:
    """Two reports that are very probably the same incident (a duplicate):
    fires and road incidents within about half a mile and an hour of each other; medical calls only
    when they're at the same street within 20 minutes (two ambulance calls in one town are often
    different people)."""
    import math
    la1, lo1, la2, lo2 = _get(a, "lat"), _get(a, "lon"), _get(b, "lat"), _get(b, "lon")
    if None in (la1, lo1, la2, lo2):
        return False
    miles = math.hypot((la1 - la2) * 69.0, (lo1 - lo2) * 54.0)
    dt = abs((_get(a, "first_called") or 0) - (_get(b, "first_called") or 0))
    ca, cb = _get(a, "category", ""), _get(b, "category", "")
    road = {"crash", "other"}
    if ca == "medical" or cb == "medical":
        if ca != cb or dt > 20 * 60:
            return False
        sa = (_get(a, "match_street") or (_get(a, "street") or "")).lower()
        sb = (_get(b, "match_street") or (_get(b, "street") or "")).lower()
        same_nature = (_get(a, "nature") or "").lower() == (_get(b, "nature") or "").lower()
        return (bool(sa) and sa == sb and miles <= 0.3) or (same_nature and miles <= 0.05)
    if not (ca == cb or (ca in road and cb in road)):
        return False
    return dt <= 60 * 60 and miles <= (0.4 if ca == "fire" else 0.5)


_PHASE_RANK = {"active": 3, "traffic": 2, "under_control": 1, "cleared": 0}


def _restore(rec: dict) -> Incident:
    """An open call saved in the history file, back as a live Incident."""
    inc = Incident(county=rec.get("county", ""), town=rec.get("town", ""), nature=rec.get("nature", ""),
                   category=rec.get("category", "other"), details=rec.get("details", ""),
                   street=rec.get("street") or rec.get("match_street", ""), lat=rec["lat"], lon=rec["lon"],
                   precision=rec.get("precision", "town"), first_called=rec.get("first_called", time.time()),
                   id=rec["id"], last_heard=rec.get("last_heard") or time.time(), phase=rec.get("phase", "active"),
                   business=rec.get("business", ""), cross_streets=rec.get("cross_streets", ""),
                   landmark=rec.get("landmark", ""), source=rec.get("source", "radio"),
                   chart_key=rec.get("chart_key", ""), reports=list(rec.get("reports") or []),
                   forget=bool(rec.get("forget")), extra_keys=list(rec.get("extra_keys") or []),
                   alarm=rec.get("alarm"), traffic_impact=bool(rec.get("traffic_impact")),
                   traffic_note=rec.get("traffic_note", ""), clear_at=rec.get("clear_at"),
                   road=rec.get("road", ""), between=rec.get("between", ""), geo_tried=bool(rec.get("between")),
                   hand=dict(rec.get("hand") or {}))
    if inc.phase not in ("active", "under_control", "traffic"):
        inc.phase = "active"
    from .places import fix_county, town_lookup
    fixed = fix_county(inc.town, inc.county)            # one-time repair: a Milton (DE) call saved under Dorchester
    if fixed != inc.county:
        inc.county = fixed
        hit = town_lookup(inc.town, fixed)
        if hit and inc.precision == "town":
            inc.lat, inc.lon = hit[0], hit[1]
    # one-time fix for calls kept "fresh" by feeds re-listing them: a call with no updates at all counts
    # from its start time (feed-backed road and power calls keep their own clocks)
    if not inc.reports and inc.source not in ("CHART", "TomTom", "HERE", "Speeds", "Power"):
        inc.last_heard = min(inc.last_heard, inc.first_called)
    return inc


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
            # calls outside the covered area (most of New Castle County) are dropped
            self.history = {k: r for k, r in self.history.items()
                            if _covered(r.get("county", ""), r.get("town", ""), r.get("lat"), r.get("lon"))}
            for rec in self.history.values():
                for k in ("nature", "details", "label"):
                    if rec.get(k):
                        rec[k] = clean_details(rec[k]) if k == "details" else title_text(rec[k])
                for e in rec.get("reports") or []:
                    if isinstance(e, dict) and isinstance(e.get("text"), str):
                        e["text"] = spell_out(e["text"])
                # a crash report already attached to a call with no details says what it is
                if is_vague(rec.get("nature", "")) and any(str(e.get("text", "")).startswith("Crash (traffic report)")
                                                           for e in rec.get("reports") or []):
                    rec.update(nature="Crash (traffic report)", label="Crash (traffic report)", category="crash")
            # the same run-log entry saved twice, once with the website's footer in its key: keep the fuller one
            logged: dict[str, str] = {}
            for k, rec in list(self.history.items()):
                key = str(rec.get("chart_key") or "")
                if not key.startswith("runlog:"):
                    continue
                entry = trim_site(":".join(key.split(":")[:4]))
                old = logged.get(entry)
                if old is None or (rec.get("street") or "") != (self.history[old].get("street") or ""):
                    logged[entry] = k
                    continue
                drop = old if trim_site(self.history[old]["chart_key"]) != self.history[old]["chart_key"].rstrip(":") else k
                logged[entry] = k if drop == old else old
                del self.history[drop]
            # calls still open when the bot last stopped go back on the board as they were, and carry on
            # (updated by new reports, cleared by their feed or when they go stale, as usual)
            for rec in self.history.values():
                if not rec.get("cleared_at"):
                    # a road-feed pin without its feed link can't be cleared by its feed: let the feed re-add it
                    if rec.get("source") in ("CHART", "TomTom", "HERE", "Speeds", "Power") and not rec.get("chart_key"):
                        rec["cleared_at"], rec["status"] = time.time(), "Ended"
                        continue
                    try:
                        self.items[rec["id"]] = _restore(rec)
                    except Exception as e:
                        log.warning("Could not restore %s: %s", rec.get("id"), e)
                        rec["cleared_at"], rec["status"] = time.time(), "Ended"
            if self.items:
                log.info("Restored %d open calls from the last run", len(self.items))
        except Exception:
            pass

    async def on_change(self, snapshot, focus=None):
        now = time.time()
        for inc in self.items.values():
            rec = self.history.get(inc.id, {})
            self.history[inc.id] = {**inc.public(), "cleared_at": None, "reports": inc.updates(6),
                                    "street": inc.street, "chart_key": inc.chart_key, "extra_keys": inc.extra_keys,
                                    "last_heard": inc.last_heard, "forget": inc.forget, "hand": inc.hand,
                                    "traffic_impact": inc.traffic_impact,
                                    "status": "Under control" if inc.phase == "under_control" else
                                    "Traffic impact" if inc.phase == "traffic" else "Active",
                                    "first_seen": rec.get("first_seen", now)}
        cutoff = now - 24 * 3600
        self.history = {k: v for k, v in self.history.items()
                        if (v.get("cleared_at") or now) >= cutoff or v.get("first_called", now) >= cutoff}
        self._save()
        await self._notify(self.last_24h(), focus=focus)

    def _cleared(self, inc_id: str, status: str = "Cleared"):
        rec = self.history.get(inc_id)
        if rec and not rec.get("cleared_at"):
            rec["cleared_at"] = time.time()
            rec["status"] = status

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
            from .places import fix_county, town_lookup
            fixed = fix_county(row.get("town", ""), row.get("county", ""))
            if fixed != row.get("county"):                  # saved under the wrong county (Milton, DE as Dorchester)
                row["county"] = fixed
                hit = town_lookup(row.get("town"), fixed)
                if hit and row.get("precision") == "town":
                    row["lat"], row["lon"] = hit[0], hit[1]
            if v.get("cleared_at"):
                row["cleared_local"] = local_time(v["cleared_at"])
                row["phase"] = "cleared"
            out.append(row)
        # duplicates (same incident reported twice): one row, the most current one, earliest time
        kept: list[dict] = []
        for row in sorted(out, key=lambda d: d.get("first_called", 0)):
            twin = next((k for k in kept if same_event(k, row)), None)
            if twin is None:
                kept.append(row)
                continue
            known = next((x for x in (twin, row) if says_what(x.get("nature", ""))), None)
            first = min(twin.get("first_called", 0), row.get("first_called", 0))
            if _PHASE_RANK.get(row.get("phase"), 0) > _PHASE_RANK.get(twin.get("phase"), 0):
                kept[kept.index(twin)] = twin = row
            if known is not None and is_vague(twin.get("nature", "")):       # the title that says what it is
                for k in ("nature", "label", "category"):
                    twin[k] = known.get(k, "")
            twin["first_called"] = first
            twin["first_called_local"] = local_time(first)
        return sorted(kept, key=lambda d: -d.get("first_called", 0))

    def on_map(self) -> list[dict]:
        return [i.public() for i in self.items.values() if i.phase in ("active", "traffic")]

    async def attach(self, inc_id: str, rep, summary: str, nature: str = "", category: str = ""):
        inc = self.items.get(inc_id)
        if not inc:
            return
        if rep.official:                                 # neighbors' posts don't confirm anything
            inc.confirm(nature, category)
            if inc.needs_details() and rep.source not in ("CHART", "Speeds") and (summary or rep.text):
                inc.details = clean_details(summary or rep.text[:140])
        if rep.source == "CHART":
            if rep.key and rep.key != inc.chart_key and rep.key not in inc.extra_keys:
                if inc.chart_key:
                    inc.extra_keys.append(rep.key)
                else:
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
            inc.last_heard = time.time()        # only a new report restarts the 45-minute clock
        elif rep.source == "CHART":
            inc.last_heard = time.time()        # CHART still listing the incident means it is still there
        await self.on_change(self.snapshot(), focus=None)

    async def refresh(self, inc_id: str, **now):
        """The source of a call has newer facts: the lines in its pop-up follow (details, place, lanes)."""
        inc = self.items.get(inc_id)
        changed = False
        for k, v in now.items():
            v = clean_details(v) if k == "details" else v
            if inc and v and getattr(inc, k) != v:
                setattr(inc, k, v)
                changed = True
        if changed:
            inc.last_heard = time.time()
            await self.on_change(self.snapshot(), focus=None)

    def similar(self, county: str, town: str, category: str, ts: float, window: float = 1800, nature: str = ""):
        """An open incident that is probably the same event (same county + town + kind, close in time).
        Not used when either one is a call with no details: same_call() decides those, more strictly."""
        if nature and is_vague(nature):
            return None
        for i in self.items.values():
            if is_vague(i.nature):
                continue
            if i.phase == "active" and i.county == county and (i.town or "").lower() == (town or "").lower() \
                    and i.category == category and abs(i.first_called - ts) < window:
                return i
        return None

    def by_chart(self, key: str):
        return next((i for i in self.items.values() if i.chart_key == key or key in i.extra_keys), None)

    async def chart_closed(self, key: str):
        """CHART says the road event is over."""
        inc = self.by_chart(key)
        if not inc:
            return
        # one of several merged road events ended; the incident stays while the others are open
        if key in inc.extra_keys:
            inc.extra_keys.remove(key)
            return
        if inc.extra_keys:
            inc.chart_key = inc.extra_keys.pop(0)
            return
        if inc.source == "Speeds" and not any(r.get("source") != "Speeds" for r in inc.reports):
            # a slowdown nothing else confirmed: off the map and out of the 24-hour list 2 minutes after
            # speeds recover, as if it never happened
            inc.phase = "under_control"
            inc.traffic_note = "Traffic moving again"
            inc.forget = True
            inc.clear_at = time.time() + self.cfg.get("clear_unconfirmed_slowdown", 120)
        elif inc.source == "Power":
            inc.phase = "under_control"
            inc.traffic_note = "Power restored"
            inc.clear_at = time.time() + self.cfg.get("clear_after_power_restored", 120)
        elif inc.source in ("CHART", "TomTom", "HERE", "Speeds") or inc.phase == "traffic":
            inc.phase = "under_control"
            inc.traffic_note = "Road reopened"
            inc.clear_at = min(inc.clear_at or 1e18, time.time() + self.cfg.get("clear_after_under_control", 30))
        else:
            inc.traffic_note = "Road reopened"
        await self.on_change(self.snapshot(), focus=None)

    def open_in(self, county: str) -> list[dict]:
        return [dict(i.public(), street=i.street) for i in self.items.values()
                if i.county == county and i.phase == "active"]

    async def edit(self, inc_id: str, **words) -> bool:
        """Wording set by hand. It stays until the call clears, whatever its feed says; its place, updates and
        clearing still follow the feed."""
        new = {k: v.strip() for k, v in words.items() if k in ("nature", "details", "traffic_note") and isinstance(v, str)}
        inc, rec = self.items.get(inc_id), self.history.get(inc_id)
        if not new or not (inc or rec):
            return False
        if inc:
            inc.hand = {**inc.hand, **new}
        else:
            rec.update(new, hand={**(rec.get("hand") or {}), **new})
            if "nature" in new:
                rec["label"] = new["nature"]
        log.info("Reworded by hand: %s %s", inc_id, new)
        await self.on_change(self.snapshot(), focus=None)
        return True

    async def remove(self, inc_id: str) -> bool:
        """Taken off by hand (right-click -> Remove): gone from the map and the 24-hour list, and the
        same road event (CHART / DelDOT / TomTom / sensor key) isn't put back while it stays open."""
        inc = self.items.pop(inc_id, None)
        rec = self.history.pop(inc_id, None)
        for key in ([inc.chart_key] + inc.extra_keys) if inc else []:
            if key:
                self.removed_keys.add(key)
        if not inc and not rec:
            return False
        log.info("Removed by hand: %s", inc_id)
        await self.on_change(self.snapshot(), focus=None)
        return True

    async def _same_call(self, inc: Incident) -> bool:
        """A call whose nature was withheld and a listing that names it are one call, with the real title,
        whichever came first. Also corrects the 24-hour list if the call has already cleared."""
        def link(x):
            if inc.chart_key and inc.chart_key != x.chart_key and inc.chart_key not in x.extra_keys:
                x.extra_keys.append(inc.chart_key)
        if inc.source == "Calls" and inc.chart_key and any(
                inc.chart_key in (x or []) for x in [i.extra_keys for i in self.items.values()] +
                [r.get("extra_keys") for r in self.history.values()]):
            return True                                  # already joined to its call (listed again after a restart)
        for i in self.items.values():
            if i.id == inc.id or not same_call(i, inc):
                continue
            if is_vague(i.nature) and says_what(inc.nature):
                i.confirm(inc.nature, inc.category, inc.details)
                for k in ("cross_streets", "street", "landmark", "business"):
                    if getattr(inc, k) and not getattr(i, k):
                        setattr(i, k, getattr(inc, k))
                if i.precision != "street" and inc.precision == "street":
                    i.lat, i.lon, i.precision, i.geo_tried = inc.lat, inc.lon, inc.precision, False
                link(i)
                i.last_heard = time.time()
                await self.on_change(self.snapshot(), focus=i.id)
                return True
            if says_what(i.nature) and is_vague(inc.nature):
                link(i)
                return True
        for r in self.history.values():
            if r.get("cleared_at") and same_call(r, inc):
                if is_vague(r.get("nature", "")) and says_what(inc.nature):
                    log.info("Now known (already cleared): %s is %s", r.get("id"), inc.nature)
                    r.update(nature=inc.nature, label=inc.nature, category=inc.category, details=inc.details)
                    if inc.category == "fire":
                        r["street_name"] = street_name(inc.street)
                elif not (says_what(r.get("nature", "")) and is_vague(inc.nature)):
                    continue
                keys = list(r.get("extra_keys") or [])
                if inc.chart_key and inc.chart_key != r.get("chart_key") and inc.chart_key not in keys:
                    r["extra_keys"] = keys + [inc.chart_key]
                self._save()
                await self.on_change(self.snapshot(), focus=None)
                return True
        return False

    async def add(self, inc: Incident, transcript: str):
        now_ts = time.time()
        inc.nature, inc.details = title_text(inc.nature), clean_details(inc.details)
        if inc.category in ("other", "") and is_safety_notice(inc.nature, inc.details):
            inc.category = "safety"
        if inc.chart_key and inc.chart_key in self.removed_keys:
            return                                       # removed by hand earlier
        if not _covered(inc.county, inc.town, inc.lat, inc.lon):
            log.info("  (left off: %s, %s is outside the covered area)", inc.town, inc.county)
            return
        if await self._same_call(inc):
            return
        dup = next((i for i in self.items.values() if i.id != inc.id and same_event(i, inc)), None)
        if dup:                                          # same incident from another report: fold it in
            # a feed listing the same item again (same key, or a report already in the updates) is not news:
            # it must not keep the call Active forever
            relisted = bool(inc.chart_key) and inc.chart_key in ([dup.chart_key] + list(dup.extra_keys))
            if inc.chart_key and inc.chart_key != dup.chart_key and inc.chart_key not in dup.extra_keys:
                if dup.chart_key:
                    dup.extra_keys.append(inc.chart_key)
                else:
                    dup.chart_key = inc.chart_key
            if inc.traffic_impact and not dup.traffic_impact:
                dup.traffic_impact, dup.traffic_note = True, inc.traffic_note
            for k in ("cross_streets", "street", "landmark", "business"):
                if not getattr(dup, k) and getattr(inc, k):
                    setattr(dup, k, getattr(inc, k))
            dup.first_called = min(dup.first_called, inc.first_called)
            named = dup.confirm(inc.nature, inc.category)
            if inc.source != "Speeds" and dup.needs_details() and inc.details:
                dup.details = inc.details
            entry = {"source": inc.source, "author": inc.source, "text": (inc.nature + (": " + inc.details if inc.details else ""))[:140],
                     "url": "", "official": True, "time": local_time(inc.first_called)}
            seen_before = any(e.get("text") == entry["text"] for e in dup.reports)
            if not seen_before:
                dup.reports.append(entry)
            if named or (not relisted and not seen_before):
                dup.last_heard = time.time()             # real news about the call: the 45-minute clock restarts
            else:
                return
            log.info("Duplicate folded into %s: %s", dup.id, inc.nature)
            await self.on_change(self.snapshot(), focus=None)
            return
        # a call that was cleared or went inactive: a report made AFTER it closed reopens it (keeping its
        # original start time); a feed simply listing the old item again is skipped
        for r in self.history.values():
            closed = r.get("cleared_at")
            if not closed or now_ts - closed > 3 * 3600:
                continue
            if not same_event(dict(r, first_called=inc.first_called), inc):
                continue
            # medical calls with no address all share the town's pin: hours apart, they are different emergencies
            if inc.category == "medical" and not (inc.street and r.get("street")) and \
                    abs((r.get("first_called") or 0) - inc.first_called) > 20 * 60:
                continue
            relisted = (inc.chart_key and inc.chart_key in ([r.get("chart_key")] + list(r.get("extra_keys") or [])))
            if relisted or inc.first_called <= closed:
                log.info("Duplicate of a cleared call skipped: %s", inc.nature)
                return
            back = _restore(r)
            back.phase, back.clear_at, back.last_heard = "active", None, now_ts
            if inc.chart_key and inc.chart_key != back.chart_key:
                back.extra_keys.append(inc.chart_key)
            if inc.alarm and inc.alarm > (back.alarm or 0):
                back.alarm = inc.alarm
            if inc.traffic_impact:
                back.traffic_impact, back.traffic_note = True, inc.traffic_note
            back.reports.append({"source": inc.source, "author": inc.source, "official": True, "url": "",
                                 "text": ("Reopened: " + inc.nature + (": " + inc.details if inc.details else ""))[:140],
                                 "time": local_time(inc.first_called)})
            r.pop("cleared_at", None)
            r.pop("cleared_local", None)
            self.items[back.id] = back
            log.info("Reopened %s (%s): new report after it closed", back.id, back.nature)
            await self.on_change(self.snapshot(), focus=back.id)
            return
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
                if k == "nature" and title_text(info[k]) == NO_DETAILS:
                    continue                             # an update that says nothing never replaces a real title
                v = clean_details(info[k]) if k == "details" else info[k]
                if v:
                    setattr(inc, k, v)
        if info.get("street") and not inc.street:
            inc.street = info["street"]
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
        # a call with no new report for 45 minutes loses its Active label (shown as Inactive), unless a feed
        # still lists it as open (road feeds and power outages clear when their feed says so)
        stale = self.cfg.get("inactive_after_minutes", 45) * 60
        while True:
            now, changed = time.time(), False
            for inc in list(self.items.values()):
                # road-feed pins (CHART, TomTom, speed sensors) clear when their feed says so (12 h at most)
                limit = 4 * 86400 if inc.source == "Power" else \
                    12 * 3600 if inc.source in ("CHART", "TomTom", "HERE", "Speeds") else stale
                went_quiet = inc.phase == "active" and now - inc.last_heard > limit
                if (inc.clear_at and now >= inc.clear_at) or went_quiet:
                    del self.items[inc.id]
                    if getattr(inc, "forget", False):
                        self.history.pop(inc.id, None)          # unconfirmed slowdown: not kept in the list
                        self._save()
                    else:
                        self._cleared(inc.id, "Inactive" if went_quiet and not (inc.clear_at and now >= inc.clear_at) else "Cleared")
                    changed = True
            tick = getattr(self, "_tick", 0) + 1
            self._tick = tick
            if changed or tick % 300 == 0:          # every 5 minutes, so calls older than 24 h drop off
                await self.on_change(self.snapshot(), focus=None)
            await asyncio.sleep(1)
