"""Delmarva EMS Incident Map

    python run.py            # uses config.yaml
    python run.py --demo     # scripted demo calls, no radio or license needed

Then open http://localhost:8080 in a browser.
"""
import argparse
import re
import os
import asyncio
import logging
import time
from pathlib import Path

import yaml

from scanmap.addcall import AddCall
from scanmap.conditions import Conditions
from scanmap.extractor import Extractor
from scanmap.geocoder import Geocoder
from scanmap.incidents import Incident, IncidentBoard, local_time
from scanmap.server import LiveServer
from scanmap.feeds import Report, build_feeds
from scanmap.sources import build_sources
from scanmap.transcriber import Transcriber

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("scanmap")


async def road_details(board):
    """Fills in each call's road and cross streets ("between A and B") from OpenStreetMap road data,
    for calls whose pin sits on an actual street (not town-center or ZIP-area pins)."""
    import re as _re
    from scanmap.incidents import street_name
    from scanmap.streets import Streets
    streets = Streets()
    exact = ("CHART", "TomTom", "HERE", "Speeds")
    tries: dict[str, int] = {}
    while True:
        changed = False
        for inc in list(board.items.values()):
            if inc.geo_tried:
                continue
            if inc.source == "Power" or (inc.precision != "street" and inc.source not in exact):
                inc.geo_tried = True
                continue
            hint = street_name(inc.street) or _re.split(r"\s+(?:at|near|past|between|&)\s+|,", inc.cross_streets or "",
                                                       flags=_re.I)[0]
            try:
                d = await streets.describe(inc.lat, inc.lon, hint)
            except Exception as e:
                log.warning("road details failed for %s: %s", inc.id, e)
                d = None
            if d is None:                                   # servers busy: try again on a later pass (3 tries)
                tries[inc.id] = tries.get(inc.id, 0) + 1
                inc.geo_tried = tries[inc.id] >= 3
                continue
            inc.geo_tried = True
            if d.get("road") and not street_name(inc.street):
                inc.road = d["road"]
            if d.get("between"):
                inc.between = d["between"]
            changed = changed or bool(d)
            log.info("  road for %s: %s %s", inc.nature, inc.road or street_name(inc.street), inc.between)
        if changed:
            await board.on_change(board.snapshot(), focus=None)
        await asyncio.sleep(15)


