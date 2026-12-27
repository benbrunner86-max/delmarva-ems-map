"""Moderator bot for the Delmarva Incidents Now YouTube live chat. Run with:  python -m modbot

Uses the official YouTube API and the sign-in the daily Short already uses (tools/set_youtube.sh).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import yaml

from . import tornado
from .rules import LABELS, Rules

log = logging.getLogger("modbot")
API = "https://www.googleapis.com/youtube/v3/"
COST = {"read": 5, "write": 20, "lookup": 1}
HOME = Path(os.environ.get("MODBOT_DIR") or Path.home())
KEEP_FOR_TORNADOES = 1000         # units chat reading may never use: 50 tornado messages
TORNADO_FIRST = 2500              # during a warning, moderation pauses below this many units
LOCAL = Path(os.environ.get("MODBOT_CONFIG") or "/etc/delmarva-modbot.yaml")


def load_settings() -> dict:
    cfg = yaml.safe_load((Path(__file__).parent / "settings.yaml").read_text())
    if LOCAL.exists():
        for k, v in (yaml.safe_load(LOCAL.read_text()) or {}).items():
            cfg[k] = {**cfg[k], **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v
    cfg["welcome"] = " ".join(str(cfg["welcome"]).split())
    if len(cfg["welcome"]) > 200:
        raise SystemExit(f"The welcome message is {len(cfg['welcome'])} characters; YouTube allows 200.")
    return cfg


class ApiError(Exception):
    def __init__(self, status, reason, text):
        super().__init__(f"{status} {reason}: {text[:200]}")
        self.status, self.reason = status, reason


class Quota:
    """Counts what today's calls cost, so the bot never runs out before YouTube's midnight-Pacific reset."""
    def __init__(self, daily, state):
        self.daily, self.state = daily, state

    @staticmethod
    def _now():
        return dt.datetime.now(ZoneInfo("America/Los_Angeles"))

    def _roll(self):
        day = self._now().strftime("%Y-%m-%d")
        if self.state.get("quota_day") != day:
            self.state.update(quota_day=day, quota_used=0)

    def spend(self, kind):
        self._roll()
        self.state["quota_used"] += COST[kind]

    def exhausted(self):
        self._roll()
        self.state["quota_used"] = self.daily

    @property
    def left(self):
        self._roll()
        return self.daily - self.state["quota_used"]

    @property
    def seconds_left(self):
        n = self._now()
        midnight = dt.datetime.combine(n.date() + dt.timedelta(days=1), dt.time(), n.tzinfo)
        return max(60.0, midnight.timestamp() - n.timestamp())


def next_wait(quota: Quota, cfg: dict, active: bool) -> float:
    """Seconds until the next read: fast while people chat, slow when quiet, slower still if units run low."""
    secs = quota.seconds_left
    # set aside: each remaining welcome, looking up the broadcast, and up to 25 deletions
    welcomes = secs / 60 / cfg["welcome_every_minutes"] * COST["write"]
    spare = quota.left - welcomes - secs / 600 - 25 * COST["write"] - KEEP_FOR_TORNADOES
    if spare < COST["read"]:
        return min(secs, 1800.0)
    steady = secs * COST["read"] / spare                        # reading at this pace uses exactly what's left
    quiet = max(cfg["quiet_seconds"], steady)
    # fast reads are allowed while enough remains to keep the quiet pace for the rest of the day
    if active and spare > secs / cfg["quiet_seconds"] * COST["read"]:
        return float(cfg["fast_seconds"])
    return max(cfg["fast_seconds"], steady) if active else quiet


class Bot:
    def __init__(self, cfg, practice=False, token=None, second_look=None, http=None):
        self.cfg, self.practice = cfg, practice
        self.rules = Rules(cfg)
        self.ai = second_look
        self.get_token = token
        self.http = http or httpx.AsyncClient(timeout=30)
        self.state_file, self.log_file = HOME / "modbot-state.json", HOME / "modbot-log.jsonl"
        try:
            self.state = json.loads(self.state_file.read_text())
        except Exception:
            self.state = {}
        self.quota = Quota(cfg["daily_quota"], self.state)
        self.tok, self.tok_at = None, 0.0
        self.chat = self.page = None
        self.chat_checked = self.last_message = 0.0
        self.min_wait = 0.0
        self.tornado_now = False
        self.seen: dict[str, None] = {}

    def save(self):
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state))
        tmp.replace(self.state_file)

    async def api(self, method, path, kind, **kw):
        if self.tok is None or time.time() - self.tok_at > 3000:
            self.tok, self.tok_at = await asyncio.to_thread(self.get_token), time.time()
        self.quota.spend(kind)
        r = await self.http.request(method, API + path, headers={"Authorization": f"Bearer {self.tok}"}, **kw)
        if r.status_code >= 400:
            try:
                reason = r.json()["error"]["errors"][0]["reason"]
            except Exception:
                reason = ""
            if r.status_code == 401:
                self.tok = None
            if reason in ("quotaExceeded", "dailyLimitExceeded"):
                self.quota.exhausted()
            raise ApiError(r.status_code, reason, r.text)
        return r.json() if r.content else {}

    async def find_chat(self):
        """The chat of the broadcast that's live now (checked again every 10 minutes)."""
        self.chat_checked = time.time()
        d = await self.api("GET", "liveBroadcasts", "lookup",
                           params={"part": "snippet", "broadcastStatus": "active", "broadcastType": "all", "maxResults": 5})
        live = [i for i in d.get("items", []) if i["snippet"].get("liveChatId")]
        live.sort(key=lambda i: i["snippet"].get("actualStartTime") or "", reverse=True)
        chat = live[0]["snippet"]["liveChatId"] if live else None
        if chat != self.chat:
            log.info("Watching the chat of: %s", live[0]["snippet"]["title"]) if live else log.info("No live broadcast right now")
            self.chat, self.page = chat, None

    async def welcome(self):
        if time.time() - self.state.get("last_welcome", 0) < self.cfg["welcome_every_minutes"] * 60:
            return
        if not self.practice:
            await self.api("POST", "liveChat/messages", "write", params={"part": "snippet"},
                           json={"snippet": {"liveChatId": self.chat, "type": "textMessageEvent",
                                             "textMessageDetails": {"messageText": self.cfg["welcome"]}}})
        self.state["last_welcome"] = time.time()
        log.info("%s the welcome message", "Would post" if self.practice else "Posted")

    async def read(self):
        params = {"part": "id,snippet,authorDetails", "liveChatId": self.chat, "maxResults": 200}
        if self.page:
            params["pageToken"] = self.page
        d = await self.api("GET", "liveChat/messages", "read", params=params)
        self.page = d.get("nextPageToken")
        self.min_wait = d.get("pollingIntervalMillis", 0) / 1000
        if d.get("offlineAt"):
            self.chat = None
        fresh = []
        for m in d.get("items", []):
            s, a = m["snippet"], m.get("authorDetails", {})
            if m["id"] in self.seen or s["type"] not in ("textMessageEvent", "superChatEvent"):
                continue
            self.seen[m["id"]] = None
            if a.get("isChatOwner"):
                continue
            self.last_message = time.time()
            if a.get("isChatModerator") and self.cfg["exempt_moderators"]:
                continue
            text = (s.get("textMessageDetails") or {}).get("messageText") or (s.get("superChatDetails") or {}).get("userComment") or ""
            if text:
                fresh.append((m["id"], a.get("displayName", ""), text))
        while len(self.seen) > 2000:
            self.seen.pop(next(iter(self.seen)))
        return fresh

    async def moderate(self, messages):
        passed = []
        for mid, who, text in messages:
            hit = self.rules.check(text)
            if hit:
                await self.remove(mid, who, text, hit[0], hit[1])
            else:
                passed.append((mid, who, text))
        for i in range(0, len(passed), 15):
            group = passed[i:i + 15]
            flags = await self.ai.check([t for _, _, t in group]) if self.ai else {}
            for n, rule in flags.items():
                if self.cfg["rules"].get(rule, True):
                    await self.remove(*group[n], rule, "AI")

    async def remove(self, mid, who, text, rule, why):
        result = "practice"
        if not self.practice:
            for attempt in range(3):
                try:
                    await self.api("DELETE", "liveChat/messages", "write", params={"id": mid})
                    result = "deleted"
                    break
                except (ApiError, httpx.TransportError) as e:
                    result = f"failed: {e}"
                    if isinstance(e, ApiError) and e.status in (403, 404):
                        break
                    await asyncio.sleep(attempt + 1)
        log.info("%s (%s)", result if result != "practice" else "Would delete", LABELS[rule])
        with self.log_file.open("a") as f:
            f.write(json.dumps({"at": time.time(), "who": who, "text": text, "rule": rule, "why": why, "result": result}) + "\n")
        os.chmod(self.log_file, 0o600)

    def prune_log(self):
        """Keeps the record of deleted messages only for keep_log_days."""
        if self.log_file.exists():
            cut = time.time() - self.cfg["keep_log_days"] * 86400
            keep = [ln for ln in self.log_file.read_text().splitlines() if json.loads(ln)["at"] > cut]
            self.log_file.write_text("".join(ln + "\n" for ln in keep))

    async def step(self) -> float:
        """One round; returns how long to wait before the next."""
        if self.quota.left < COST["read"] + KEEP_FOR_TORNADOES:
            log.warning("Today's YouTube allowance is used up; back after midnight Pacific")
            return min(self.quota.seconds_left + 60, 1800)
        if self.tornado_now and self.quota.left < TORNADO_FIRST:
            return 30                       # units are short during a warning: they go to the warning, chat waits
        if time.time() - self.chat_checked > (600 if self.chat else 300):
            await self.find_chat()
        if not self.chat:
            return 300
        await self.moderate(await self.read())
        if self.chat and not self.tornado_now:              # no welcome message in the middle of a warning
            await self.welcome()
        active = time.time() - self.last_message < self.cfg["stay_fast_minutes"] * 60
        return max(self.min_wait, next_wait(self.quota, self.cfg, active))

    async def say(self, text):
        """Posts one chat message, trying again if YouTube is busy."""
        for attempt in range(5):
            try:
                return await self.api("POST", "liveChat/messages", "write", params={"part": "snippet"},
                                      json={"snippet": {"liveChatId": self.chat, "type": "textMessageEvent",
                                                        "textMessageDetails": {"messageText": text}}})
            except (ApiError, httpx.TransportError) as e:
                if isinstance(e, ApiError) and e.reason in ("quotaExceeded", "liveChatEnded", "liveChatNotFound") or attempt == 4:
                    raise
                await asyncio.sleep(2 * (attempt + 1))

    async def tornado_step(self):
        """Posts each new Tornado Warning in full, each weather service update as soon as it's out, and an
        estimated position in between. What was posted is saved: a restart doesn't repeat or skip messages."""
        done = self.state.setdefault("tornado", {})
        warnings = await tornado.active(self.http)
        self.tornado_now = bool(warnings)
        for w in warnings:
            d, now = done.get(w["key"]), time.time()
            if w["expiring"]:                         # "will be allowed to expire": never news to take shelter for
                if d:
                    d.update(id=w["id"], todo=[], track=None, gone=0)
                continue
            if not d or d["id"] != w["id"]:                       # new or updated: the newest facts replace what's unsent
                d = done[w["key"]] = {"id": w["id"], "at": now, "todo": tornado.messages(w), "counties": w["counties"],
                                      "track": tornado.motion(w["params"]), "spot_at": now, "gone": 0}
                log.info("Tornado Warning for %s", ", ".join(w["counties"]))
            elif not d["todo"] and d.get("track") and now - d.get("spot_at", 0) >= self.cfg["tornado_position_minutes"] * 60:
                d["spot_at"] = now
                spot = tornado.estimate(d["track"], now)
                d["todo"] = [spot] if spot else []
            d["gone"] = 0
            await self.send_tornado(d)
        # over: gone from the weather service's list for a full minute, and nothing else covers those counties
        here = {w["key"] for w in warnings}
        still = {c for w in warnings for c in w["counties"]}
        for key, d in list(done.items()):
            if key in here or d.get("over"):
                if d.get("over") and time.time() - d["at"] > 86400:
                    del done[key]
                continue
            d["gone"] = d.get("gone", 0) + 1
            if d["gone"] >= 6:
                left = [c for c in d.get("counties", []) if c not in still]
                d.update(over=True, todo=[tornado.over(left)] if left and time.time() - d["at"] < 3 * 3600 else [])
                await self.send_tornado(d)

    async def send_tornado(self, d):
        if self.practice:
            if d["todo"]:
                log.info("Would post: %s", " | ".join(d["todo"]))
            d["todo"] = []
            return
        if d["todo"] and not self.chat:
            await self.find_chat()
        while d["todo"] and self.chat:
            await self.say(d["todo"][0])
            d["todo"].pop(0)
            self.save()
            await asyncio.sleep(.5)

    async def watch_tornadoes(self):
        while True:
            try:
                if self.cfg["tornado_warnings"]:
                    await self.tornado_step()
                    self.save()
            except ApiError as e:
                log.warning("Tornado message not posted yet: %s", e)
                if e.status in (403, 404):
                    self.chat = self.page = None                  # the broadcast may have changed: look it up again
            except Exception as e:
                log.warning("Tornado check failed: %s: %s", type(e).__name__, e)
            pending = any(d["todo"] or 0 < d.get("gone", 0) < 6 for d in self.state.get("tornado", {}).values())
            await asyncio.sleep(10 if self.tornado_now or pending else 15)

    async def run(self):
        await asyncio.gather(self.moderate_forever(), self.watch_tornadoes())

    async def moderate_forever(self):
        log.info("Moderator bot started%s", " in practice mode: nothing is posted or deleted" if self.practice else "")
        pruned = 0.0
        while True:
            try:
                if time.time() - pruned > 86400:
                    self.prune_log()
                    pruned = time.time()
                wait = await self.step()
            except ApiError as e:
                log.warning("YouTube: %s", e)
                if e.status in (400, 403, 404):               # chat ended, or the page token went stale: start over
                    self.chat = self.page = None
                wait = 60
            except Exception as e:
                log.warning("Problem: %s", e)
                wait = 60
            self.save()
            await asyncio.sleep(wait)
