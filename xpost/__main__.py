"""Posts new calls, alerts, road work and the daily forecast Short to X through Buffer.

    python3 -m xpost            run (XPOST_PRACTICE=1: only write down what it would post)
    python3 -m xpost review     the latest posts, or would-be posts
    python3 -m xpost preview    what it would say about everything on the map right now
    python3 -m xpost check      test the Buffer key and find the X account
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import math
import os
import re
import sys
import time
from pathlib import Path

import httpx

from . import text as T

log = logging.getLogger("xpost")
DATA = Path(os.environ.get("XPOST_DIR", "/var/lib/delmarva"))
STATE, LOG = DATA / "xpost-state.json", DATA / "xpost-log.jsonl"
MAP = os.environ.get("XPOST_MAP", "http://localhost:8080/events")
SHORTS = Path(os.environ.get("SHORTS_DIR") or DATA / "shorts")
HANDLE = os.environ.get("XPOST_HANDLE", "dmvincidentnow").lower()
PRACTICE = os.environ.get("XPOST_PRACTICE", "1") != "0"
DAY_MAX, CALL_MAX, GAP = 30, 14, 120          # posts a day; of those, calls; seconds between posts (warnings don't wait)
SETTLE = 120                                  # a call waits this long, so the same one from several companies is one post
ROAD_HOURS = (7, 12, 16)                      # road posts, on weekdays
URGENT = re.compile(r"^(Tornado|Severe Thunderstorm|Flash Flood|Hurricane|Extreme Wind|Storm Surge) Warning$")
SKIP = re.compile(r"Small Craft|Statement|Hazardous Seas|Air Quality|Dense Fog|Frost|Rip Current|Beach Hazards")


class Buffer:
    URL = "https://api.buffer.com"

    def __init__(self, key: str):
        self.key, self.channel = key, ""

    async def ask(self, query: str, **variables) -> dict:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(self.URL, json={"query": query, "variables": variables}, headers={"Authorization": f"Bearer {self.key}"})
        if r.status_code != 200:
            raise RuntimeError(f"Buffer answered {r.status_code}")
        d = r.json()
        if d.get("errors"):
            raise RuntimeError("Buffer: " + str(d["errors"][0].get("message"))[:200])
        return d["data"]

    async def find(self) -> str:
        """The X account to post to. Only this one, never another account in the same Buffer."""
        for o in (await self.ask("query { account { organizations { id } } }"))["account"]["organizations"]:
            q = "query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id name service } }"
            for ch in (await self.ask(q, o=o["id"]))["channels"]:
                if ch["service"] == "twitter" and ch["name"].lower().lstrip("@") == HANDLE:
                    self.channel = ch["id"]
        return self.channel

    async def post(self, text: str):
        if not self.channel and not await self.find():
            raise RuntimeError(f"@{HANDLE} isn't connected in this Buffer account")
        q = ("mutation($input: CreatePostInput!) { createPost(input: $input) { __typename ... on PostActionSuccess { post { id } } "
             "... on MutationError { message } } }")
        r = (await self.ask(q, input={"channelId": self.channel, "text": text, "schedulingType": "automatic", "mode": "shareNow"}))["createPost"]
        if r["__typename"] != "PostActionSuccess":
            raise RuntimeError("Buffer refused: " + str(r.get("message"))[:200])


def miles(a, b) -> float:
    if None in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
        return 0 if a.get("town") == b.get("town") else 99
    return math.hypot((a["lat"] - b["lat"]) * 69, (a["lon"] - b["lon"]) * 54)


class Poster:
    def __init__(self, sender=None):
        self.sender = sender
        try:
            self.s = json.loads(STATE.read_text())
        except (OSError, ValueError):
            self.s = {}
        self.fresh = not self.s                 # the very first run: what's already on the map is not news
        for k, v in (("done", {}), ("calls", []), ("day", ""), ("n", 0), ("ncalls", 0), ("last", 0), ("roads", {}), ("road_slot", "")):
            self.s.setdefault(k, v)
        self.map: dict = {}

    def save(self):
        now = time.time()
        self.s["done"] = {k: t for k, t in self.s["done"].items() if now - t < 4 * 86400}
        self.s["roads"] = {k: t for k, t in self.s["roads"].items() if now - t < 14 * 86400}
        self.s["calls"] = [c for c in self.s["calls"] if now - c["at"] < 3 * 3600]
        tmp = STATE.with_suffix(".tmp"); tmp.write_text(json.dumps(self.s)); tmp.replace(STATE)

    async def send(self, text: str, what: str, urgent=False) -> bool:
        now, today = time.time(), dt.datetime.now(T.TZ).date().isoformat()
        if self.s["day"] != today:
            self.s.update(day=today, n=0, ncalls=0)
        if not urgent and (now - self.s["last"] < GAP or self.s["n"] >= DAY_MAX):
            return False                        # its turn comes on a later pass, if it's still news then
        if self.sender:
            await self.sender.post(text)
        self.s["n"] += 1; self.s["last"] = now
        with LOG.open("a") as f:
            f.write(json.dumps({"at": now, "what": what, "sent": bool(self.sender), "text": text}) + "\n")
        log.info("%s %s: %s", "Posted" if self.sender else "Would post", what, text.replace("\n", " | "))
        return True

    # ---- what's news right now ----
    def alerts(self, now: float):
        """New warnings, watches and advisories, one post an event; a longer or wider one is news again after 6 hours."""
        groups: dict[tuple, list] = {}
        for a in (self.map.get("conditions") or {}).get("alerts") or []:
            if SKIP.search(a["event"]) or (a.get("marine") and not re.search(r"(Gale|Storm|Hurricane|Tornado).*Warning", a["event"])):
                continue
            groups.setdefault((a["event"], bool(a.get("marine"))), []).append(a)
        for (event, marine), g in groups.items():
            if URGENT.match(event):              # each of these is its own post
                for a in g:
                    yield f"wx:{a['id']}", event, [a], True
                continue
            areas = {(c, event) for a in g for c in (a.get("counties") or [a.get("where") or ""])}
            new = [a for a in g if any(now - self.s["done"].get(f"wxa:{event}:{c}", 0) > 12 * 3600 for c in (a.get("counties") or [a.get("where") or ""]))]
            if new:
                yield [f"wxa:{e}:{c}" for c, e in areas], event, g, False

    def call(self, now: float):
        for i in self.map.get("incidents") or []:
            k = "call:" + str(i["id"])
            age = now - (i.get("first_called") or 0)
            if k in self.s["done"] or age > 45 * 60 or i.get("phase") == "cleared":
                continue
            first = self.s["done"].get("seen:" + k)
            if not first:
                self.s["done"]["seen:" + k] = now
                continue
            if now - first < SETTLE:
                continue
            p = T.call_post(i)
            tagk = (T.call_kind(i) or ("",))[0]
            same = any(c["tag"] == tagk and now - c["at"] < 90 * 60 and miles(c, i) < 15 for c in self.s["calls"])
            if not p or same:                    # nothing to post, or the same event listed by a neighboring company
                self.s["done"][k] = now
                continue
            yield k, i, tagk, p

    def roads(self, local: dt.datetime):
        slot = next((f"{local:%Y-%m-%d}-{h}" for h in ROAD_HOURS if h <= local.hour < h + 2), "")
        if not slot or slot == self.s["road_slot"] or local.weekday() > 4:
            return None
        rows = [r for r in (self.map.get("conditions") or {}).get("roadwork") or [] if T.state(r.get("county", ""))
                and not old(r, local.date())]
        rows.sort(key=lambda r: (self.s["roads"].get(str(r["id"]), 0), {"closure": 0, "flood": 1, "weather": 2}.get(r.get("kind"), 3)))    # not mentioned lately first
        hello = {7: "Before you head out: road work on Delmarva", 12: "Midday road check on Delmarva", 16: "Drive home check: road work on Delmarva"}
        if any(r.get("kind") in ("flood", "weather") or "flood" in str(r.get("where")).lower() for r in rows[:3]):
            hello = {7: "Before you head out: road trouble on Delmarva", 12: hello[12], 16: "Drive home check: road trouble on Delmarva"}
        return slot, rows[:3], hello[int(slot.rsplit("-", 1)[1])]

    async def look(self):
        now, local = time.time(), dt.datetime.now(T.TZ)
        if self.fresh and self.map.get("conditions") and "incidents" in self.map:
            for keys, *_ in self.alerts(now):
                for k in keys if isinstance(keys, list) else [keys]:
                    self.s["done"][k] = now
            for i in self.map["incidents"]:
                self.s["done"]["call:" + str(i["id"])] = now
            for a in self.map["conditions"].get("public_alerts") or []:
                self.s["done"]["pub:" + a["title"] + str(a.get("text"))[:40]] = now
            self.fresh = False
        for keys, event, g, urgent in list(self.alerts(now)):
            keys = keys if isinstance(keys, list) else [keys]
            if all(k in self.s["done"] for k in keys) and urgent:
                continue
            if await self.send(T.alert_post(event, g), event, urgent):
                self.s["done"].update({k: now for k in keys})
        for a in (self.map.get("conditions") or {}).get("public_alerts") or []:
            k = "pub:" + a["title"] + str(a.get("text"))[:40]
            if k not in self.s["done"] and await self.send(T.public_post(a), a["title"], True):
                self.s["done"][k] = now
        f = SHORTS / f"{local:%Y-%m-%d}.posted"
        k = f"short:{local:%Y-%m-%d}"
        if k not in self.s["done"] and f.exists() and local.hour < 21:
            m = re.search(r"(https://\S+)\s+public at (\d+):(\d+) ([AP]M)", f.read_text())
            if m:
                h = int(m[2]) % 12 + (12 if m[4] == "PM" else 0)
                if (local.hour, local.minute) >= (h, int(m[3]) + 3 if int(m[3]) < 57 else 59) and \
                        await self.send(T.short_post(m[1], local.date()), "daily Short"):
                    self.s["done"][k] = now
        for k, i, tagk, p in self.call(now):          # one at a time: each looks at what was just posted
            if self.s["ncalls"] >= CALL_MAX and self.s["day"] == local.date().isoformat():
                break
            if await self.send(p, "call"):
                self.s["ncalls"] += 1; self.s["done"][k] = now
                self.s["calls"].append({"at": now, "tag": tagk, "lat": i.get("lat"), "lon": i.get("lon"), "town": i.get("town")})
        r = self.roads(local)
        if r:
            p = T.roads_post(r[1], r[2])
            if not p:
                self.s["road_slot"] = r[0]
            elif await self.send(p, "roads"):
                self.s["road_slot"] = r[0]
                self.s["roads"].update({str(x["id"]): now for x in r[1]})
        self.save()

    def take(self, d: dict):
        """One message from the map: the whole board when connecting, then only what changed."""
        if d.get("incidents") is not None:
            self.map["incidents"] = d["incidents"]
        if d.get("rows") is not None and "incidents" in self.map:
            have = {i["id"]: i for i in self.map["incidents"]}
            have.update({i["id"]: i for i in d["rows"]})
            self.map["incidents"] = [have[k] for k in d.get("order") or list(have) if k in have]
        new = d.get("conditions")
        if new is None and "conditions" in self.map:
            new = dict(self.map["conditions"], **(d.get("changed") or {}))
        if new is not None:                                  # only what the posts use: the map shapes are large
            self.map["conditions"] = {"public_alerts": new.get("public_alerts") or [], "roadwork": new.get("roadwork") or [],
                                      "alerts": [{k: v for k, v in a.items() if k not in ("shapes", "rings", "track")}
                                                 for a in new.get("alerts") or []]}

    async def listen(self):
        """The map's own live feed: calls and conditions as they change."""
        while True:
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=None)) as c, c.stream("GET", MAP) as r:
                    async for line in r.aiter_lines():
                        if line.startswith("data:"):
                            d = json.loads(line[5:])
                            self.take(d)
                            del d
            except Exception as e:
                log.warning("The map's feed dropped (%s); trying again", type(e).__name__)
            await asyncio.sleep(10)

    async def run(self):
        asyncio.create_task(self.listen())
        bad = 0
        while True:
            await asyncio.sleep(20 if not bad else min(1800, 60 * 2 ** bad))
            if "conditions" not in self.map or "incidents" not in self.map:
                continue
            try:
                await self.look(); bad = 0
            except Exception as e:               # Buffer down or its limit reached: wait longer each time
                bad = min(bad + 1, 5); self.save()
                log.warning("Couldn't post: %s", e)


