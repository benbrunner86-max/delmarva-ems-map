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
