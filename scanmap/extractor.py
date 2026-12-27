"""Reads a transcript and decides what it means for the map.

With ANTHROPIC_API_KEY set, Claude reads each transmission alongside the
county's open incidents and decides: new incident, update to an existing one,
or chatter to ignore. It also judges "under control" and lingering traffic
impact. Without a key, a simpler keyword reader is used.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re

from .places import TOWNS

log = logging.getLogger(__name__)

SYSTEM = """You read radio transcripts from Fire/EMS dispatch on Maryland's Eastern Shore.
Transcripts come from speech-to-text and may contain errors; correct obvious mishearings of
local town and road names. Return ONLY a JSON object, no other text:

{
  "action": "new" | "update" | "ignore",
  "incident_id": "<id of the open incident this updates, if action is update>",
  "nature": "<short call type, e.g. 'Fall injury', 'Chest pain', 'MVA with injuries', 'Structure fire'>",
  "category": "medical" | "fire" | "crash" | "safety" | "other",
  "details": "<one short line of key facts, e.g. '78 y/o female, possible hip injury'>",
  "street": "<street address or block or intersection as spoken, else empty>",
  "town": "<town name>",
  "business": "<if the location is a business, office, store, school, church, government building or
               other named facility, its name, e.g. 'Walmart', 'Talbot County Courthouse'; empty for homes>",
  "cross_streets": "<for crashes: the road and the nearest cross street(s), e.g. 'Rt 50 at Rt 13' or
                    'Dover Rd between Rt 404 and Rt 16', else empty>",
  "landmark": "<for crashes: a nearby landmark if one is mentioned, e.g. 'near the Walmart',
               'by the Kent Narrows bridge', else empty>",
  "status": "active" | "under_control",
  "alarm": <for fires only: alarm number as an integer (1 for a first alarm or initial box/structure
            dispatch, 2 for "second alarm", 3 for "third alarm"...), else null>,
  "traffic_impact": true | false,
  "traffic_note": "<if traffic_impact, what is affected, e.g. 'Rt 50 EB right lane blocked for tow'>"
}

Rules:
- "new" = a dispatch for a new call. "update" = later traffic about an open incident listed below
  (match by location, units, or nature). "ignore" = radio checks, tones only, unit status with no
  incident, or anything you can't tie to an incident.
- status "under_control" when the transmission says situation/fire under control, knocked down,
  patient(s) transported and units in service/clearing, call cancelled, or units returning.
- traffic_impact true only if road effects will likely linger after the call ends: crashes on
  roadways, vehicles or debris in the road, lane/road closures, wires or trees down across a road,
  towing still underway, large fire apparatus blocking a road. Most medical calls at homes: false.
- For updates, leave fields empty that the transmission doesn't change.
- For crashes, always fill cross_streets when the transmission names a road plus a crossing road,
  mile marker or exit, and landmark when it names a business, bridge, school or other place.
- business: only when the transmission names the place (e.g. 'at the Dollar General', 'Easton
  Elementary'). Never guess one, and leave it empty for houses, apartments and roads.
- Alarms: set "alarm" when a fire is dispatched (usually 1) and whenever traffic upgrades it
  ("strike a second alarm", "go to the third alarm", "upgrade to a 2nd"). Never lower it.
- category "safety" = a public safety notice for an area rather than a single patient, fire or crash:
  police activity / avoid the area, shelter in place, evacuation, flooded or high-water roads,
  hazmat or gas leak with people told to stay away, a missing-person search area. nature should say
  what to do, e.g. 'Police activity, avoid the area', 'Evacuation in progress', 'Flooding, road closed'.
- Leave out patient names. Never put a person's name in details."""


_ORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}


def _alarm(t: str):
    m = re.search(r"\b(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th)[- ]alarm", t)
    return _ORD[m.group(1)] if m else None


