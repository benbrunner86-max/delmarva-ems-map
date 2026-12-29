"""Extra information sources besides the radio.

Each feed polls an official API and yields Report objects. The pipeline then
asks the AI reader whether a report is about a call already on the map (it gets
attached as "Also reported") or a new event worth its own pin.

- CHART (Maryland SHA traffic incidents): free and public, no sign-up.
- Facebook Pages: public posts from Pages you list (fire companies, county
  emergency services, news). Needs a Meta app approved for "Page Public Content
  Access". Groups and personal profiles can't be read through Meta's API.
- Nextdoor: the Public Agency Feed (verified agencies) and, optionally, public
  "anyone" posts through the Search API. Both need Nextdoor developer approval.

Not included: Citizen. It has no developer program or API, and scraping the app
would break its terms.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime

import re

import httpx

from .places import COUNTIES

log = logging.getLogger(__name__)
from .water import WATER  # noqa: E402  (water main breaks and boil water advisories)


@dataclass
class Report:
    source: str              # "CHART", "Facebook", "Nextdoor"
    author: str              # page / agency name ("Neighbor" for resident posts)
    text: str
    url: str = ""
    county: str = ""
    lat: float | None = None
    lon: float | None = None
    posted_at: float = field(default_factory=time.time)
    official: bool = True    # agency / news page vs. a resident's post
    key: str = ""            # unique id so a post is only handled once
    lanes: str = ""          # CHART lane status
    closed: bool = False     # CHART: event closed
    fields: dict | None = None   # structured call data (call-for-service pages)

    def __post_init__(self):
        # a call can't have come in later than now: some agencies' clocks run a few minutes fast
        now = time.time()
        if self.posted_at and self.posted_at > now:
            if self.posted_at > now + 60:
                log.info("%s: time was %.0f min ahead of ours, using now (%s)", self.author,
                         (self.posted_at - now) / 60, self.text[:60])
            self.posted_at = now


def _facts(r) -> dict:
    return {k: v for k, v in (r.fields or {}).items() if k != "lanes_changed"}


def _ts(v) -> float:
    if v is None:
        return time.time()
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e11 else float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


def _county(text: str) -> str:
    t = (text or "").lower().replace("queen annes", "queen anne's")
    return next((c for c in COUNTIES if c.lower() in t), "")


class _Poller:
    every = 60

    def __init__(self):
        self.seen: set[str] = set()

    async def run(self, queue: asyncio.Queue):
        first = True
        while True:
            try:
                for r in await self.fetch():
                    # CHART only returns changes (opened, lanes changed, closed); social posts dedupe here
                    if r.source not in ("CHART", "Calls", "TomTom", "HERE", "Power") and r.key in self.seen:
                        continue
                    self.seen.add(r.key)
                    if r.source in ("Alert", "Facebook", "Bluesky") and r.official and r.author != "Google News":
                        WATER.see(r.text, r.author, r.posted_at, r.county)
                    if first and r.source not in ("CHART", "Calls", "TomTom", "HERE", "Power"):
                        continue   # don't replay old social posts at startup
                    await queue.put(r)
            except Exception as e:
                log.warning("%s feed error: %s", type(self).__name__, e)
            first = False
            await asyncio.sleep(self.every)


# ------------------------------------------------------------------- CHART
class ChartFeed(_Poller):
    """Maryland CHART (MDOT State Highway Administration) traffic incidents, filtered to the covered counties.
    The same feed lists backups its operators see and weather trouble on a road; those are not calls, so they are kept
    here for the road colors and the road conditions instead."""
    backups: list = []                    # [[lat, lon], ...]
    weather: list = []                    # [{id, text, county, lat, lon}, ...]

    def __init__(self, url: str, counties: list[str]):
        super().__init__()
        self.url, self.counties = url, {c.lower() for c in counties}
        self.open: dict[str, Report] = {}

    async def fetch(self) -> list[Report]:
        async with httpx.AsyncClient(timeout=20) as c:
            data = (await c.get(self.url)).json()
        rows = data.get("features") or data.get("data") or data if isinstance(data, (dict, list)) else []
        if isinstance(rows, dict):
            rows = rows.get("incidents") or rows.get("items") or []
        now_open, out, backups, weather = {}, [], [], []
        for row in rows:
            a = row.get("attributes", row) if isinstance(row, dict) else {}
            g = row.get("geometry") or {}
            low = {str(k).lower(): v for k, v in a.items()}
            county = str(low.get("county") or "")
            from .places import on_bay_bridge
            if on_bay_bridge(low.get("lat") or g.get("y"), low.get("lon") or g.get("x")):
                county = "Queen Anne's"                 # Bay Bridge crashes count, whichever end CHART files them under
            if county.lower().replace(" county", "") not in self.counties and not _county(county):
                continue
            etype = low.get("type")
            desc_l = str(low.get("description") or "").lower()
            if etype in (251, 253) and not low.get("closed") and low.get("lat") and low.get("lon"):
                if etype == 251:
                    backups.append([round(float(low["lat"]), 5), round(float(low["lon"]), 5)])
                else:
                    weather.append({"id": str(low.get("id")), "text": str(low.get("description") or ""),
                                    "county": _county(county) or county.replace(" County", ""),
                                    "lat": float(low["lat"]), "lon": float(low["lon"])})
                continue
            if (etype is not None and etype != 2) or "action event" in desc_l or "safety message" in desc_l:
                continue          # only traffic incidents (crashes, debris, disabled vehicles blocking lanes)
            key = f"chart:{low.get('id') or low.get('objectid') or low.get('incidentid')}"
            desc = " ".join(str(low.get(k) or "") for k in ("incidenttype", "description", "name", "routename")).strip()
            r = Report("CHART", "MD CHART", desc, url="https://chart.maryland.gov/Incidents/GetIncidents",
                       county=_county(county) or county.replace(" County", ""),
                       lat=low.get("lat") or g.get("y"), lon=low.get("lon") or g.get("x"),
                       posted_at=_ts(low.get("starttime") or low.get("startdatetime") or low.get("createtime")),
                       key=key, lanes=str(low.get("lanesstatus") or low.get("lanestatus") or ""),
                       closed=bool(low.get("closed")),
                       fields={"type": str(low.get("incidenttype") or ""), "direction": str(low.get("direction") or ""),
                               "where": str(low.get("description") or low.get("name") or ""),
                               "vehicles": str(low.get("vehicles") or ""),
                               "responders": [p for p in (low.get("participants") or [])
                                              if isinstance(p, str) and not p.lower().startswith("chart unit")],
                               "on_scene": bool(low.get("participantonscene"))})
            if r.closed:
                if key in self.open:
                    out.append(r)
                continue
            now_open[key] = r
            old = self.open.get(key)
            r.fields["lanes_changed"] = bool(old and old.lanes != r.lanes)
            if not old or (old.lanes, old.text, _facts(old)) != (r.lanes, r.text, _facts(r)):
                out.append(r)                      # new, or anything about it changed: lanes, type, vehicles, responders
        # events that dropped out of the feed have ended
        for key, r in self.open.items():
            if key not in now_open:
                r.closed = True
                out.append(r)
        ChartFeed.backups, ChartFeed.weather = backups, weather
        self.open = now_open
        return out


# ------------------------------------------------------------------ DelDOT
class DelDotFeed(_Poller):
    """Delaware DOT's live travel advisories (the public feed behind deldot.gov's advisory page).
    Only incidents and emergency closures are used, not planned road work. Handled like CHART events."""
    URL = "https://tmc.deldot.gov/json/advisory.json"
    COUNTY = {"N": "New Castle", "K": "Kent (DE)", "S": "Sussex"}

    def __init__(self, url: str = ""):
        super().__init__()
        self.url = url or self.URL
        self.open: dict[str, Report] = {}

    async def fetch(self) -> list[Report]:
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "DelmarvaIncidentsNow/1.0"}) as c:
            data = (await c.get(self.url)).json()
        now_open, out = {}, []
        for a in data.get("advisories") or []:
            typ = a.get("type") or {}
            tname = str(typ.get("name") or "")
            if typ.get("code") not in ("I",) and "emergency" not in tname.lower():
                continue                                   # construction, planned closures, notices
            w = a.get("where") or {}
            from .conditions import no_house_number
            text = no_house_number(" ".join(str(w.get("location") or "").split()))
            if w.get("lat") is None or w.get("lon") is None or not text:
                continue
            up = text.upper()
            kind = ("Vehicle fire" if "VEHICLE FIRE" in up else "Fire" if "FIRE" in up else
                    "Collision" if any(k in up for k in ("CRASH", "COLLISION", "ACCIDENT")) else
                    "Disabled vehicle" if "DISABLED" in up else
                    "Wires down" if "WIRE" in up else "Flooding" if "FLOOD" in up else
                    "Downed tree" if "TREE" in up else tname or "Traffic incident")
            lanes = ("Road closed" if "CLOSED" in up and "LANE" not in up.split("CLOSED")[0][-20:]
                     else "Lanes closed" if "LANE" in up and "CLOSED" in up else "")
            county = self.COUNTY.get(((w.get("county") or {}).get("code") or ""), "")
            key = f"deldot:{a.get('id')}"
            town = str((w.get("address") or {}).get("city") or "")
            r = Report("CHART", "DelDOT", f"{kind}: {text}", url=(a.get("published") or {}).get("linkbackUrl", ""),
                       county=county, lat=float(w["lat"]), lon=float(w["lon"]), posted_at=_ts(a.get("timestamp")),
                       key=key, lanes=lanes,
                       fields={"type": kind, "direction": "", "where": text.split(":")[0].split(" DUE TO ")[0],
                               "vehicles": "", "responders": [], "on_scene": False, "town": town,
                               "impact": str(a.get("impact") or "")})
            now_open[key] = r
            old = self.open.get(key)
            r.fields["lanes_changed"] = bool(old and old.lanes != r.lanes)
            if not old or (old.lanes, old.text, _facts(old)) != (r.lanes, r.text, _facts(r)):
                out.append(r)                      # new, or anything about it changed: lanes, type, vehicles, responders
        for key, r in self.open.items():                   # advisories that dropped off have ended
            if key not in now_open:
                r.closed = True
                out.append(r)
        self.open = now_open
        return out


# ---------------------------------------------------------------- Facebook
class FacebookPagesFeed(_Poller):
    every = 120
    GRAPH = "https://graph.facebook.com/v21.0"

    def __init__(self, token: str, pages: list[dict]):
        super().__init__()
        self.token, self.pages = token, pages

    async def fetch(self) -> list[Report]:
        out = []
        async with httpx.AsyncClient(timeout=20) as c:
            for p in self.pages:
                r = await c.get(f"{self.GRAPH}/{p['id']}/posts", params={
                    "access_token": self.token, "limit": 10,
                    "fields": "id,message,created_time,permalink_url"})
                for post in r.json().get("data", []):
                    if not post.get("message"):
                        continue
                    out.append(Report("Facebook", p.get("name", "Facebook Page"), post["message"],
                                      url=post.get("permalink_url", ""), county=p.get("county", ""),
                                      posted_at=_ts(post.get("created_time")), key=f"fb:{post['id']}",
                                      fields={"alerts": bool(p.get("alerts"))}))
                await asyncio.sleep(1)
        return out


# --------------------------------------------------------------------- X
class XAccountsFeed(_Poller):
    """New posts from public X accounts through the official X API (pay-per-use: billed per post
    returned, so asking only for posts newer than the last one seen keeps the cost to pennies)."""
    every = 180
    API = "https://api.x.com/2"

    def __init__(self, token: str, accounts: list[dict]):
        super().__init__()
        self.token, self.accounts = token, accounts
        self.ids: dict[str, str] = {}
        self.since: dict[str, str] = {}

    async def fetch(self) -> list[Report]:
        out = []
        async with httpx.AsyncClient(timeout=20, headers={"Authorization": f"Bearer {self.token}"}) as c:
            for a in self.accounts:
                user = a["username"].lstrip("@")
                if user not in self.ids:
                    r = await c.get(f"{self.API}/users/by/username/{user}")
                    r.raise_for_status()
                    self.ids[user] = r.json()["data"]["id"]
                params = {"exclude": "retweets,replies", "tweet.fields": "created_at"}
                if user in self.since:
                    params.update(since_id=self.since[user], max_results=100)
                else:
                    params["max_results"] = 5          # first run: just learn where "now" is
                r = await c.get(f"{self.API}/users/{self.ids[user]}/tweets", params=params)
                if r.status_code == 429:
                    break
                r.raise_for_status()
                body = r.json()
                posts = body.get("data") or []
                newest = (body.get("meta") or {}).get("newest_id")
                first = user not in self.since
                if newest:
                    self.since[user] = newest
                elif first:
                    self.since[user] = "0" if not posts else posts[0]["id"]
                if first:
                    continue                           # don't replay old posts at startup
                for p in posts:
                    out.append(Report("X", a.get("name") or user, p.get("text", ""),
                                      url=f"https://x.com/{user}/status/{p['id']}", county=a.get("county", ""),
                                      posted_at=_ts(p.get("created_at")), key=f"x:{p['id']}",
                                      fields={"alerts": bool(a.get("alerts"))}))
                await asyncio.sleep(1)
        return out


# ------------------------------------------------------------- TomTom crashes
class TomTomCrashFeed(_Poller):
    """Crashes reported by TomTom's live traffic service (drivers' phones and car navigation).
    TomTom's free plan allows about 2,500 of these requests a month, so the two halves of the
    peninsula are checked in turn (one request every 20 minutes, so each area about every 80)."""
    API = "https://api.tomtom.com/traffic/services/5/incidentDetails"
    # the whole peninsula in four boxes (TomTom allows up to 10,000 km² per request), checked in turn
    BOXES = ["-76.20,39.35,-75.45,39.85",      # Cecil, New Castle
             "-76.45,38.75,-75.35,39.35",      # Kent, Queen Anne's, Caroline, Talbot, Kent (DE)
             "-76.40,38.15,-75.00,38.75",      # Dorchester, Wicomico, Sussex, upper Worcester
             "-76.05,37.05,-75.20,38.15"]      # Somerset, lower Worcester, Accomack, Northampton

    def __init__(self, key: str, every_minutes: int = 20):
        super().__init__()
        self.key, self.every = key, every_minutes * 60
        self.turn = 0
        self.open: dict[int, dict[str, Report]] = {i: {} for i in range(len(self.BOXES))}

    async def fetch(self) -> list[Report]:
        box = self.turn
        self.turn = (self.turn + 1) % len(self.BOXES)
        fields = ("{incidents{type,geometry{type,coordinates},properties{id,iconCategory,magnitudeOfDelay,"
                  "events{description},startTime,from,to,length,delay,roadNumbers}}}")
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(self.API, params={"key": self.key, "bbox": self.BOXES[box], "fields": fields,
                                              "language": "en-US", "categoryFilter": "1",
                                              "timeValidityFilter": "present"})
            r.raise_for_status()
        now_open, out = {}, []
        for inc in r.json().get("incidents") or []:
            p = inc.get("properties") or {}
            coords = (inc.get("geometry") or {}).get("coordinates") or []
            pt = coords if coords and isinstance(coords[0], (int, float)) else (coords[0] if coords else None)
            if not pt:
                continue
            lon, lat = float(pt[0]), float(pt[1])
            key = f"tomtom:{p.get('id')}"
            desc = "; ".join(e.get("description", "") for e in p.get("events") or [] if e.get("description"))
            roads = ", ".join(p.get("roadNumbers") or [])
            rep = Report("TomTom", "Traffic report", desc or "Accident", county="", lat=lat, lon=lon,
                         posted_at=_ts(p.get("startTime")), key=key,
                         fields={"from": p.get("from") or "", "to": p.get("to") or "", "roads": roads,
                                 "delay": p.get("delay") or 0, "length": p.get("length") or 0,
                                 "desc": desc or "Accident"})
            now_open[key] = rep
            if key not in self.open[box]:
                out.append(rep)
        for key, rep in self.open[box].items():
            if key not in now_open:
                rep.closed = True
                out.append(rep)
        self.open[box] = now_open
        return out


def here_shape(res: dict) -> list[list[float]]:
    """The stretch of road a HERE incident covers, thinned to at most 40 points."""
    pts = [[round(float(p["lat"]), 5), round(float(p["lng"]), 5)]
           for ln in (((res.get("location") or {}).get("shape") or {}).get("links") or []) for p in ln.get("points") or []]
    step = max(1, -(-len(pts) // 39))
    return pts[::step] + ([pts[-1]] if pts and (len(pts) - 1) % step else [])


class HereCrashFeed(_Poller):
    """Accidents from HERE's Traffic API (v7 incidents). HERE's free Limited plan allows 1,000 requests a
    day. The eight boxes every 20 minutes is 576 a day, and a hard daily cap (DAILY_CAP, kept in a file so
    a restart doesn't reset it) stops all requests for the rest of the day before the free limit could be
    reached. If HERE ever answers "too many requests" or "payment required", the feed stops until the
    next day too."""
    API = "https://data.traffic.hereapi.com/v7/incidents"
    # HERE refuses boxes wider or taller than about a degree, so the peninsula is cut into eight (each 0.75° or less)
    BOXES = ["-76.20,39.35,-75.45,39.85",      # Cecil, New Castle
             "-76.40,38.75,-75.80,39.35",      # Kent MD, Queen Anne's, Talbot
             "-75.85,38.75,-75.30,39.35",      # Caroline, Kent (DE)
             "-76.40,38.15,-75.70,38.75",      # Dorchester, Wicomico west
             "-75.75,38.15,-75.00,38.75",      # Wicomico east, Sussex, upper Worcester
             "-76.05,37.60,-75.60,38.15",      # Somerset, Accomack west
             "-75.65,37.60,-75.20,38.15",      # lower Worcester, Accomack east
             "-76.05,37.05,-75.40,37.65"]      # Northampton
    jams: list = []                       # congestion it reports: [[[lat, lon], ...], ...], and when it was read
    jams_at: float = 0.0
    DAILY_CAP = 800                       # well under the free plan's 1,000 a day

    def __init__(self, key: str, every_minutes: int = 10, daily_cap: int = DAILY_CAP):
        super().__init__()
        self.cap = min(int(daily_cap), 950)
        import math                         # never so often that a full day's checks would pass the cap
        fastest = math.ceil(len(self.BOXES) * 1440 / self.cap)
        self.key, self.every = key, max(every_minutes, fastest) * 60
        self.open: dict[str, Report] = {}
        from pathlib import Path
        self.count_file = Path(__file__).with_name("here_usage.json")

    def _usage(self) -> dict:
        import json
        today = datetime.utcnow().strftime("%Y-%m-%d")              # HERE's day runs on UTC
        try:
            u = json.loads(self.count_file.read_text())
        except Exception:
            u = {}
        return u if u.get("day") == today else {"day": today, "used": 0, "stopped": False}

    def _save(self, u: dict):
        import json
        try:
            self.count_file.write_text(json.dumps(u))
        except OSError as e:
            log.warning("HERE usage not saved: %s", e)

    async def fetch(self) -> list[Report]:
        u = self._usage()
        if u.get("stopped") or u["used"] + len(self.BOXES) > self.cap:
            if not u.get("noted"):
                log.info("HERE: daily cap reached (%s requests today); no more checks until 00:00 UTC", u["used"])
                u["noted"] = True
                self._save(u)
            return []
        now_open, out, jams = {}, [], {}
        async with httpx.AsyncClient(timeout=20) as c:
            for box in self.BOXES:
                u["used"] += 1                     # counted before sending, so a failed request still counts
                self._save(u)
                r = await c.get(self.API, params={"in": f"bbox:{box}", "locationReferencing": "shape",
                                                  "apiKey": self.key})
                if r.status_code in (401, 402, 403, 429):
                    u["stopped"] = True
                    self._save(u)
                    log.warning("HERE answered %s; no more checks until 00:00 UTC", r.status_code)
                    return []
                if r.status_code != 200:
                    log.warning("HERE answered %s for box %s: %s", r.status_code, box, r.text[:200])
                    continue
                for res in r.json().get("results") or []:
                    d = res.get("incidentDetails") or {}
                    kind = str(d.get("type", "")).lower()
                    if kind == "congestion":             # no pin and no call: the stretch is just colored red
                        jams[d.get("id")] = here_shape(res)
                    if kind != "accident":
                        continue
                    loc = res.get("location") or {}
                    links = (loc.get("shape") or {}).get("links") or []
                    pts = (links[0].get("points") if links else None) or []
                    if not pts:
                        continue
                    lat, lon = float(pts[0]["lat"]), float(pts[0]["lng"])
                    key = f"here:{d.get('id')}"
                    if key in now_open:                  # the boxes overlap a little
                        continue
                    desc = ((d.get("description") or {}).get("value") or (d.get("summary") or {}).get("value")
                            or "Accident")
                    road = (loc.get("description") or "") if isinstance(loc.get("description"), str) else \
                        ((loc.get("description") or {}).get("value") or "")
                    now_open[key] = rep = Report("HERE", "Traffic report", desc, county="", lat=lat, lon=lon,
                                                 posted_at=_ts(d.get("startTime")), key=key,
                                                 fields={"from": "", "to": "", "roads": road[:60], "delay": 0,
                                                         "length": 0, "desc": desc[:140]})
                    if key not in self.open:
                        out.append(rep)
        HereCrashFeed.jams, HereCrashFeed.jams_at = [j for j in jams.values() if len(j) > 1], time.time()
        for key, rep in self.open.items():
            if key not in now_open:
                rep.closed = True
                out.append(rep)
        self.open = now_open
        return out


# ---------------------------------------------------------------- Nextdoor
class NextdoorFeed(_Poller):
    """Endpoint paths follow developer.nextdoor.com; confirm them in the docs
    Nextdoor gives you when your access is approved (base_url in config.yaml)."""
    every = 180

    def __init__(self, token: str, base_url: str, areas: list[dict], include_neighbor_posts: bool):
        super().__init__()
        self.token, self.base = token, base_url.rstrip("/")
        self.areas, self.neighbors = areas, include_neighbor_posts

    async def fetch(self) -> list[Report]:
        out = []
        headers = {"Authorization": f"Bearer {self.token}"}
        async with httpx.AsyncClient(timeout=20, headers=headers) as c:
            for a in self.areas:
                geo = {"lat": a["lat"], "lon": a["lon"]}
                r = await c.get(f"{self.base}/agency/feed", params=geo)
                for post in (r.json().get("posts") or r.json().get("data") or []):
                    out.append(self._report(post, a, official=True))
                if self.neighbors:
                    r = await c.get(f"{self.base}/search/posts", params={**geo, "query": "fire OR crash OR accident OR ambulance OR road closed"})
                    for post in (r.json().get("posts") or r.json().get("data") or []):
                        if not post.get("agency_info"):
                            out.append(self._report(post, a, official=False))
                await asyncio.sleep(1)
        return [r for r in out if r.text]

    @staticmethod
    def _report(post: dict, area: dict, official: bool) -> Report:
        author = (post.get("author") or {}).get("name", "") if official else "Neighbor"
        return Report("Nextdoor", author or "Nextdoor agency", post.get("body") or "",
                      url=post.get("url", ""), county=area.get("county", ""),
                      posted_at=_ts(post.get("creation_date") or post.get("created_at")),
                      official=official, key=f"nd:{post.get('id') or hash(post.get('body'))}")


# ------------------------------------------------------------------- News (RSS)
INCIDENT_WORDS = ("fire", "blaze", "crash", "collision", "accident", "rollover", "overturned", "rescue",
                  "ems", "ambulance", "medevac", "trooper", "road closed", "closure", "lanes blocked",
                  "hazmat", "gas leak", "drown", "missing", "evacuat", "power outage", "downed wires",
                  "tree down", "flooding", "injured", "killed", "fatal", "struck", "pedestrian")


DEFAULT_NEWS = [
    {"name": "WBOC", "url": "https://www.wboc.com/search/?f=rss&t=article&c=news/local&l=50&s=start_time&sd=desc"},
    {"name": "Salisbury News", "url": "https://sbynews.com/feed"},
]


class RssFeed(_Poller):
    """Local news headlines. Only recent items that sound like an emergency are passed on;
    the AI reader then attaches them to a call on the map or (if current) adds a pin."""
    every = 300

    def __init__(self, feeds: list[dict], max_age_minutes: int = 120):
        super().__init__()
        self.feeds, self.max_age = feeds, max_age_minutes * 60

    async def fetch(self) -> list[Report]:
        import datetime
        import email.utils
        import re as _re
        import xml.etree.ElementTree as ET
        out = []
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": "DelmarvaEMSMap/1.0 (RSS reader)"}) as c:
            for f in self.feeds:
                try:
                    root = ET.fromstring((await c.get(f["url"])).content)
                except Exception as e:
                    log.warning("RSS %s: %s", f.get("name"), e)
                    continue
                for item in root.iter("item"):
                    title = (item.findtext("title") or "").strip()
                    desc = _re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
                    desc = " ".join(desc.split())[:600]
                    link = (item.findtext("link") or "").strip()
                    try:
                        dt = email.utils.parsedate_to_datetime(item.findtext("pubDate") or "")
                        if dt.tzinfo is None:            # "-0000" dates are UTC
                            dt = dt.replace(tzinfo=datetime.timezone.utc)
                        ts = dt.timestamp()
                    except Exception:
                        ts = time.time()
                    text = f"{title}. {desc}"
                    if f.get("name") != "Google News":               # (that feed is for personal use only)
                        WATER.see(text, f.get("name", "Local news"), ts)
                    if time.time() - ts > self.max_age:
                        continue
                    if not any(w in text.lower() for w in INCIDENT_WORDS):
                        continue
                    out.append(Report("News", f.get("name", "Local news"), text, url=link,
                                      county=_county(text), posted_at=ts, key=f"rss:{link or title}"))
        return out


# ---------------------------------------------------- Calls-for-service web page
EMS_FIRE_WORDS = ("fire", "ems", "medic", "ambulance", "rescue", "crash", "collision", "cardiac", "breathing",
                  "unconscious", "fall", "injur", "overdose", "seizure", "stroke", "chest pain", "medical",
                  "smoke", "alarm", "hazmat", "gas", "drown", "water rescue", "extrication", "sick", "faint",
                  "syncop", "bleeding", "diabetic", "allergic", "burn", "electrocut", "wires down", "tree down")
_ESU_DT = re.compile(r"(\d{1,2}/\d{1,2}/\d{4})\s*-?\s*(\d{1,2}:\d{2}\s*[ap]m)", re.I)


def _strip(markup: str) -> str:
    import html as _html
    markup = re.sub(r"<br\s*/?>", "\n", markup, flags=re.I)
    text = _html.unescape(re.sub(r"<[^>]+>", " ", markup)).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", text).strip()


class CallsPageFeed(_Poller):
    """Reads a public 'daily calls for service' page whose cards list the call type, time,
    street, city, county and crossroad. Keeps Fire/EMS/crash calls in the covered counties."""
    every = 120

    def __init__(self, name: str, url: str, max_age_minutes: int = 180):
        super().__init__()
        self.name, self.url, self.max_age = name, url, max_age_minutes * 60
        self.last_text: dict[str, str] = {}

    async def fetch(self) -> list[Report]:
        from zoneinfo import ZoneInfo
        from datetime import datetime
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": "DelmarvaEMSMap/1.0 (private dashboard)"}) as c:
            page = (await c.get(self.url)).text
        out = []
        for card in page.split('class="card ')[1:]:
            h5 = re.search(r"<h5>(.*?)</h5>", card, re.S)
            if not h5:
                continue
            title = " ".join(_strip(h5.group(1)).split())
            m = _ESU_DT.search(title)
            if not m:
                continue
            nature = title[:m.start()].strip(" -")
            try:
                ts = datetime.strptime(f"{m.group(1)} {m.group(2).upper().replace(' ', '')}", "%m/%d/%Y %I:%M%p") \
                    .replace(tzinfo=ZoneInfo("America/New_York")).timestamp()
            except ValueError:
                continue
            if time.time() - ts > self.max_age:
                continue
            body = card.split("news-text", 1)[-1].split('class="ad-box"', 1)[0]
            body = body.split(">", 1)[-1].rsplit("<div", 1)[0]
            body = re.sub(r'<div class="type-text.*?</div>', " ", body, flags=re.S)   # "Crash Alert" label
            fields = {k.strip().lower(): _strip(v) for k, v in
                      re.findall(r"<strong>\s*([A-Za-z ]+?)\s*</strong>\s*:\s*(.*?)(?:<br|</p)", body, re.S)}
            county = fields.get("county", "").replace(" County", "").strip()
            if county == "Kent" and "delaware" in fields.get("state", "").lower():
                county = "Kent (DE)"                         # Kent County, Delaware, not Kent County, MD
            if county not in COUNTIES:
                continue
            text = _strip(re.sub(r"<strong>\s*[A-Za-z ]+\s*</strong>\s*:[^<]*(?:<br\s*/?>)?", " ", body))
            text = " ".join(text.split())
            if not any(w in (nature + " " + text).lower() for w in EMS_FIRE_WORDS):
                continue                                    # police-only calls are skipped
            key = f"calls:{nature}|{m.group(0)}|{fields.get('street', '')}"
            if self.last_text.get(key) == text:
                continue                                    # nothing new on this call
            self.last_text[key] = text
            fields.update(nature=nature, county=county, text=text)
            out.append(Report("Calls", self.name, text, county=county, posted_at=ts, key=key, fields=fields))
        return out


_RL_DT = re.compile(r"[A-Za-z]+ ([A-Za-z]+), (\d{1,2}) (\d{4}) @ (\d{1,2}):(\d{2})")
_RL_STREET = re.compile(r"(\d{1,6}(?:-\d+)?\s+(?:[NSEW]\.?\s+)?[A-Za-z.' ]+?\s(?:St|Street|Rd|Road|Ave|Avenue|Ln|Lane|Dr|Drive|Ct|Court|"
                        r"Way|Hwy|Highway|Blvd|Pl|Place|Byp|Pike|Cir|Ter|Pkwy|Trl|Sq)\b(?:\s+[NSEW]\b)?)", re.I)


from .incidents import trim_site  # noqa: E402

_RL_DATE = re.compile(r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+([A-Z][a-z]+),?\s+(\d{1,2}),?\s+(\d{4})\s*@\s*(\d{1,2}):(\d{2})")
_RL_LABELS = r"(?:Nature|Location|Address|City|Cross Streets)"
_RL_STOP = re.compile(r"\s*(?:" + _RL_LABELS + r"\s*:|Date\s*:|Show On Map|Show Map|Map it|Details|Go Back|View All|"
                      r"Full Run Log|Full Forecast|Photo Of|Hall Rental|WEATHER|Recent Alarms|\[\[|\||»|$)", re.I)


def parse_run_log(page: str) -> list[dict]:
    """Calls on a fire company's "Live Run Log" page (the Chief Web Design layout used by most volunteer
    fire companies on Delmarva, in its several templates): date and time, nature, location, address,
    town, cross streets and the call's detail page. Works on the page's text, so template details
    (lists, tables, <hr> rules, labels on their own lines) don't matter."""
    import html as _html
    page = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page)
    page = re.sub(r'(?i)<a\b[^>]*href="([^"]*incidents/detail/\d+[^"]*)"[^>]*>', r" [[\1]] ", page)
    page = re.sub(r"(?i)<br\s*/?>|</(?:p|div|li|h\d|tr|td)>", "\n", page)
    text = _html.unescape(re.sub(r"<[^>]+>", " ", page)).replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    dates = list(_RL_DATE.finditer(text))
    out, seen = [], set()
    for i, m in enumerate(dates):
        seg = text[m.end(): dates[i + 1].start() if i + 1 < len(dates) else m.end() + 600]
        seg_flat = " ".join(seg.split())
        f = {}
        for lab in re.finditer(r"(" + _RL_LABELS + r")\s*:+\s*", seg_flat, re.I):
            rest = seg_flat[lab.end():]
            stop = _RL_STOP.search(rest)
            val = rest[: stop.start() if stop else 160].strip(" ,|-")[:160]
            f.setdefault(lab.group(1).lower(), val)
        if not f.get("nature"):
            f = _unlabelled(seg)                           # templates that list nature and address with no labels
            if not f.get("nature"):
                continue
        # the call's detail page: after its date on most templates, just before it on some
        dets = [x.group(1) for x in re.finditer(r"\[\[([^\]]+)\]\]", seg)][:1] + \
               [x.group(1) for x in re.finditer(r"\[\[([^\]]+)\]\]", text[max(0, m.start() - 200): m.start()])][-1:]
        rec = {"month": m.group(1), "day": int(m.group(2)), "year": int(m.group(3)), "hour": int(m.group(4)),
               "minute": int(m.group(5)), "nature": f["nature"], "location": f.get("location", ""),
               "address": f.get("address", ""), "city": f.get("city", ""), "cross": f.get("cross streets", ""),
               "details": dets, "when": f"{m.group(1)}, {m.group(2)} {m.group(3)} @ {m.group(4)}:{m.group(5)}"}
        rec.update({x: trim_site(rec[x]) for x in ("nature", "location", "address", "city", "cross")})
        if not rec["nature"]:
            continue
        k = (m.group(0), rec["nature"].lower(), rec["address"].lower())
        if k in seen:
            continue
        seen.add(k)
        out.append(rec)
    if not out:                                            # the newer short template: "Tue, Dec 22 @ 14:39"
        out = _parse_short_run_log(text)
    return out


