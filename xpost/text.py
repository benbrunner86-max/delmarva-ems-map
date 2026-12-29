"""What each X (Twitter) post says. Plain functions, no network."""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/New_York")
LIVE = "https://www.youtube.com/@DelmarvaIncidentsNow/live"
MD = ["Cecil", "Kent", "Queen Anne's", "Caroline", "Talbot", "Dorchester", "Wicomico", "Somerset", "Worcester"]
DE = ["New Castle", "Kent (DE)", "Sussex"]
VA = ["Accomack", "Northampton"]
NAMES = {"MD": "Maryland", "DE": "Delaware", "VA": "Virginia"}


def state(county: str) -> str:
    return "DE" if county in DE else "VA" if county in VA else "MD" if county in MD else ""


def tag(s: str) -> str:
    return "#" + "".join(w[:1].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", s.replace("'", "")))


def county_tag(c: str) -> str:
    return tag(c.replace(" (DE)", "") + " County " + state(c))


def clock(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, TZ).strftime("%I:%M %p").lstrip("0")


def until(iso) -> str:
    if not iso:
        return ""
    t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(TZ)
    return t.strftime("%a ") + t.strftime("%I:%M %p").lstrip("0")


def size(text: str) -> int:
    """Length the way X counts it: a link is always 23, most emoji 2."""
    t = re.sub(r"https?://\S+", "x" * 23, text)
    return sum(2 if ord(c) > 0x10FF and c not in "–—‘’“”…•" else 1 for c in t if c != "\ufe0f")


def fit(parts: list[str], tags: list[str], link: str = LIVE) -> str:
    """The lines, then as many hashtags as fit (at most 5), then the link: 280 at most."""
    tags = list(dict.fromkeys(t for t in tags if len(t) > 1))[:5]
    body = [p for p in parts if p]
    while True:
        text = "\n".join(body + ([" ".join(tags)] if tags else []) + ([link] if link else []))
        if size(text) <= 280:
            return text
        if len(tags) > 3:
            tags.pop()
        elif len(body) > 2:
            body.pop()
        else:
            k = max(range(len(body)), key=lambda n: len(body[n]))          # shorten the longest line
            body[k] = body[k][: max(20, len(body[k]) - max(2, size(text) - 279))].rstrip(" ,;…") + "…"
            if len(body[k]) <= 22:
                return text[:279]


# ---------- calls ----------
KIND = [(r"structure fire|house fire|dwelling|building fire", "#StructureFire", "🔥"), (r"vehicle fire|car fire", "#VehicleFire", "🔥"),
        (r"brush|woods|field|outside fire|grass", "#BrushFire", "🔥"), (r"alarm", "#FireAlarm", "🚨"),
        (r"entrap", "#Crash", "🚗"), (r"mvc|mva|crash|collision|accident|vehicle", "#Crash", "🚗"),
        (r"gas|haz", "#Hazmat", "⚠️"), (r"water rescue|boat|drown", "#WaterRescue", "🚤"), (r"rescue", "#Rescue", "🚨"),
        (r"wires|tree|pole", "#StormDamage", "⚠️"), (r"fire|smoke", "#Fire", "🔥")]
PLAINER = [(r"\bmvc\b|\bmva\b", "Crash"), (r"\s*-?\s*\bbls\b|\s*-?\s*\bals\b", ""), (r"\s+-\s+box$", ""), (r"\bw/\s*", "with "), (r"^F\s+(?=[A-Z])", ""), (r"\blp\b", "LP")]


def call_kind(i: dict) -> tuple[str, str] | None:
    """(hashtag, emoji) for a call worth a post; None for medical calls, which are never posted."""
    n = (i.get("nature") or "").lower()
    if i.get("category") == "medical" or re.search(r"medical|no details|injur(?!ies)|fall\b|cardiac|overdose|sick|unconscious|suicid|assault|death", n) \
            and i.get("category") != "crash":
        return None
    if i.get("category") == "safety":
        return "#PublicSafety", "⚠️"
    if re.search(r"alarm", n) or re.search(r"lift assist|public assist|service call|transfer|landing zone|property damage", n):
        return None                                                 # mostly false alarms and routine help
    for rx, t, e in KIND:
        if re.search(rx, n):
            return t, e
    return ("#Fire", "🔥") if i.get("category") == "fire" else ("#Crash", "🚗") if i.get("category") == "crash" else None


def call_name(i: dict) -> str:
    n = i.get("nature") or ""
    for rx, to in PLAINER:
        n = re.sub(rx, to, n, flags=re.I)
    return " ".join(n.split()).strip(" -")


def call_post(i: dict) -> str | None:
    k = call_kind(i)
    if not k:
        return None
    t, e = k
    c, st = i.get("county", ""), state(i.get("county", ""))
    road = i.get("cross_streets") or i.get("road") or ""             # the road, never a house number or hundred block
    road = re.sub(r"^\d+\s+(block of\s+)?", "", road)
    town, county = str(i.get("town") or ""), f"{c.replace(' (DE)', '')} County"
    town = "" if town.lower() in (county.lower(), c.lower()) else town          # some calls name only the county
    place = ", ".join(x for x in (town, county, st) if x)
    where = f"{road}, {place}" if road and road.lower() not in place.lower() else place
    note = f"Reported around {clock(i['first_called'])}. Early dispatch info, not confirmed."
    return fit([f"{e} {call_name(i)}: {where}", note, "Watch the live map 24/7:"],
               [t, tag(town + st) if town else "", county_tag(c), "#Delmarva", tag(NAMES.get(st, ""))])


# ---------- weather ----------
def alert_post(event: str, group: list[dict]) -> str:
    """One post for an event, however many separate notices make it up."""
    cs = list(dict.fromkeys(c for a in group for c in a.get("counties") or []))
    a = group[0]
    e = ("🌪️" if "Tornado" in event else "🌊" if re.search(r"Flood|Surge|Storm W|Gale", event) else "❄️" if re.search(r"Winter|Blizzard|Ice|Snow|Freez|Frost|Cold", event)
         else "💨" if "Wind" in event else "🌫️" if "Fog" in event else "🔥" if re.search(r"Heat|Fire", event) else "⚠️")
    if a.get("marine"):
        waters = [w.strip() for x in group for w in str(x.get("where") or "").split(";") if w.strip()]
        area = "Delmarva's bays and coastal waters" if len(waters) > 2 else "; ".join(waters)
        tags = [tag(event), "#Chesapeake" if any("Chesapeake" in w for w in waters) else "", "#Delmarva", "#Boating", "#Maryland", "#Delaware"]
    else:
        sts = [s for s in ("MD", "DE", "VA") if any(state(c) == s for c in cs)]
        area = " · ".join(f"{', '.join(c.replace(' (DE)', '') for c in cs if state(c) == s)} ({s})" for s in sts)
        few = [county_tag(c) for c in cs] if len(cs) <= 2 else []
        tags = [tag(event), *few, "#Delmarva", *[tag(NAMES[s]) for s in sts]]
        tags.append({"MD": "#mdwx", "DE": "#dewx", "VA": "#vawx"}[sts[0]] if sts else "")
    end = max((str(x.get("ends") or "") for x in group), default="")
    lines = [f"{e} {event.upper()}{' until ' + until(end) if end else ''}", area]
    if "Tornado Warning" == event:
        lines.append("Take shelter now: lowest floor, interior room, away from windows.")
    elif a.get("note"):
        lines.append(a["note"][:1].upper() + a["note"][1:] + ".")
    lines.append("Live radar & alerts:")
    return fit(lines, tags)


def public_post(a: dict) -> str:
    """AMBER, Silver...: no names or descriptions, since posts stay up after the person is found."""
    t = str(a.get("title") or "Public safety alert").title()
    if a.get("kind") == "water":
        do = "Boil tap water for at least one minute before drinking or cooking." if "BOIL" in t.upper() else \
            "Expect low pressure or no water nearby."
        st = "#Delaware" if re.search(r"Sussex|New Castle", a.get("place") or "") else ""
        return fit([f"🚰 {t.upper()}: {a.get('place') or 'Delmarva'}", do, "Details and updates on our live map:"], [tag(t), "#Delmarva", st])
    return fit([f"🚨 {t.upper()} in effect", "Full description and updates are on our live map right now. If you see anything, call 911.", "Live:"],
               [tag(t), "#Delmarva", "#Maryland", "#Delaware"])


# ---------- roads and the daily forecast ----------
def roads_post(rows: list[dict], hello: str) -> str | None:
    if not rows:
        return None
    lines = []
    for r in rows:
        w = re.sub(r"\s+(is )?closed\b.*?\b(between)\b", r" closed between", str(r.get("where") or ""))
        w = re.sub(r"\s+(due to|for) road work.*$", "", w).rstrip(".")
        if r.get("kind") == "closure" and "closed" not in w.lower():
            w += " closed"
        if r.get("kind") == "flood" and "flood" not in w.lower():
            w += ": flooding"
        if r.get("kind") == "weather":
            w += ": weather hazard"
        lines.append(f"• {w} ({r.get('county', '').replace(' (DE)', '')} Co., {state(r.get('county', ''))})")
    sts = list(dict.fromkeys(NAMES[state(r["county"])] for r in rows if state(r.get("county", ""))))
    while True:
        text = "\n".join([f"🚧 {hello}", *lines, " ".join(["#Delmarva", "#Traffic", *[tag(s) for s in sts]]), LIVE])
        if size(text) <= 280 or len(lines) == 1:
            return text if size(text) <= 280 else None
        lines.pop()


def short_post(url: str, day: dt.date) -> str:
    n = day.toordinal()
    hello = ["Good morning, Delmarva!", "Rise and shine, Delmarva!", "Here's your day, Delmarva:", "Heading out the door, Delmarva?"][n % 4]
    join = ["Want alerts, radar and calls 24/7? Join our live stream: Delmarva Incidents Now on YouTube.",
            "For alerts around the clock, join the 24/7 live stream: Delmarva Incidents Now on YouTube.",
            "Radar, alerts and road closures, live 24/7: come watch Delmarva Incidents Now on YouTube."][n % 3]
    return fit([f"☀️ {hello} {day:%A}'s forecast for the whole Shore in 30 seconds.", join],
               ["#Delmarva", "#mdwx", "#dewx", "#EasternShore", "#WeatherForecast"], link=url)     # one link, so X shows the Short itself
