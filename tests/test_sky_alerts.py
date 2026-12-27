import asyncio, time
import httpx, pytest
import scanmap.conditions as C

@pytest.mark.parametrize("text,want", [
 ("* WHAT...Visibility one-quarter mile or less in dense fog.", "visibility 1/4 mile or less"),
 ("* WHAT...Visibility less than one quarter mile in dense fog.", "visibility less than 1/4 mile"),
 ("visibilities of a half mile or less", "visibility 1/2 mile or less"),
 ("Dense fog will reduce visibility to 1/4 mile or less at times", "visibility 1/4 mile or less"),
 ("* WHAT...Visibility 1 NM or less.", "visibility 1 nautical mile or less"),
 ("Slow down, use your headlights", ""), ("", "")])
def test_fog_note(text, want): assert C.fog_note(text) == want

def test_air_note():
    assert C.air_note("The Maryland Department of the Environment has issued a CODE ORANGE Air Quality Alert") == "Code Orange: unhealthy for sensitive groups"
    assert C.air_note("Air quality alert") == ""

def test_fog_miles():
    o = lambda m, w="fog", raw="FG": {"visibility": {"value": m}, "presentWeather": [{"weather": w, "rawString": raw}] if w else []}
    assert C.fog_miles(o(402.336)) == .25 and C.fog_miles(o(1609.344, "fog_mist", "BR")) == 1.0
    assert C.fog_miles(o(800, "snow", "SN")) is None and C.fog_miles(o(16093)) is None and C.fog_miles(o(None)) is None and C.fog_miles({}) is None

def cond(): return C.Conditions({}, None)
def web(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(C.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(handler)))
    async def nap(*a): pass
    monkeypatch.setattr(C.asyncio, "sleep", nap)

def test_alert_types(monkeypatch):
    names = ["Heat Advisory", "Extreme Heat Watch", "Extreme Heat Warning", "Freeze Watch", "Freeze Warning", "Frost Advisory", "Dense Fog Advisory", "Air Quality Alert", "Special Weather Statement"]
    fip = next(k for k, v in C.COUNTY_FIPS.items() if v == "Wicomico")
    def h(r):
        area = r.url.params.get("area")
        f = [{"geometry": {"type": "Polygon", "coordinates": [[[-75.6, 38.3], [-75.5, 38.3], [-75.5, 38.4], [-75.6, 38.3]]]}, "properties": {"id": n, "event": n, "geocode": {"SAME": [fip]}, "description": "Code Orange. Visibility one-quarter mile or less"}} for n in names] if area == "MD" else []
        return httpx.Response(200, json={"features": f})
    web(monkeypatch, h); c = cond(); asyncio.run(c.alerts()); got = {a["event"]: a for a in c.state["alerts"]}
    assert set(got) == set(names) - {"Special Weather Statement"}
    assert got["Air Quality Alert"]["kind"] == "advisory" and got["Air Quality Alert"]["note"].startswith("Code Orange") and got["Dense Fog Advisory"]["note"] == "visibility 1/4 mile or less" and got["Heat Advisory"]["note"] == ""

def test_tides(monkeypatch):
    calls = []; n = len(C.TIDE_STATIONS)
    def h(r):
        calls.append(r.url.params["station"])
        if r.url.params["station"] == "8571892" and len(calls) <= n: return httpx.Response(500, text="x")
        return httpx.Response(200, json={"predictions": [{"t": "2026-12-27 09:14", "v": "3.0", "type": "H"}, {"t": "2026-12-27 15:31", "v": "-0.6", "type": "L"}]})
    web(monkeypatch, h); c = cond()
    assert asyncio.run(c.tides()); assert len(c.state["tides"]) == n - 1
    assert c.state["tides"][0]["tides"][0] == {"t": 1798362840, "k": "H"}
    assert asyncio.run(c.tides()); assert len(c.state["tides"]) == n and calls[n:] == ["8571892"]      # only the one that failed
    assert not asyncio.run(c.tides())

@pytest.mark.parametrize("text,want", [
 ("* WHAT...One to two feet of inundation above ground level expected in low-lying areas", "1 to 2 feet of water above ground"),
 ("Up to one half foot of inundation above ground level", "1/2 foot of water above ground"), ("Peak storm surge inundation of 3 to 5 feet above ground", "3 to 5 feet of water above ground"),
 ("Up to 1 foot of inundation above ground level", "1 foot of water above ground"), ("Tides 2 feet above normal", "")])
def test_surge_note(text, want): assert C.surge_note(text) == want

def test_surge_alerts(monkeypatch):
    names = ["Storm Surge Warning", "Storm Surge Watch", "Coastal Flood Advisory", "Coastal Flood Watch", "Coastal Flood Warning"]; fip = next(k for k, v in C.COUNTY_FIPS.items() if v == "Somerset")
    web(monkeypatch, lambda r: httpx.Response(200, json={"features": [{"geometry": {"type": "Polygon", "coordinates": [[[-75.9, 38.0], [-75.8, 38.0], [-75.8, 38.1], [-75.9, 38.0]]]}, "properties": {"id": n, "event": n, "geocode": {"SAME": [fip]}, "description": "2 to 4 feet of inundation above ground level"}} for n in names] if r.url.params.get("area") == "MD" else []}))
    c = cond(); asyncio.run(c.alerts()); assert {a["event"] for a in c.state["alerts"]} == set(names) and all(a["note"] == "2 to 4 feet of water above ground" for a in c.state["alerts"])