_RL_SHORT = re.compile(r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),\s+([A-Z][a-z]{2})\s+(\d{1,2})\s*@\s*(\d{1,2}):(\d{2})")
_RL_NOISE = re.compile(r"^(?:Show Map|Map it|Details|Go Back|Home|\||Live Run Log|Displaying\b.*)$", re.I)


def _unlabelled(seg: str) -> dict:
    """Nature and address from a call listed as plain lines: nature, then 'location - address' or address."""
    lines = [ln.strip(" |") for ln in seg.split("\n")]
    lines = [ln for ln in lines if ln and not _RL_NOISE.match(ln) and not ln.startswith("[[")][:3]
    if not lines or len(lines[0]) > 80 or re.search(r"\d{3,}", lines[0]):
        return {}
    f = {"nature": lines[0]}
    if len(lines) > 1 and not _RL_SHORT.search(lines[1]) and not _RL_DATE.search(lines[1]):
        a = lines[1]
        if re.search(r"withheld", a, re.I):
            return f
        if " - " in a and re.search(r"\d", a.split(" - ", 1)[1]):
            f["location"], a = a.split(" - ", 1)
        f["address"] = a[:160]
    return f


def _parse_short_run_log(text: str) -> list[dict]:
    """Run logs on the newer template: a short date with no year ('Tue, Dec 22 @ 14:39'), the nature on
    the next line and the address (or 'Withheld Due to Medical') on the line after."""
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("America/New_York"))
    dates = list(_RL_SHORT.finditer(text))
    out, seen = [], set()
    for i, m in enumerate(dates):
        seg = text[m.end(): dates[i + 1].start() if i + 1 < len(dates) else m.end() + 300]
        f = _unlabelled(seg)
        if not f.get("nature"):
            continue
        year = now.year
        try:
            mon = datetime.strptime(m.group(1), "%b").month
            if datetime(year, mon, int(m.group(2)), tzinfo=now.tzinfo) > now.replace(hour=23, minute=59):
                year -= 1                                   # a December call read in January
        except ValueError:
            continue
        rec = {"month": m.group(1), "day": int(m.group(2)), "year": year, "hour": int(m.group(3)),
               "minute": int(m.group(4)), "nature": f["nature"], "location": f.get("location", ""),
               "address": f.get("address", ""), "city": "", "cross": "", "details": [],
               "when": f"{m.group(1)}, {m.group(2)} {year} @ {m.group(3)}:{m.group(4)}"}
        rec.update({x: trim_site(rec[x]) for x in ("nature", "location", "address", "city", "cross")})
        if not rec["nature"]:
            continue
        k = (m.group(0), rec["nature"].lower(), rec["address"].lower())
        if k not in seen:
            seen.add(k)
            out.append(rec)
    return out


