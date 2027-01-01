import asyncio, time
import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer
import scanmap.incidents as I
from scanmap.addcall import AddCall, block_only, scrub, time_in_name
from scanmap.extractor import Extractor
from scanmap.server import LiveServer


class Ears:
    text = "Engine 60 respond to 612 North Race Street in Easton for a structure fire"
    async def transcribe(self, path, county): return self.text
class Geo:
    asked = []
    async def locate(self, street, town, county):
        self.asked.append(street)
        ok = town == "Easton"
        return {"lat": 38.774, "lon": -76.076, "precision": ("street" if street else "town") if ok else "county", "town": town, "county": county}
class Reader:
    def __init__(self, **k): self.k = k
    async def extract(self, text, county, open_): return self.k

FIRE = dict(action="new", nature="Structure fire", category="fire", street="612 North Race Street", town="Easton", details="Smoke showing, 78 y/o female at 612 North Race Street")

def go(tmp_path, monkeypatch, test, reader=None, ears=None):
    monkeypatch.setenv("HISTORY_FILE", str(tmp_path / "h.json"))
    async def run():
        async def cb(*a, **k): pass
        b = I.IncidentBoard({}, cb)
        add, srv = AddCall(b, ears or Ears(), reader or Reader(**FIRE), Geo()), LiveServer({})
        srv.stream_token = "tok"
        app = web.Application(middlewares=[srv.public_gate]); add.routes(app)
        async with TestClient(TestServer(app)) as c: await test(c, b, add)
    asyncio.run(run())

def form(county="Talbot", name="11501-call.m4a", data=b"x" * 50):
    f = FormData(); f.add_field("county", county); f.add_field("file", data, filename=name); return f
def body(**k): return dict(dict(county="Talbot", town="Easton", street="612 North Race Street", nature="Structure fire", category="fire", details="", time=time.time() - 60), **k)

def test_words():
    assert block_only("612 North Race Street") == "600 block of North Race Street" and block_only("Route 50 at Route 404") == "Route 50 at Route 404"
    assert scrub("Smoke showing at 612 North Race Street, 2 vehicles, Route 50", "fire") == "Smoke showing at North Race Street, 2 vehicles, Route 50"
    assert scrub("78 y/o female, hip", "medical") == "" and "78" not in scrub("78 year old male trapped", "crash")
    t = int(time.time()) - 500; assert time_in_name(f"11501-{t}_771.m4a") == t and time_in_name("call.m4a") is None and time_in_name("11501-1600000000.m4a") is None

def test_reading_posts_nothing(tmp_path, monkeypatch):
    async def t(c, b, add):
        d = await (await c.post("/add-call/read", data=form())).json()
        assert d["street"] == "600 block of North Race Street" and "612" not in d["details"] and "78" not in d["details"] and d["dispatch"] and d["location"]["sure"]
        assert not b.items and not list(add.outdir.glob("added-*"))
    go(tmp_path, monkeypatch, t)

def test_post_then_on_map(tmp_path, monkeypatch):
    async def t(c, b, add):
        assert (await (await c.post("/add-call/post", json=body())).json())["added"]
        row = b.last_24h()[0]
        assert row["source"] == "OpenMHz" and row["nature"] == "Structure fire" and "612" not in str({k: v for k, v in row.items() if k != "id"})
        assert not (await (await c.post("/add-call/post", json=body())).json())["added"] and len(b.items) == 1
    go(tmp_path, monkeypatch, t)

def test_medical_has_no_details(tmp_path, monkeypatch):
    async def t(c, b, add):
        await c.post("/add-call/post", json=body(category="medical", nature="Fall injury", details="John Smith, hip fracture"))
        assert b.last_24h()[0]["details"] == ""
    go(tmp_path, monkeypatch, t)

def test_refused(tmp_path, monkeypatch):
    async def t(c, b, add):
        for k, want in (({"town": "Nowhere"}, 422), ({"time": time.time() - 90000}, 400), ({"time": time.time() + 9000}, 400), ({"time": "x"}, 400), ({"nature": " "}, 400), ({"county": "Kent Island"}, 400), ({"category": "x"}, 400)):
            assert (await c.post("/add-call/post", json=body(**k))).status == want, k
        for k in ({"name": "a.exe"}, {"county": ""}): assert (await c.post("/add-call/read", data=form(**k))).status == 400
        assert (await c.post("/add-call/read", data=form(data=b"x" * (9 << 20)))).status == 413
        for u in ("read", "post", "locate"): assert (await c.post("/add-call/" + u, json=body(), headers={"Origin": "https://evil.example"})).status == 403
        assert (await c.post("/add-call/post", data="[]", headers={"Content-Type": "application/json"})).status == 400
        assert (await c.get("/public/tok/add-call")).status == 404
        assert not b.items
    go(tmp_path, monkeypatch, t)

def test_old_call_is_not_active(tmp_path, monkeypatch):
    async def t(c, b, add):
        await c.post("/add-call/post", json=body(time=time.time() - 7200))
        s = asyncio.create_task(b.sweeper()); await asyncio.sleep(0.05); s.cancel()
        assert not b.items and b.last_24h()[0]["status"] == "Inactive"
    go(tmp_path, monkeypatch, t)

def test_chatter_is_flagged(tmp_path, monkeypatch):
    async def t(c, b, add):
        d = await (await c.post("/add-call/read", data=form())).json(); assert not d["dispatch"] and not d["nature"] and not d["location"]["sure"]
    go(tmp_path, monkeypatch, t, reader=Reader(action="ignore"))