async def main(demo: bool):
    cfg = yaml.safe_load(Path(os.environ.get("CONFIG_FILE") or Path(__file__).with_name("config.yaml")).read_text())
    map_cfg = dict(cfg.get("map", {}))
    # settings can be overridden by environment variables (used by the Oracle Cloud install)
    cond = cfg.setdefault("conditions", {}) or {}
    cond["tomtom_api_key"] = os.environ.get("TOMTOM_API_KEY") or cond.get("tomtom_api_key", "")
    map_cfg["tomtom_api_key"] = cond["tomtom_api_key"]
    map_cfg["carto_api_key"] = os.environ.get("CARTO_API_KEY") or cond.get("carto_api_key", "")
    srv = cfg.setdefault("server", {})
    srv["host"] = os.environ.get("SERVER_HOST") or srv.get("host", "0.0.0.0")
    srv["port"] = int(os.environ.get("SERVER_PORT") or srv.get("port", 8080))
    wh = cfg.setdefault("whisper", {})
    for k, env in (("model", "WHISPER_MODEL"), ("device", "WHISPER_DEVICE"), ("compute_type", "WHISPER_COMPUTE")):
        if os.environ.get(env):
            wh[k] = os.environ[env]
    if os.environ.get("SOURCE"):
        cfg["source"] = os.environ["SOURCE"]
    server = LiveServer(map_cfg)
    board = IncidentBoard(map_cfg, server.publish)
    server.board = board
    server.state = board.last_24h()          # the board as it was, for anyone who connects before the next call
    extractor = Extractor(cfg.get("ai", {}))
    geocoder = Geocoder()
    transcriber = Transcriber(cfg.get("whisper", {}))       # loads nothing until the first recording
    queue: asyncio.Queue = asyncio.Queue()

    uploads = None
    up_key = os.environ.get("UPLOAD_KEY") or (cfg.get("uploads") or {}).get("key", "")
    if up_key and not demo:
        from scanmap.uploads import CallUploads
        uploads = CallUploads(up_key, queue, (cfg.get("uploads") or {}).get("talkgroups"))
        log.info("Accepting radio calls pushed to /api/call-upload and /openmhz/<system>/upload")
    await server.start(cfg["server"].get("host", "0.0.0.0"), cfg["server"].get("port", 8080), uploads,
                       None if demo else AddCall(board, transcriber, extractor, geocoder))
    sources = build_sources(cfg, demo)
    tasks = [asyncio.create_task(s.run(queue)) for s in sources]
    tasks.append(asyncio.create_task(board.sweeper()))
    if not demo:
        tasks.append(asyncio.create_task(road_details(board)))
    conditions = Conditions(cfg.get("conditions", {}), server.publish_conditions, extractor)
    if not demo:
        conditions.on_slowdown = lambda ev, cleared: handle_slowdown(ev, cleared, board)
    tasks.append(asyncio.create_task(conditions.run()))
    if not demo:
        from scanmap import water                            # water main breaks and boil water advisories
        def water_changed():                                 # on the map right away, not at the next 5-minute look
            conditions.refresh_alerts()
            asyncio.get_running_loop().create_task(server.publish_conditions(conditions.state))
        water.WATER.on_change = water_changed
        tasks.append(asyncio.create_task(water.poll()))
        tasks += [asyncio.create_task(f.run(queue)) for f in build_feeds(cfg)]

    while True:
        tx = await queue.get()
        if isinstance(tx, Report):
            try:
                if (tx.fields or {}).get("alerts"):        # MCMUP: AMBER / Silver / Purple alert posts
                    await conditions.state_alerts.ingest(tx.text, tx.posted_at)
                    if conditions.refresh_alerts():
                        await server.publish_conditions(conditions.state)
                    continue
                await handle_report(tx, board, extractor, geocoder)
            except Exception:
                log.exception("Failed handling a %s report", tx.source)
            continue
        try:
            text = tx.text
            if text is None:
                text = await transcriber.transcribe(tx.audio_path, tx.county)
            if not text or len(text) < 8:
                continue
            log.info("[%s] %s", tx.county, text)

            info = await extractor.extract(text, tx.county, board.open_in(tx.county))
            action = info.get("action")
            if action == "update" and info.get("incident_id"):
                await board.update(info["incident_id"], info, text)
            elif action == "new" and board.similar(tx.county, info.get("town", ""), info.get("category") or "medical",
                                                   tx.received_at or time.time()):
                twin = board.similar(tx.county, info.get("town", ""), info.get("category") or "medical",
                                     tx.received_at or time.time())
                await board.update(twin.id, info, text)
            elif action == "new":
                loc = await geocoder.locate(info.get("street", ""), info.get("town", ""), tx.county)
                inc = Incident(
                    county=loc["county"], town=loc["town"] or tx.county,
                    nature=info.get("nature") or "EMS call", category=info.get("category") or "medical",
                    details=info.get("details", ""), street=info.get("street", ""),
                    lat=loc["lat"], lon=loc["lon"], precision=loc["precision"],
                    first_called=tx.received_at or time.time(),
                    traffic_impact=bool(info.get("traffic_impact")), traffic_note=info.get("traffic_note", ""),
                    alarm=(int(info["alarm"]) if str(info.get("alarm") or "").isdigit() else None)
                          if (info.get("category") == "fire") else None)
                inc.cross_streets = info.get("cross_streets", "") or ""
                inc.landmark = info.get("landmark", "") or ""
                inc.business = info.get("business", "") or ""
                near = {}
                if loc["precision"] == "street" and (not inc.business or inc.category == "crash"):
                    near = await geocoder.nearby(inc.lat, inc.lon)
                    if not inc.business and near.get("business"):
                        inc.business = near["business"]
                if inc.category == "crash" and near:
                    if not inc.cross_streets and near.get("road"):
                        inc.cross_streets = near["road"]
                    if not inc.landmark and near.get("landmark") and near.get("business") != inc.business:
                        inc.landmark = near["landmark"]
                await board.add(inc, text)
                log.info("  -> NEW %s in %s, %s (%s-level pin)", inc.nature, inc.town, inc.county, inc.precision)
        except Exception:
            log.exception("Failed handling a transmission")