def run_log_time(rec: dict) -> float | None:
    from zoneinfo import ZoneInfo
    for fmt in ("%B", "%b"):
        try:
            mon = datetime.strptime(rec["month"][:9] if fmt == "%B" else rec["month"][:3], fmt).month
            return datetime(rec["year"], mon, rec["day"], rec["hour"], rec["minute"],
                            tzinfo=ZoneInfo("America/New_York")).timestamp()
        except ValueError:
            continue
    return None


def run_log_state(rec: dict) -> str:
    blob = " ".join([rec.get("city", ""), rec.get("address", ""), rec.get("location", "")])
    return "DE" if re.search(r",?\s*DE\b|\bDE\s*19\d{3}", blob) else "MD" if re.search(r",?\s*MD\b|\b21\d{3}\b", blob) \
        else "VA" if re.search(r",?\s*VA\b|\b23\d{3}\b", blob) else ""


_ROAD_WORD = re.compile(r"(?:rd|road|st|street|ave|avenue|ln|lane|dr|drive|hwy|highway|blvd|way|ct|court|pike|"
                        r"pl|place|cir|circle|ter|trl|trail|pkwy|run|landing rd|church rd|neck rd|school rd|mill rd)\b")


def run_log_town(rec: dict, default_county: str, site_state: str = "") -> tuple[str, str]:
    """(town, county) of a run-log call, from its town, address or location; ('', default) if none.
    Town names repeat across state lines (Georgetown MD and DE), so a call with no state of its own
    is matched in the fire company's state."""
    from .places import TOWNS
    state = run_log_state(rec) or site_state
    de = {"New Castle", "Kent (DE)", "Sussex"}
    va = {"Accomack", "Northampton"}

    def ok(c):
        return not state or (state == "DE") == (c in de) and (state == "VA") == (c in va)
    norm = lambda s: " " + " ".join(re.sub(r"[^a-z ]", " ", s.lower().replace("saint ", "st ")).split()) + " "
    for part in (rec.get("city", ""), rec.get("address", ""), rec.get("location", "")):
        if not part:
            continue
        t = norm(part)
        best = None
        for c in [default_county] + [x for x in TOWNS if x != default_county]:
            if c not in TOWNS or not ok(c):
                continue
            for name in TOWNS[c]:
                k = norm(name)
                start = 0
                while (pos := t.find(k, start)) >= 0:
                    start = pos + 1
                    if _ROAD_WORD.match(t[pos + len(k):]):      # "Townsend Rd" is a road, not Townsend
                        continue
                    if best is None or pos + len(k) > best[0] or (pos + len(k) == best[0] and len(k) > best[3]):
                        best = (pos + len(k), name, c, len(k))
        if best:
            return best[1], best[2]
    if state:          # the company's state can be wrong (a DE call on a site filed as MD): try every county
        found = run_log_town(rec, default_county, "") if not run_log_state(rec) else ("", default_county)
        if found[0]:
            return found
    return "", default_county