def _keyword_extract(text: str, county: str, open_incidents: list[dict]) -> dict:
    t = text.lower()
    town = ""
    for name in TOWNS.get(county, {}):
        if name.lower() in t:
            town = name
            break
    under = any(k in t for k in ("under control", "knocked down", "in service", "cancel", "transporting"))
    crash = any(k in t for k in ("mva", "crash", "collision", "vehicle", "rollover"))
    fire = "fire" in t
    roadway = any(k in t for k in ("route", "rt ", "roadway", "lane", "blocked", "tow"))
    m = re.search(r"(\d+\s+block of [a-z0-9 .]+?(?:street|st|road|rd|avenue|ave|drive|dr|lane|ln|highway|hwy|way|boulevard|blvd))", t)
    m2 = re.search(r"(route \d+[a-z ]*?(?:at|and|near) (?:route \d+|[a-z ]+?))[,.]", t)
    street = (m.group(1) if m else (m2.group(1) if m2 else "")).title()

    # an update if it mentions the town of an open incident and sounds like status traffic
    if under or "on scene" in t or "patient" in t and "respond" not in t:
        for inc in open_incidents:
            if (town and inc.get("town") == town) or len(open_incidents) == 1:
                return {"action": "update", "incident_id": inc["id"],
                        "status": "under_control" if under else "active",
                        "traffic_impact": bool(crash and roadway and under),
                        "traffic_note": "Lane blockage possible" if crash and roadway else "",
                        "alarm": _alarm(t)}
        return {"action": "ignore"}
    if _alarm(t) and open_incidents and "respond" not in t:
        fires = [i for i in open_incidents if i.get("category") == "fire"] or open_incidents
        return {"action": "update", "incident_id": fires[-1]["id"], "alarm": _alarm(t), "status": "active"}
    if "respond" not in t and "dispatch" not in t:
        return {"action": "ignore"}
    nature = ("MVA" if crash else "Fire" if fire else "Medical call")
    cross = re.search(r"((?:route|rt\.?) ?\d+[a-z ]*?(?:at|and|near) (?:route |rt\.? ?)?[a-z0-9 ]+?)(?:[,.]|$)", t)
    biz = re.search(r"\b(?:at|inside|to) the ([a-z0-9' ]+?(?:store|market|general|walmart|school|church|library|college|office|hotel|motel|restaurant|plaza|center|centre|mall|bank|clinic|courthouse))\b", t)
    land = re.search(r"\b(?:near|in front of|by|across from) (the [a-z0-9' ]+?)(?:[,.]|$)", t)
    return {"action": "new", "nature": nature,
            "category": "crash" if crash else "fire" if fire else "medical",
            "details": (re.split(r"\bfor (?:an? )?", text, maxsplit=1, flags=re.I)[-1].strip(" .") or text)[:90], "street": street, "town": town, "status": "active",
            "business": biz.group(1).title() if biz else "",
            "cross_streets": cross.group(1).title() if (crash and cross) else "",
            "landmark": ("near " + land.group(1)) if (crash and land) else "",
            "traffic_impact": False, "traffic_note": "", "alarm": _alarm(t) or (1 if fire else None)}