UNDER_CONTROL = ("under control", "knocked down", "back in service", "in service", "cleared the scene",
                 "units are clearing", "cancelled", "canceled", "transported", "no injuries", "all clear")


def _category(text: str) -> str:
    t = text.lower()
    if any(w in t for w in ("crash", "collision", "rollover", "vehicle", "mva", "pedestrian struck")):
        return "crash"
    if any(w in t for w in ("fire", "smoke", "burn", "alarm")):
        return "fire"
    if any(w in t for w in ("wires", "tree down", "hazmat", "gas leak", "water rescue")):
        return "other"
    return "medical"


async def handle_call(rep: Report, board: IncidentBoard, geocoder: Geocoder):
    f = rep.fields or {}
    existing = next((i for i in board.items.values() if i.chart_key == rep.key), None)
    text = f.get("text", "")
    under = any(w in text.lower() for w in UNDER_CONTROL)
    if existing:
        # the run log / calls page lists the same call again on every check: only a change is news
        from scanmap.incidents import clean_details, is_vague
        if is_vague(f.get("nature", "")) and not is_vague(existing.nature) and not under:
            return                                # the old "withheld" listing of a call that has its real title now
        if clean_details(text[:160]) == clean_details(existing.details or "") and not under:
            return
        info = {"details": text[:160], "status": "under_control" if under else "active",
                "traffic_impact": existing.category == "crash" and any(w in text.lower() for w in ("lane", "road", "blocked", "closed", "tow"))}
        return await board.update(existing.id, info, text)
    nature0 = f.get("nature", "Call").title()
    from scanmap.places import fix_county
    fixed = fix_county(f.get("city", ""), rep.county)
    if fixed != rep.county:                   # e.g. a Milton (DE) call filed under Dorchester: no Milton there
        log.info("  county corrected: %s is in %s, not %s", f.get("city"), fixed, rep.county)
        rep.county = fixed
        f["county"] = fixed
    twin = board.similar(rep.county, f.get("city", ""), _category(nature0 + " " + text), rep.posted_at,
                         nature=nature0)
    if twin:                                  # radio already put this call on the map
        twin.chart_key = rep.key
        return await board.update(twin.id, {"details": text[:160]}, text)
    street = f.get("street", "")
    cross = f.get("crossroad", "")
    if rep.lat and rep.lon and _category(f.get("nature", "") + " " + text) != "medical":   # exact pin (never for medical)
        loc = {"lat": rep.lat, "lon": rep.lon, "precision": "street", "town": f.get("city", ""), "county": rep.county}
    else:
        loc = await geocoder.locate(f"{street} and {cross}" if cross else street, f.get("city", ""), rep.county)
    nature = f.get("nature", "Call").title().replace("/", " / ")
    cat = _category(nature + " " + text)
    inc = Incident(county=loc["county"] or rep.county, town=f.get("city") or loc["town"] or rep.county,
                   nature=nature, category=cat, details=text[:160], street=street,
                   lat=loc["lat"], lon=loc["lon"], precision=loc["precision"], first_called=rep.posted_at,
                   source="Calls", chart_key=rep.key, last_heard=rep.posted_at)
    inc.cross_streets = (f"{street} at {cross}" if cross else street) if cat == "crash" else ""
    inc.landmark = f"near {f['landmark']}" if f.get("landmark") and cat == "crash" else ""
    inc.business = f.get("landmark", "") if cat != "crash" else ""
    if cat == "fire":
        inc.alarm = 1
    await board.add(inc, text)
    if under:
        await board.update(inc.id, {"status": "under_control"}, text)
    log.info("  -> CALL %s in %s, %s (%s pin)", inc.nature, inc.town, inc.county, inc.precision)


_RESPONDERS = (("fire", "Fire"), ("ems", "EMS"), ("medic", "EMS"), ("police", "Police"), ("msp", "State Police"),
               ("trooper", "State Police"), ("sheriff", "Sheriff"), ("tow", "Tow"), ("sha", "SHA crew"))