# fire companies' true home towns, where the automatic search guessed wrong
RUN_LOG_HOME = {
    "hurlockvfc.org": ("Dorchester", "MD", "Hurlock"),        # was filed as Chester, Queen Anne's
    "evfd75.com": ("Sussex", "DE", "Ellendale"),              # was filed as Milton, Dorchester
}


class RunLogFeed(_Poller):
    """A fire company's public 'Live Run Log' page: date/time, nature, location and address of each call,
    with a map pin on each call's detail page. Medical calls on these pages list only the town."""
    every = 300

    def __init__(self, name: str, url: str, county: str, max_age_minutes: int = 120, state: str = "",
                 town: str = ""):
        super().__init__()
        host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0].lower()
        if host in RUN_LOG_HOME:                  # sites the automatic search filed under the wrong town
            county, state, town = RUN_LOG_HOME[host]
        self.town = town                      # the company's home town: where a call with no town goes
        from .places import fix_county
        fixed = fix_county(town, county) if town else county     # a site filed under the wrong county
        if fixed != county:
            county, state = fixed, ""                              # and its state follows the county
        self.name, self.url, self.county, self.max_age = name, url, county, max_age_minutes * 60
        self.state = state or ("DE" if county in ("New Castle", "Kent (DE)", "Sussex") else
                               "VA" if county in ("Accomack", "Northampton") else "MD")
        self.done: dict[str, str] = {}
        self._waited = False
        self.listed: set[tuple] = set()             # what the page listed at the last good look, and when that was
        self.listed_at = 0.0

    AHEAD = 3 * 3600                               # stamped further ahead than this: a wrong date, not a fast clock

    def just_went_out(self, row: tuple, rows: set) -> bool:
        """A call stamped ahead of the real time is taken as new only when the page itself shows it is: we looked
        a few minutes ago and it wasn't there, now it is there, newer than every call we knew, the rest of the log is still the
        one we knew, and it isn't an older entry whose time was changed."""
        if not self.listed or time.time() - self.listed_at > 3 * self.every + 60 or row in self.listed:
            return False
        known = [x[0] for x in rows if x in self.listed and x[0] < time.time() + self.AHEAD]
        if not known or row[0] < max(known):
            return False
        # (one that only fell off the bottom of the page is older than everything still on it)
        return not any(x[1:] == row[1:] and x not in rows and x[0] > min(known) for x in self.listed)

    async def fetch(self) -> list[Report]:
        import random
        if not self._waited:                       # spread the fire companies' sites over the poll interval
            self._waited = True
            await asyncio.sleep(random.uniform(0, self.every))
        base = re.match(r"https?://[^/]+", self.url).group(0)
        out = []
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": "DelmarvaEMSMap/1.0 (private dashboard)"}) as c:
            page = (await c.get(self.url)).text
            recs = [(run_log_time(rec), rec) for rec in parse_run_log(page)]
            rows = {(ts, rec["nature"], rec["address"]) for ts, rec in recs if ts}
            for ts, rec in recs:
                if not ts or time.time() - ts > self.max_age or ts - time.time() > self.AHEAD:
                    continue
                # ahead of the real time: shown (with the real time) only if it clearly just went out;
                # otherwise it waits until its own time comes
                if ts - time.time() > 60 and not self.just_went_out((ts, rec["nature"], rec["address"]), rows):
                    continue
                nature = rec["nature"]
                if nature.lower() in ("withheld", "stand by", "standby", "fire police", "assist", "drill", "duty officer"):
                    continue
                key = f"runlog:{self.name}:{int(ts)}:{nature}:{rec['address']}"
                if key in self.done:
                    continue
                city, county = run_log_town(rec, self.county, self.state)
                if not city and self.town:
                    city, county = self.town, self.county
                addr = re.sub(r"\s*,?\s*(?:DE|MD|VA)\s*\d{0,5}\s*$", "", rec["address"]).strip(" ,")
                if city and addr.lower().endswith(city.lower()):
                    addr = addr[: -len(city)].strip(" ,")
                street, xroad = addr, ""
                if re.search(r"\s+and\s+", addr, re.I):
                    street, xroad = [x.strip() for x in re.split(r"\s+and\s+", addr, 1, flags=re.I)]
                cross = rec["cross"].replace(",", " /")
                if not xroad and cross:
                    xroad = cross.split("/")[0].strip()
                place = rec["location"]
                if " - " in place:                       # "Wt Chipman - Harrington": business, then town
                    place = place.rsplit(" - ", 1)[0].strip()
                if city and place.lower() in (city.lower(), "") or re.fullmatch(r"[\d\s()-]+", place or ""):
                    place = ""
                lat = lon = None
                for det in (rec["details"] if street and _category_word(nature) != "medical" else []):
                    try:
                        d = (await c.get(det if det.startswith("http") else base + det)).text
                    except httpx.HTTPError:
                        continue
                    if rec["when"] not in " ".join(re.sub(r"<[^>]+>", " ", d).split()):
                        continue                         # that page is a different call
                    ll = re.search(r"(3[789]\.\d{4,})\s*,\s*(-7[5-7]\.\d{4,})", d)
                    if ll:
                        lat, lon = float(ll.group(1)), float(ll.group(2))
                    break
                f = {"nature": nature, "city": city, "street": street, "crossroad": xroad,
                     "landmark": place, "county": county}
                where = f"{street_name_only(street)} at {xroad}" if xroad and street else street_name_only(street)
                text = nature + (f" at {place}" if place else "") + (f", {where}" if where else "") \
                    + (f", {city}" if city else "")
                f["text"] = text
                self.done[key] = text
                out.append(Report("Calls", self.name, text, county=county, posted_at=ts, key=key,
                                  lat=lat, lon=lon, fields=f))
        if rows:
            self.listed, self.listed_at = rows, time.time()
        return out