def old(r: dict, today: dt.date) -> bool:
    """Listed with an end date that has passed ('... until July 3, 2026')."""
    m = re.search(r"until\s+(?:[A-Z][a-z]{2,8},?\s+)?([A-Z][a-z]+ \d{1,2}, \d{4})", f"{r.get('where')} {r.get('detail')}")
    for f in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return bool(m) and dt.datetime.strptime(m[1], f).date() < today
        except ValueError:
            continue
    return False


async def once():
    p = Poster()
    t = asyncio.create_task(p.listen())
    for _ in range(40):
        await asyncio.sleep(.5)
        if "conditions" in p.map and "incidents" in p.map:
            break
    t.cancel()
    return p


async def preview():
    p = await once(); now = time.time(); out = []
    p.s.update(done={}, calls=[])
    out += [T.alert_post(e, g) for _, e, g, _ in p.alerts(now)]
    seen = []
    for i in p.map["incidents"]:
        k = T.call_kind(i)
        if k and not any(x[0] == k[0] and abs(x[1]["first_called"] - i["first_called"]) < 5400 and miles(x[1], i) < 15 for x in seen):
            seen.append((k[0], i)); out.append(T.call_post(i))
    rows = [r for r in p.map["conditions"].get("roadwork") or [] if not old(r, dt.datetime.now(T.TZ).date())]
    out.append(T.roads_post(rows[:3], "Before you head out: road work on Delmarva"))
    out.append(T.short_post("https://youtube.com/shorts/xxxxxxxxxxx", dt.datetime.now(T.TZ).date()))
    for o in out:
        print(f"--- {T.size(o or '')}\n{o}")
    print(len(seen), "calls of", len(p.map["incidents"]), "in 24 hours would be posts")


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    key, cmd = os.environ.get("BUFFER_API_KEY", ""), (sys.argv[1:] or ["run"])[0]
    if cmd == "review":
        for l in (LOG.read_text().splitlines() if LOG.exists() else [])[-12:]:
            d = json.loads(l); print(f"--- {T.clock(d['at'])} {'posted' if d['sent'] else 'practice'} ({d['what']})\n{d['text']}")
    elif cmd == "preview":
        asyncio.run(preview())
    elif cmd == "check":
        if not key:
            sys.exit("No Buffer key saved yet: sudo bash set-key.sh, then 8")
        ch = asyncio.run(Buffer(key).find())
        print(f"Ready: Buffer can post to @{HANDLE}." if ch else f"The key works, but @{HANDLE} isn't connected in that Buffer account.")
        sys.exit(0 if ch else 1)
    else:
        if not PRACTICE and not key:
            sys.exit("No Buffer key saved")
        log.info("Practice: nothing is posted" if PRACTICE else f"Posting to @{HANDLE}")
        asyncio.run(Poster(None if PRACTICE else Buffer(key)).run())


main()