def _chart_parts(rep: Report) -> dict:
    """CHART event -> road, location, lanes and responders in plain words."""
    f = rep.fields or {}
    where = re.sub(r"^[A-Za-z ]+@\s*", "", f.get("where", "")).strip()
    mm = re.search(r"\(MM\s*([\d.]+)\)", where)
    where = re.sub(r"\s*\((?:MM\s*[\d.]+|[A-Z]{1,3})\)", "", where).strip()
    road, _, cross = re.split(r"\s+(?:AT|@)\s+", where, maxsplit=1)[0], None, ""
    m = re.split(r"\s+(?:AT|@)\s+", where, maxsplit=1)
    road, cross = (m[0], m[1]) if len(m) == 2 else (where, "")
    fix = lambda x: re.sub(r"\b(Us|Md|De|Va|Sr)[ -](\d)", lambda m: m.group(1).upper() + " " + m.group(2), x.title())
    road, cross = fix(road), fix(cross)
    resp = []
    for p in f.get("responders") or []:
        for k, label in _RESPONDERS:
            if k in p.lower() and label not in resp:
                resp.append(label)
    direction = f.get("direction", "")
    direction = "" if direction.lower() in ("none", "") else direction.lower()
    lanes = (rep.lanes or "").strip()
    vehicles = f.get("vehicles", "").rstrip(". ")
    bits = ["" if re.match(r"0\b", vehicles) else vehicles]          # "0 vehicles involved" only means not known yet
    bits.append(f"{lanes}" if lanes else "no lanes closed")
    if resp:
        bits.append(", ".join(resp) + (" on scene" if f.get("on_scene") else " responding"))
    return {"type": f.get("type") or "Traffic incident", "road": road, "cross": cross, "direction": direction,
            "mm": mm.group(1) if mm else "", "lanes": lanes,
            "details": " · ".join(b for b in bits if b)}


def _chart_place(p: dict) -> str:
    loc_text = p["road"] + (f" {p['direction']}" if p["direction"] else "")
    return f"{loc_text} at {p['cross']}" if p["cross"] else loc_text + (f" (mile {p['mm']})" if p["mm"] else "")


async def handle_chart(rep: Report, board: IncidentBoard):
    p = _chart_parts(rep)
    existing = board.by_chart(rep.key)
    if existing:
        kind = p["type"].lower()
        if existing.chart_key == rep.key and existing.source == "CHART" and not rep.closed:
            # the feed's own call: the line under the title, the place and the lanes follow the feed
            await board.refresh(existing.id, details=p["details"], cross_streets=_chart_place(p),
                                traffic_note=p["lanes"] or ("Lanes reopened" if existing.traffic_note else ""))
        if not rep.closed and not p["lanes"] and not (rep.fields or {}).get("lanes_changed"):
            existing.confirm(p["type"], "fire" if "fire" in kind else "crash" if any(w in kind for w in
                             ("collision", "crash", "personal injury", "property damage", "fatal")) else "")
            return await board.on_change(board.snapshot(), focus=None)      # nothing new about lanes to list
        return await board.attach(existing.id, rep, p["lanes"] or "Lanes reopened", p["type"],
                                  "fire" if "fire" in kind else "crash" if any(w in kind for w in
                                  ("collision", "crash", "personal injury", "property damage", "fatal")) else "")
    if rep.closed or rep.lat is None or rep.lon is None:
        return
    nature = p["type"]
    cat = "fire" if "fire" in nature.lower() else "crash" if any(w in nature.lower() for w in
                                                                  ("collision", "crash", "personal injury", "property damage", "fatal")) else "other"
    inc = Incident(county=rep.county, town=rep.county, nature=nature, category=cat,
                   details=p["details"], street=p["road"], lat=float(rep.lat), lon=float(rep.lon),
                   precision="street", first_called=rep.posted_at, traffic_impact=bool(p["lanes"]),
                   traffic_note=p["lanes"], source="CHART", chart_key=rep.key, last_heard=rep.posted_at)
    inc.cross_streets = _chart_place(p)
    try:
        from scanmap.places import TOWNS
        best = min(((abs(la - inc.lat) + abs(lo - inc.lon), t) for t, (la, lo) in TOWNS.get(rep.county, {}).items()),
                   default=None)
        if best and best[0] < 0.12:
            inc.town = best[1]
        elif (rep.fields or {}).get("town"):             # DelDOT gives the town
            inc.town = rep.fields["town"].title()
    except Exception:
        pass
    await board.add(inc, rep.text)
    log.info("  -> CHART %s on %s in %s", nature, inc.cross_streets, rep.county)