def _category_word(nature: str) -> str:
    t = nature.lower()
    if any(w in t for w in ("crash", "collision", "accident", "vehicle", "mva")):
        return "crash"
    if any(w in t for w in ("fire", "smoke", "alarm", "gas", "hazmat", "rescue", "wires")):
        return "fire"
    return "medical"


def street_name_only(street: str) -> str:
    return re.sub(r"^\s*\d[\d-]*\s+", "", street).strip()


def _town(city: str) -> str:
    return city


def _known_town(text: str, county: str) -> str:
    """Last town of the county named in the text ('... St Michaels Saint Michaels, MD' -> 'St. Michaels')."""
    from .places import TOWNS
    t = " " + re.sub(r"[^a-z ]", " ", text.lower().replace("saint ", "st ")) + " "
    best, pos = "", -1
    for town in list(TOWNS.get(county, {})) + [n for c, ts in TOWNS.items() if c != county for n in ts]:
        key = " " + re.sub(r"[^a-z ]", " ", town.lower().replace("saint ", "st ")).replace("st  ", "st ") + " "
        key = " ".join(key.split())
        i = t.replace("  ", " ").rfind(" " + key + " ")
        if i > pos:
            best, pos = town, i
    return best or " ".join(text.split()[-2:]).title()


DEFAULT_RUN_LOGS = [{"name": "St. Michaels FD", "url": "https://www.stmichaelsfd.org/incidents", "county": "Talbot"}]


