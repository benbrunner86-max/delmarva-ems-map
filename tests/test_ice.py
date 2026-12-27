import asyncio
import scanmap.conditions as C

def test_every_town_is_found():
    pts = C.crawl_points(); assert len(pts) == sum(map(len, C.CRAWL_TOWNS.values()))
    assert ("Kent (DE)", "Smyrna") in [p[:2] for p in pts]

def test_bad_entry_doesnt_stop_it(monkeypatch):
    monkeypatch.setattr(C, "CRAWL_TOWNS", {"Talbot": ["Easton", "Nowhere"], "Nope": ["X"]})
    assert [p[1] for p in C.crawl_points()] == ["Easton"]

def test_ice(monkeypatch):
    class S: cfg = {}; state = {"temps": [{"f": 30}], "ice": None}
    async def wx(c, pts): return [{"t": 30 if i % 2 else 40, "dew": 29.5, "rh": 95, "now": "", "recent": 0} for i in range(len(pts))]
    monkeypatch.setattr(C, "_open_meteo", wx); s = S()
    assert asyncio.run(C.ice(s)); assert len(s.state["ice"]["areas"]) == len(C.crawl_points()) // 2
    s.state["temps"] = [{"f": 50}]; asyncio.run(C.ice(s)); assert s.state["ice"]["areas"] == []

def test_area():
    from scanmap.places import TOWNS, in_area
    for (la, lo) in [(39.64, -76.41), (39.29, -76.61), (38.98, -76.49), (39.739, -75.540), (38.92, -75.0), (39.45, -75.716), (39.55, -76.09)]: assert not in_area(la, lo), (la, lo)   # Rock State Park, Baltimore, Annapolis, Wilmington, sea, Middletown, Havre de Grace
    for (la, lo) in [(38.993, -76.372), (39.684, -75.750), (39.300, -75.605)]: assert in_area(la, lo)                 # Bay Bridge, Newark, Smyrna
    miss = [(c, t) for c, ts in C.CRAWL_TOWNS.items() for t in ts if not in_area(*TOWNS[c][t])]
    assert not miss, miss

def test_ice_only_in_area(monkeypatch):
    rows = [{"lat": 39.64, "lon": -76.41, "pavementTemp": "30F", "description": "MD 24"}, {"lat": 38.77, "lon": -76.07, "pavementTemp": "30F", "description": "US 50"}]
    import httpx; real = httpx.AsyncClient
    monkeypatch.setattr(C.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": rows}))))
    async def wx(c, pts): return [{"t": 40, "dew": 10, "rh": 95, "now": "", "recent": 0} for _ in pts]
    monkeypatch.setattr(C, "_open_meteo", wx)
    class S: cfg = {"road_weather_url": "http://x"}; state = {"temps": []}
    s = S(); asyncio.run(C.ice(s)); assert ["US 50" in x["desc"] for x in s.state["ice"]["spots"]] == [True]

def test_scannerintel_states():
    from scanmap.feeds import ScannerIntelFeed
    f = ScannerIntelFeed("k")
    assert f._county("Fairfax County Police, Fire and EMS. Newport, Greenville", "VA") == ""
    assert f._county("Accomack County Fire", "VA") == "Accomack" and f._county("Kent County Fire", "DE") == "Kent (DE)" and f._county("Easton Fire", "MD") == "Talbot"