def _miles(a_lat, a_lon, b_lat, b_lon) -> float:
    import math
    return math.hypot((a_lat - b_lat) * 69.0, (a_lon - b_lon) * 54.0)


def _nearest_town(lat: float, lon: float, main: bool = False):
    """(county, town) of the closest town in the covered counties, or (None, None) if far from all.
    main=True: only the main towns (no OSM villages or hamlets), for naming a whole area like a ZIP code."""
    from scanmap.places import MAIN_TOWNS, TOWNS
    best = min(((_miles(lat, lon, la, lo), c, t) for c, ts in (MAIN_TOWNS if main else TOWNS).items()
                for t, (la, lo) in ts.items()), default=(999, None, None))
    return (best[1], best[2]) if best[0] < 8 else (None, None)


def _crash_near(board: IncidentBoard, lat: float, lon: float, miles: float = 1.5):
    return next((i for i in board.items.values() if i.phase in ("active", "traffic") and i.category == "crash"
                 and _miles(lat, lon, i.lat, i.lon) <= miles), None)


async def handle_tomtom(rep: Report, board: IncidentBoard):
    existing = next((i for i in board.items.values() if i.chart_key == rep.key), None)
    if rep.closed:
        if existing:
            await board.chart_closed(rep.key)
        return
    county, town = _nearest_town(rep.lat, rep.lon)
    if not county or existing:
        return
    f = rep.fields or {}
    where = " ".join(x for x in (f.get("roads"), f.get("from") and f"near {f['from']}") if x)
    near = _crash_near(board, rep.lat, rep.lon)
    if near:                                      # already on the map from CHART or a call
        return await board.attach(near.id, rep, f"Traffic report: {f.get('desc')}" + (f" on {where}" if where else ""))
    delay = int(f.get("delay") or 0)
    details = f.get("desc", "Accident") + (f" · traffic delayed about {round(delay / 60)} min" if delay >= 60 else "")
    inc = Incident(county=county, town=town, nature="Crash (traffic report)", category="crash",
                   details=details, street=f.get("roads", ""), lat=rep.lat, lon=rep.lon, precision="street",
                   first_called=rep.posted_at, traffic_impact=True, traffic_note=f.get("desc", ""),
                   source=rep.source, chart_key=rep.key, last_heard=time.time())
    inc.cross_streets = where
    await board.add(inc, rep.text)
    log.info("  -> %s crash near %s, %s", rep.source, town, county)


async def handle_power(rep: Report, board: IncidentBoard):
    """A ZIP code with customers out of power (Maryland's outage data), kept current as the count changes."""
    if rep.key == "power:all":                    # outages the feed no longer lists are over
        still = set((rep.fields or {}).get("open") or [])
        for inc in [i for i in board.items.values() if i.source == "Power" and i.phase == "active"]:
            if inc.chart_key not in still:
                await board.chart_closed(inc.chart_key)
        return
    existing = next((i for i in board.items.values() if i.chart_key == rep.key), None)
    if rep.closed:
        if existing:
            await board.chart_closed(rep.key)
        return
    f = rep.fields or {}
    n, z = int(f.get("out") or 0), f.get("zip", "")
    details = f"{n:,} customer{'s' if n != 1 else ''} without power · ZIP {z}"
    if existing:
        before = int(f.get("before") or 0)
        if existing.details != details:
            existing.details = details
            existing.last_heard = time.time()
            if before and n != before:
                existing.reports.append({"time": local_time(time.time()), "source": "Power",
                                         "text": f"{'Up' if n > before else 'Down'} to {n:,} customers out"})
            await board.on_change(board.snapshot(), focus=None)
        return
    county, town = _nearest_town(rep.lat, rep.lon, main=True)
    if not county:
        return
    inc = Incident(county=county, town=town, nature="Power outage", category="power", details=details,
                   street="", lat=rep.lat, lon=rep.lon, precision="zip", first_called=rep.posted_at,
                   source="Power", chart_key=rep.key, last_heard=time.time())
    await board.add(inc, rep.text)
    log.info("  -> power outage, %s customers, ZIP %s (%s, %s)", n, z, town, county)