# --------------------------------------------------------- Bluesky (public posts)
class BlueskyFeed(_Poller):
    """New public posts from Bluesky accounts that post fire/rescue alerts (Bluesky's open public API,
    no key needed). Only posts that name a covered county or town are kept; the rest (Baltimore and
    the Western Shore, for Maryland Fire Alerts) are skipped."""
    every = 300
    API = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"

    def __init__(self, accounts: list[dict]):
        super().__init__()
        self.accounts = accounts
        from .places import TOWNS
        self.towns = sorted(((t, c) for c, ts in TOWNS.items() for t in ts if len(t) >= 5),
                            key=lambda tc: -len(tc[0]))

    def _place(self, text: str) -> str:
        """The covered county a post is about, or '' if none."""
        t = text.replace("’", "'")
        for c in COUNTIES:
            name = c.replace(" (DE)", "")
            if re.search(rf"\b{re.escape(name)}\s+(County|Co\.)", t, re.I):
                if name == "Kent":                       # Kent County, Maryland or Delaware
                    return "Kent (DE)" if re.search(r"\b(Delaware|DE|Dover)\b", t) else "Kent"
                return c
        if re.search(r"\b(Baltimore|Anne Arundel|Howard|Harford|Frederick|Carroll|Montgomery|Prince George)", t):
            return ""                                     # a Western Shore post naming a street like "Cambridge St"
        for town, c in self.towns:
            for m in re.finditer(rf"\b{re.escape(town)}\b", t):
                if not _ROAD_WORD.match(t[m.end():].lstrip().lower()):   # "Cambridge St" isn't Cambridge
                    return c
        return ""

    async def fetch(self) -> list[Report]:
        out = []
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "DelmarvaIncidentsNow/1.0"}) as c:
            for a in self.accounts:
                r = await c.get(self.API, params={"actor": a["handle"], "limit": 25, "filter": "posts_no_replies"})
                if r.status_code != 200:
                    log.warning("Bluesky %s: HTTP %s", a["handle"], r.status_code)
                    continue
                for item in r.json().get("feed", []):
                    if item.get("reason"):                # reposts of other accounts
                        continue
                    post = item.get("post") or {}
                    rec = post.get("record") or {}
                    text = rec.get("text", "")
                    county = self._place(text)
                    if not county:
                        continue
                    uri = post.get("uri", "")
                    rkey = uri.rsplit("/", 1)[-1]
                    out.append(Report("Bluesky", a.get("name") or a["handle"], text,
                                      url=f"https://bsky.app/profile/{a['handle']}/post/{rkey}", county=county,
                                      posted_at=_ts(rec.get("createdAt")), key=f"bsky:{uri}"))
                await asyncio.sleep(1)
        return out


