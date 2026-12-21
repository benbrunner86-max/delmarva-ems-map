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
                    if r.source not in ("CHART", "Calls", "TomTom") and r.key in self.seen:
                        continue
                    self.seen.add(r.key)
                    if first and r.source not in ("CHART", "Calls", "TomTom"):
                        continue   # don't replay old social posts at startup
                    await queue.put(r)
            except Exception as e:
                log.warning("%s feed error: %s", type(self).__name__, e)
            first = False
            await asyncio.sleep(self.every)


# ------------------------------------------------------------------- CHART
class ChartFeed(_Poller):
    """Maryland CHART traffic incidents, filtered to the covered counties."""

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
        now_open, out = {}, []
        for row in rows:
            a = row.get("attributes", row) if isinstance(row, dict) else {}
            g = row.get("geometry") or {}
            low = {str(k).lower(): v for k, v in a.items()}
            county = str(low.get("county") or "")
            if county.lower().replace(" county", "") not in self.counties and not _county(county):
                continue
            etype = low.get("type")
            desc_l = str(low.get("description") or "").lower()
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
            if key not in self.open or self.open[key].lanes != r.lanes:
                out.append(r)
        # events that dropped out of the feed have ended
        for key, r in self.open.items():
            if key not in now_open:
                r.closed = True
                out.append(r)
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
            text = " ".join(str(w.get("location") or "").split())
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
            if key not in self.open or self.open[key].lanes != r.lanes:
                out.append(r)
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
                    if time.time() - ts > self.max_age:
                        continue
                    text = f"{title}. {desc}"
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


class RunLogFeed(_Poller):
    """A fire company's public 'Live Run Log' page (St. Michaels FD and similar fire-company sites):
    date/time, nature, location and address of each call, with a map pin on each call's detail page.
    Medical calls on these pages list only the town."""
    every = 120

    def __init__(self, name: str, url: str, county: str, max_age_minutes: int = 120):
        super().__init__()
        self.name, self.url, self.county, self.max_age = name, url, county, max_age_minutes * 60
        self.done: dict[str, str] = {}

    async def fetch(self) -> list[Report]:
        from zoneinfo import ZoneInfo
        base = re.match(r"https?://[^/]+", self.url).group(0)
        out = []
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": "DelmarvaEMSMap/1.0 (private dashboard)"}) as c:
            page = (await c.get(self.url)).text
            for block in re.split(r"<hr\s*/?>", page):
                h4 = re.search(r"<h4[^>]*>(.*?)</h4>", block, re.S)
                m = _RL_DT.search(_strip(h4.group(1))) if h4 else None
                if not m:
                    continue
                try:
                    ts = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)} {m.group(4)}:{m.group(5)}",
                                           "%B %d %Y %H:%M").replace(tzinfo=ZoneInfo("America/New_York")).timestamp()
                except ValueError:
                    continue
                if time.time() - ts > self.max_age:
                    continue
                fields = {k.strip().lower(): " ".join(_strip(v).split()) for k, v in
                          re.findall(r"<strong>\s*([A-Za-z ]+?)\s*:\s*</strong>\s*(.*?)(?:<br|</p)", block, re.S)}
                nature = fields.get("nature", "").strip()
                if not nature:
                    continue
                key = f"runlog:{self.name}:{m.group(0)}:{nature}"
                if key in self.done:
                    continue
                addr = fields.get("address", "")
                streets = _RL_STREET.findall(addr)
                street = streets[-1].strip() if streets else ""
                city = _known_town(fields.get("city", "") or addr or fields.get("location", ""), self.county)
                place = fields.get("location", "")
                for t in ("St Michaels", "Saint Michaels", "St. Michaels", city):
                    if t and place.lower().startswith(t.lower()):
                        place = place[len(t):].strip(" -")
                if place.lower() in ("", city.lower()):
                    place = ""
                cross = fields.get("cross streets", "")
                cross = " / ".join(re.sub(r"^[A-Za-z ]*?\d[\d-]*\s+", "", x).strip() for x in cross.split("/")) if cross else ""
                lat = lon = None
                det = re.search(r'href="(/incidents/detail/\d+)"', block)
                if det:
                    try:
                        d = (await c.get(base + det.group(1))).text
                        ll = re.search(r"(3[789]\.\d{4,})\s*,\s*(-7[5-7]\.\d{4,})", d)
                        if ll:
                            lat, lon = float(ll.group(1)), float(ll.group(2))
                    except httpx.HTTPError:
                        pass
                parts = [x for x in cross.split(" / ") if x] if cross else []
                if len(parts) >= 2:
                    street, xroad = parts[0], parts[1]
                else:
                    xroad = ""
                f = {"nature": nature, "city": _town(city), "street": street,
                     "crossroad": xroad,
                     "landmark": place, "county": self.county}
                where = f"{street_name_only(street)} at {xroad}" if xroad else street_name_only(street)
                text = nature + (f" at {place}" if place else "") + (f", {where}" if where else "") \
                    + (f", {city}" if city else "")
                f["text"] = text
                self.done[key] = text
                out.append(Report("Calls", self.name, text, county=self.county, posted_at=ts, key=key,
                                  lat=lat, lon=lon, fields=f))
        return out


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
    for rl in (DEFAULT_RUN_LOGS if run_logs is None else run_logs):
        out.append(RunLogFeed(rl["name"], rl["url"], rl.get("county", "Talbot"), rl.get("max_age_minutes", 120)))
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
    nd = feeds_cfg.get("nextdoor", {})
    if nd.get("enabled") and nd.get("access_token"):
        out.append(NextdoorFeed(nd["access_token"], nd.get("base_url", ""), nd.get("areas", []),
                                nd.get("include_neighbor_posts", False)))
    return out