async def handle_slowdown(ev: dict, cleared: bool, board: IncidentBoard):
    existing = next((i for i in board.items.values() if i.chart_key == ev["key"]), None)
    if cleared:
        if existing:
            await board.chart_closed(ev["key"])
        return
    county, town = _nearest_town(ev["lat"], ev["lon"])
    if not county or existing:
        return
    road = re.sub(r"\s+", " ", ev.get("desc") or "").strip().title().replace("Us ", "US ").replace("Md ", "MD ")
    for a, b in ((" Nb ", " northbound "), (" Sb ", " southbound "), (" Eb ", " eastbound "), (" Wb ", " westbound "),
                 (" At ", " at "), (" Of ", " of "), (" N of ", " north of "), (" S of ", " south of "),
                 (" E of ", " east of "), (" W of ", " west of ")):
        road = road.replace(a, b)
    road = re.sub(r" at (north|south|east|west) of ", r" \1 of ", road)
    near = _crash_near(board, ev["lat"], ev["lon"], 3)
    note = f"Traffic suddenly slowed to {ev['mph']} mph (normally {round(ev['normal'])})"
    if near:
        class _R:
            source, author, official, url, posted_at, text, key, closed = "Speeds", "Road sensors", True, "", time.time(), note, "", False
        return await board.attach(near.id, _R(), note)
    inc = Incident(county=county, town=town, nature="Sudden slowdown: possible crash", category="crash",
                   details=note + ". Not confirmed: shown until speeds recover or a report comes in.",
                   street=road, lat=ev["lat"], lon=ev["lon"], precision="street", first_called=time.time(),
                   traffic_impact=True, traffic_note=note, source="Speeds", chart_key=ev["key"],
                   last_heard=time.time())
    inc.cross_streets = road
    await board.add(inc, note)
    log.info("  -> Slowdown near %s, %s (%s mph)", town, county, ev["mph"])


async def handle_report(rep: Report, board: IncidentBoard, extractor: Extractor, geocoder: Geocoder):
    if rep.source == "Power":
        return await handle_power(rep, board)
    if rep.source in ("TomTom", "HERE"):
        return await handle_tomtom(rep, board)
    if rep.source == "Calls":
        return await handle_call(rep, board, geocoder)
    if rep.source == "CHART":
        return await handle_chart(rep, board)
    if rep.closed:
        return
    info = await extractor.read_report(rep, board.on_map())
    log.info("[%s/%s] %s -> %s", rep.source, rep.author, rep.text[:80].replace("\n", " "), info.get("action"))
    if info.get("action") == "attach" and info.get("incident_id"):
        await board.attach(info["incident_id"], rep, info.get("summary", ""),
                           info.get("nature") or "", info.get("category") or "")
    elif info.get("action") == "new":
        if rep.lat and rep.lon:
            loc = {"lat": float(rep.lat), "lon": float(rep.lon), "precision": "street",
                   "town": info.get("town", ""), "county": rep.county}
        else:
            loc = await geocoder.locate(info.get("street", ""), info.get("town", ""), rep.county or "Talbot")
        inc = Incident(
            county=loc["county"] or rep.county, town=loc["town"] or info.get("town", "") or rep.county,
            nature=info.get("nature") or "Incident", category=info.get("category") or "other",
            details=info.get("details", ""), street=info.get("street", ""),
            lat=loc["lat"], lon=loc["lon"], precision=loc["precision"], first_called=rep.posted_at,
            traffic_impact=bool(info.get("traffic_impact")), traffic_note=rep.lanes or "",
            source=rep.source, chart_key=rep.key if rep.source == "CHART" else "")
        inc.cross_streets = info.get("cross_streets", "") or ""
        inc.business = info.get("business", "") or ""
        inc.reports.append({"source": rep.source, "author": rep.author, "text": info.get("summary") or rep.text[:140],
                            "url": rep.url, "official": rep.official, "time": local_time(rep.posted_at)})
        await board.add(inc, rep.text)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="run with scripted demo calls")
    args = ap.parse_args()
    try:
        asyncio.run(main(args.demo))
    except KeyboardInterrupt:
        pass