class CivicAlertFeed(_Poller):
    """Town and county "Alert Center" notices (road closures, emergencies) from government websites built
    on CivicPlus, which all publish the same RSS feed. Follows each site's robots.txt and crawl delay."""
    every = 300
    UA = "DelmarvaIncidentsNow/1.0 (live incident map)"
    SITES = [  # (name, base address, county); sites without an Alert Center feed are skipped on their own
        ("Town of Easton", "https://eastonmd.gov", "Talbot"),
        ("Talbot County", "https://talbotcountymd.gov", "Talbot"),
        ("Queen Anne's County", "https://www.qac.org", "Queen Anne's"),
        ("Caroline County", "https://www.carolinemd.org", "Caroline"),
        ("Dorchester County", "https://dorchestercountymd.com", "Dorchester"),
        ("City of Cambridge", "https://www.choosecambridge.com", "Dorchester"),
        ("Kent County", "https://www.kentcounty.com", "Kent"),
        ("Wicomico County", "https://www.wicomicocounty.org", "Wicomico"),
        ("Town of Denton", "https://www.dentonmaryland.com", "Caroline"),
        ("Town of Centreville", "https://www.townofcentreville.org", "Queen Anne's"),
        ("Town of Chestertown", "https://www.chestertown.com", "Kent"),
        ("Town of St. Michaels", "https://stmichaelsmd.gov", "Talbot"),
    ]

    def __init__(self):
        super().__init__()
        self.allowed: dict[str, tuple[float, bool]] = {}

    async def _ok(self, c, base: str) -> bool:
        import urllib.robotparser
        got = self.allowed.get(base)
        if got and time.time() - got[0] < 86400:
            return got[1]
        ok = False
        try:
            r = await c.get(base + "/robots.txt")
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            ok = rp.can_fetch(self.UA, base + "/RSSFeed.aspx?ModID=63&CID=All-0")
        except Exception:
            ok = False
        self.allowed[base] = (time.time(), ok)
        return ok

    async def fetch(self) -> list[Report]:
        import html as _html
        import email.utils
        out = []
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": self.UA}) as c:
            for name, base, county in self.SITES:
                try:
                    if not await self._ok(c, base):
                        continue
                    r = await c.get(base + "/RSSFeed.aspx?ModID=63&CID=All-0")
                    if r.status_code != 200 or "<rss" not in r.text[:500]:
                        self.allowed[base] = (time.time(), False)        # no Alert Center here
                        continue
                    for item in re.findall(r"(?s)<item>(.*?)</item>", r.text):
                        g = lambda tag: _html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", (re.search(
                            rf"(?s)<{tag}>(.*?)</{tag}>", item) or [None, ""])[1])).strip()
                        title, desc = g("title"), re.sub(r"<[^>]+>", " ", g("description"))
                        when = g("pubDate")
                        ts = email.utils.parsedate_to_datetime(when).timestamp() if when else time.time()
                        if time.time() - ts > 24 * 3600:
                            continue
                        link = g("link") or base + "/AlertCenter.aspx"
                        out.append(Report("Alert", name, re.sub(r"\s+", " ", f"{title}: {desc}")[:900],
                                          url=link, county=county, posted_at=ts, key=f"civic:{link}:{title}"))
                except Exception as e:
                    log.debug("Alert Center %s: %s", base, e)
                await asyncio.sleep(10)                                   # crawl delay
        return out


class ScannerIntelFeed(_Poller):
    """Calls ScannerIntel has already transcribed from scanner feeds covering Delmarva counties
    (api.scannerintel.com, free tier: 250 events a day, 10-minute delay; their terms allow public display
    with attribution). Only the feeds for covered counties are asked for, and only events newer than the
    last one seen, so the daily allowance isn't spent on other states."""
    every = 180
    API = "https://api.scannerintel.com/v1"

    def __init__(self, key: str):
        super().__init__()
        self.key = key
        self.feeds: dict[str, dict] = {}         # feed_id -> {"name", "county"}
        self.feeds_at = 0.0
        self.since: dict[str, str] = {}
        self.blocked_until = 0.0
        from .places import TOWNS
        self.towns = sorted(((t, c) for c, ts in TOWNS.items() for t in ts if len(t) >= 5), key=lambda tc: -len(tc[0]))

    def _county(self, text: str, state: str) -> str:
        t = text.replace("’", "'")
        here = {"DE": {"New Castle", "Kent (DE)", "Sussex"}, "VA": {"Accomack", "Northampton"}}
        # only that state's own Delmarva counties (Fairfax County, VA was once taken for New Castle)
        ok = here.get(state) or set(COUNTIES) - here["DE"] - here["VA"]
        for c in COUNTIES:
            if c not in ok:
                continue
            name = c.replace(" (DE)", "")
            if re.search(rf"\b{re.escape(name)}\b", t, re.I):
                if name == "Kent":
                    return "Kent (DE)" if state == "DE" or re.search(r"\b(Delaware|DE|Dover)\b", t) else "Kent"
                return c
        for town, c in self.towns:
            if c in ok and re.search(rf"\b{re.escape(town)}\b", t, re.I):
                return c
        return ""

    async def _load_feeds(self, c):
        found = {}
        for st in ("MD", "DE", "VA"):
            r = await c.get(f"{self.API}/feeds", params={"state": st})
            if r.status_code != 200:
                log.warning("ScannerIntel feeds %s: HTTP %s %s", st, r.status_code, r.text[:120])
                continue
            data = r.json()
            for f in (data.get("feeds") if isinstance(data, dict) else data) or []:
                fid = f.get("id") or f.get("feed_id")
                fst = str(f.get("state") or f.get("state_code") or "").upper()[:2]
                if fst and fst != st:                 # the filter isn't always applied: same-named counties elsewhere
                    continue
                text = " ".join(str(f.get(k) or "") for k in ("name", "agency", "county", "description", "location", "city"))
                county = self._county(text, st)
                if fid and county:
                    found[fid] = {"name": f.get("name") or fid, "county": county}
        self.feeds, self.feeds_at = found, time.time()
        log.info("ScannerIntel: %d feeds cover Delmarva counties: %s", len(found),
                 ", ".join(f"{v['name']} ({v['county']})" for v in found.values())[:400])

    async def fetch(self) -> list[Report]:
        if time.time() < self.blocked_until:
            return []
        out = []
        async with httpx.AsyncClient(timeout=25, headers={"Authorization": f"Bearer {self.key}",
                                                         "User-Agent": "DelmarvaIncidentsNow/1.0"}) as c:
            if not self.feeds_at or time.time() - self.feeds_at > 6 * 3600:
                await self._load_feeds(c)
            start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 20 * 60))   # just the last few calls at start
            for fid, f in self.feeds.items():
                r = await c.get(f"{self.API}/events", params={"feed_id": fid, "since": self.since.get(fid, start),
                                                              "limit": 50})
                if r.status_code == 429:                       # daily allowance used up: wait for midnight UTC
                    now = time.time()
                    self.blocked_until = now - now % 86400 + 86400 + 60
                    log.warning("ScannerIntel: daily allowance used up; back after midnight UTC")
                    break
                if r.status_code != 200:
                    log.warning("ScannerIntel events %s: HTTP %s", fid, r.status_code)
                    continue
                data = r.json()
                for e in (data.get("events") or data.get("data") or []) if isinstance(data, dict) else data:
                    ts = e.get("timestamp") or e.get("created_at")
                    if ts and ts > self.since.get(fid, ""):
                        self.since[fid] = ts
                    la, lo = e.get("lat"), e.get("lng")
                    if la is not None and lo is not None and not (37.0 < la < 39.9 and -76.6 < lo < -74.9):
                        continue                               # not on Delmarva
                    kind = str(e.get("incident_type") or "incident").replace("_", " ")
                    parts = [kind.capitalize(), e.get("narrative") or "",
                             f"Location: {e['location_raw']}" if e.get("location_raw") else "",
                             f"Units: {', '.join(e['units'])}" if e.get("units") else ""]
                    out.append(Report("ScannerIntel", f"ScannerIntel · {f['name']}", ". ".join(p for p in parts if p)[:900],
                                      county=f["county"], lat=e.get("lat"), lon=e.get("lng"), posted_at=_ts(ts),
                                      key=f"si:{e.get('id')}"))
                await asyncio.sleep(1)
        return out