class Extractor:
    def __init__(self, cfg: dict):
        self.model = (cfg or {}).get("model", "claude-haiku-5-5")
        self.client = None
        if os.environ.get("ANTHROPIC_API_KEY"):
            try:
                import anthropic
                self.client = anthropic.Anthropic()
            except ImportError:
                log.warning("anthropic package not installed; using keyword reader")
        self.groq_key = None if self.client else os.environ.get("GROQ_API_KEY")
        gm = (cfg or {}).get("groq_model")
        self.groq_models = [gm] if gm else ["openai/gpt-oss-20b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
        self.groq_model = self.groq_models[0]
        if self.groq_key:
            log.info("Reading calls with Groq (%s, free tier)", self.groq_model)
            self.client = "groq"
        if not self.client:
            log.info("No ANTHROPIC_API_KEY or GROQ_API_KEY — using the simpler keyword reader")

    async def _ask(self, system: str, prompt: str) -> str:
        if self.client == "groq":
            import httpx
            async with httpx.AsyncClient(timeout=30) as c:
                while True:
                    r = await c.post("https://api.groq.com/openai/v1/chat/completions",
                                     headers={"Authorization": f"Bearer {self.groq_key}"},
                                     json={"model": self.groq_model, "temperature": 0, "max_tokens": 800,
                                           "response_format": {"type": "json_object"},
                                           "messages": [{"role": "system", "content": system},
                                                        {"role": "user", "content": prompt}]})
                    if r.status_code in (400, 404) and "model" in r.text.lower() and len(self.groq_models) > 1:
                        log.warning("Groq model %s unavailable; trying the next one", self.groq_model)
                        self.groq_models.pop(0)
                        self.groq_model = self.groq_models[0]
                        continue
                    if r.status_code == 400 and "json" in r.text.lower():
                        # the model's answer wasn't valid JSON; Groq includes it as "failed_generation"
                        try:
                            failed = r.json().get("error", {}).get("failed_generation") or ""
                        except Exception:
                            failed = ""
                        if "{" in failed:
                            return failed
                        log.warning("Groq JSON error: %s", r.text[:300])
                    r.raise_for_status()
                    return r.json()["choices"][0]["message"]["content"]
        resp = await asyncio.to_thread(
            self.client.messages.create, model=self.model, max_tokens=400,
            system=system, messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")

    async def extract(self, text: str, county: str, open_incidents: list[dict]) -> dict:
        if not self.client:
            return _keyword_extract(text, county, open_incidents)
        listing = "\n".join(
            f"- id={i['id']} | {i['nature']} | {i.get('street','')} {i['town']} | since {i['first_called_local']}"
            for i in open_incidents) or "(none)"
        prompt = (f"County: {county}\nOpen incidents in this county:\n{listing}\n\n"
                  f"New transmission:\n\"{text}\"")
        try:
            raw = await self._ask(SYSTEM, prompt)
            raw = raw[raw.find("{"): raw.rfind("}") + 1]
            return json.loads(raw)
        except Exception as e:
            log.warning("AI read failed (%s); falling back to keywords", e)
            return _keyword_extract(text, county, open_incidents)


REPORT_SYSTEM = """You link posts and traffic data to calls on an EMS incident map of Maryland's Eastern Shore.
You get one report (from MD CHART traffic data, a Facebook Page, or Nextdoor) and the list of calls
on the map. Return ONLY a JSON object:

{
  "action": "attach" | "new" | "ignore",
  "incident_id": "<id of the call it is about, if attach>",
  "summary": "<one short line of what the report adds; no personal names, and don't mention where it came from (no 'Facebook', 'CHART', 'Nextdoor', page names)>",
  "nature": "<if new: short call type; if attach to a call titled 'Incident - no details available' and the
             report plainly says what happened: that call type; else empty>",
  "category": "medical" | "fire" | "crash" | "safety" | "other",
  "details": "<if new: one short line>",
  "town": "<town if known>",
  "street": "<street or road if known>",
  "cross_streets": "<if new crash: road and cross street>",
  "business": "<business name if the location is one>",
  "traffic_impact": true | false
}

Rules:
- attach: the report is clearly about a call on the map (same place/road, same kind of event, posted
  around the same time). Prefer attach over new.
- new: only for MD CHART incidents, or posts from an official/agency/news page describing a CURRENT
  emergency or road closure in the covered counties that isn't on the map. Never "new" for resident posts.
- ignore: old news, events, fundraisers, recaps of past calls, anything outside the covered counties,
  anything you can't tie to a current emergency.
- category "safety" for public safety notices: police activity / avoid the area, shelter in place,
  evacuations, flooded roads, hazmat. Official notices like these are "new" when not on the map.
- Never put a person's name in summary or details."""


def _keyword_report(rep, incidents: list[dict]) -> dict:
    t = rep.text.lower()
    if rep.source == "CHART":
        best = None
        for i in incidents:
            if i["category"] == "crash" and rep.lat and i["county"] == rep.county:
                d = abs(i["lat"] - float(rep.lat)) + abs(i["lon"] - float(rep.lon))
                if d < 0.04 and (best is None or d < best[0]):
                    best = (d, i)
        if best:
            return {"action": "attach", "incident_id": best[1]["id"], "summary": rep.lanes or rep.text[:90]}
        return {"action": "new", "nature": "Traffic incident", "category": "crash",
                "details": rep.text[:90], "cross_streets": rep.text[:60], "traffic_impact": True}
    from .incidents import is_safety_notice
    if getattr(rep, "official", False) and is_safety_notice(rep.text):       # official public safety notice
        nature = ("Evacuation in progress" if "evacuat" in t else "Shelter in place" if "shelter" in t
                  else "Flooding, avoid the area" if ("flood" in t or "high water" in t)
                  else "Police activity, avoid the area" if "police" in t else "Public safety notice")
        return {"action": "new", "nature": nature, "category": "safety", "details": rep.text[:110],
                "town": "", "street": "", "traffic_impact": False}
    for i in incidents:
        if i.get("town") and i["town"].lower() in t:
            return {"action": "attach", "incident_id": i["id"], "summary": rep.text[:110]}
    return {"action": "ignore"}


async def read_report(self, rep, incidents: list[dict]) -> dict:
    if not self.client:
        return _keyword_report(rep, incidents)
    listing = "\n".join(
        f"- id={i['id']} | {i['nature']} | {i['town']}, {i['county']} | {i.get('cross_streets') or i.get('street_name') or ''} | since {i['first_called_local']}"
        for i in incidents) or "(none)"
    who = f"{rep.source} / {rep.author}" + ("" if rep.official else " (resident post)")
    extra = f"\nLane status: {rep.lanes}" if rep.lanes else ""
    prompt = (f"Calls on the map:\n{listing}\n\nReport from {who}, county: {rep.county or 'unknown'}:\n"
              f"\"{rep.text[:1500]}\"{extra}")
    try:
        raw = await self._ask(REPORT_SYSTEM, prompt)
        out = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        if out.get("action") == "new" and not rep.official:
            out["action"] = "ignore"
        return out
    except Exception as e:
        log.warning("AI read of report failed (%s); falling back", e)
        return _keyword_report(rep, incidents)


Extractor.read_report = read_report