class AlertMailFeed(_Poller):
    """County emergency alerts (Everbridge "Citizen Alert" and similar) that arrive by email in the map's
    mailbox. Reads only messages from the alert senders, read-only (nothing is marked read, moved or
    deleted), over Gmail's IMAP with an app password kept in the server's settings file."""
    every = 120
    ACCOUNT = re.compile(r"verification code|verify your|one[- ]time (?:code|pass)|security code|pass(?:word|code)|\bPIN\b|sign[- ]?in|log[- ]?in"
                         r"|confirm your|your (?:account|registration|subscription|profile)|welcome to|thank you for (?:signing|register|subscrib)", re.I)
    SENDERS = ("everbridge", "citizen alert", "alert@", "notification")

    def __init__(self, user: str, password: str, host: str = "imap.gmail.com"):
        super().__init__()
        self.user, self.password, self.host = user, password, host
        self._place = BlueskyFeed([])._place

    def _read(self) -> list[dict]:
        import email
        import email.header
        import email.utils
        import imaplib
        def dec(v):
            return "".join(t.decode(c or "utf-8", "replace") if isinstance(t, bytes) else t
                           for t, c in email.header.decode_header(v or ""))
        out = []
        m = imaplib.IMAP4_SSL(self.host, timeout=30)
        try:
            m.login(self.user, self.password)
            m.select("INBOX", readonly=True)
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - 86400))
            _, data = m.search(None, f'(SINCE {since} FROM "everbridge")')
            ids = (data[0] or b"").split()[-40:]
            for i in ids:
                _, msg = m.fetch(i, "(BODY.PEEK[])")
                raw = next((x[1] for x in msg if isinstance(x, tuple)), None)
                if not raw:
                    continue
                e = email.message_from_bytes(raw)
                body = ""
                for part in e.walk():
                    if part.get_content_type() == "text/plain" and not part.get_filename():
                        body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                        break
                if not body:
                    for part in e.walk():
                        if part.get_content_type() == "text/html":
                            html = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                            body = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script).*?</\1>", " ", html))
                            break
                body = re.sub(r"\s+", " ", body).strip()
                body = re.split(r"(?i)\b(to unsubscribe|manage your|you are receiving this|this message was sent)", body)[0]
                when = email.utils.parsedate_to_datetime(e["Date"]).timestamp() if e["Date"] else time.time()
                out.append({"id": e["Message-ID"] or f"{i}", "from": dec(e["From"]), "subject": dec(e["Subject"]),
                            "body": body[:1200], "time": when})
        finally:
            try:
                m.logout()
            except Exception:
                pass
        return out

    async def fetch(self) -> list[Report]:
        msgs = await asyncio.to_thread(self._read)
        out = []
        for msg in msgs:
            if time.time() - msg["time"] > 6 * 3600:
                continue
            frm = (msg["from"] + " " + msg["subject"]).lower()
            if not any(k in frm for k in self.SENDERS):
                continue
            if self.ACCOUNT.search(msg["subject"]) or self.ACCOUNT.search(msg["body"][:300]):
                continue                                   # sign-up codes and password mail are not alerts
            text = f"{msg['subject']}: {msg['body']}".strip(": ")
            county = self._place(msg["from"] + " " + text)
            if not county:
                continue
            org = re.sub(r"\s*<.*?>", "", msg["from"]).strip(' "') or "County alert"
            out.append(Report("Alert", org, text[:900], county=county, posted_at=msg["time"],
                              key=f"mail:{msg['id']}"))
        return out


def build_feeds(cfg: dict) -> list:
    feeds_cfg = cfg.get("feeds", {}) or {}
    counties = COUNTIES
    out = []
    ch = feeds_cfg.get("chart", {})
    if ch.get("enabled", True) and ch.get("url"):
        out.append(ChartFeed(ch["url"], counties))
    dd = feeds_cfg.get("deldot") or {}                # Delaware's three counties
    if dd.get("enabled", True):
        out.append(DelDotFeed(dd.get("url", "")))
    fb = feeds_cfg.get("facebook", {})
    if fb.get("enabled") and fb.get("access_token") and fb.get("pages"):
        out.append(FacebookPagesFeed(fb["access_token"], fb["pages"]))
    calls = feeds_cfg.get("calls_pages")
    if calls is None:                         # older config files: use the default calls page
        calls = [{"name": "Eastern Shore Undercover", "url": "https://www.easternshoreundercover.com/news-feed.htm"}]
    for cp in calls:
        out.append(CallsPageFeed(cp["name"], cp["url"], cp.get("max_age_minutes", 180)))
    run_logs = feeds_cfg.get("run_logs")
    run_logs = list(DEFAULT_RUN_LOGS if run_logs is None else run_logs)
    if feeds_cfg.get("find_run_logs", True):
        try:                                   # fire companies found by tools/find_runlogs.py on the server
            import json as _json
            from pathlib import Path as _P
            found = _P(__file__).with_name("run_logs.json")
            if found.exists():
                have = {re.sub(r"^https?://(www\.)?", "", r["url"]).split("/")[0].lower() for r in run_logs}
                for r in _json.loads(found.read_text()):
                    if re.sub(r"^https?://(www\.)?", "", r["url"]).split("/")[0].lower() not in have:
                        run_logs.append(r)
        except Exception as e:
            log.warning("run_logs.json not read: %s", e)
    for rl in run_logs:
        out.append(RunLogFeed(rl["name"], rl["url"], rl.get("county", "Talbot"), rl.get("max_age_minutes", 120),
                              rl.get("state", ""), rl.get("town", "")))
    # News sites are not used: only incident reports (dispatch logs, road agencies, radio, official alerts).
    # A news story can be old, from another place with the same name, or vague about where it happened.
    import os
    xc = feeds_cfg.get("x") or {}
    x_token = os.environ.get("X_BEARER_TOKEN") or xc.get("bearer_token", "")
    NEWS_OUTLETS = {"shorenewsbeacon", "shoreundercover"}          # news accounts: not used
    x_accounts = [a for a in (xc.get("accounts") or [{"username": "mcmup_msp", "name": "MD Center for Missing Persons",
                                                       "alerts": True}])
                  if str(a.get("username", "")).lower() not in NEWS_OUTLETS]
    if x_token and xc.get("enabled", True):
        out.append(XAccountsFeed(x_token, x_accounts))
    tt = feeds_cfg.get("tomtom_crashes") or {}
    tt_key = os.environ.get("TOMTOM_API_KEY") or (cfg.get("conditions") or {}).get("tomtom_api_key", "")
    if tt_key and tt.get("enabled", True):
        out.append(TomTomCrashFeed(tt_key, tt.get("every_minutes", 20)))
    pw = feeds_cfg.get("power_outages") or {}
    if pw.get("enabled", True):
        from .power import MarylandPowerFeed
        out.append(MarylandPowerFeed(pw.get("min_customers", 20), pw.get("every_minutes", 15)))
    here_key = os.environ.get("HERE_API_KEY", "")
    if here_key and (feeds_cfg.get("here_crashes") or {}).get("enabled", True):
        hc = feeds_cfg.get("here_crashes") or {}
        out.append(HereCrashFeed(here_key, hc.get("every_minutes", 20), hc.get("daily_cap", HereCrashFeed.DAILY_CAP)))
    if (feeds_cfg.get("alert_centers") or {}).get("enabled", True):
        out.append(CivicAlertFeed())                   # town/county Alert Center notices (Easton, etc.)
    si_key = os.environ.get("SCANNERINTEL_API_KEY", "")
    if si_key and (feeds_cfg.get("scannerintel") or {}).get("enabled", True):
        out.append(ScannerIntelFeed(si_key))           # transcribed scanner calls (ScannerIntel API)
    mail_user, mail_pass = os.environ.get("ALERT_MAIL_USER", ""), os.environ.get("ALERT_MAIL_PASSWORD", "")
    if mail_user and mail_pass:                        # county alert emails (Talbot Citizen Alert, etc.)
        out.append(AlertMailFeed(mail_user, mail_pass))
    bs = feeds_cfg.get("bluesky") or {}
    if bs.get("enabled", True):
        out.append(BlueskyFeed(bs.get("accounts") or [{"handle": "baltimorefirebot.bsky.social",
                                                         "name": "Maryland Fire Alerts"}]))
    nd = feeds_cfg.get("nextdoor", {})
    if nd.get("enabled") and nd.get("access_token"):
        out.append(NextdoorFeed(nd["access_token"], nd.get("base_url", ""), nd.get("areas", []),
                                nd.get("include_neighbor_posts", False)))
    return out
