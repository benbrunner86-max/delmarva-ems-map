import asyncio, json, time
import pytest, run
import scanmap.incidents as I
from scanmap.feeds import Report

T = time.time() - 3600       # an hour ago, so "T + 25 minutes" is still in the past
class Geo:
    async def locate(self, street, town, county): return {"lat": 38.32 if town == "Berlin" else 38.17, "lon": -75.21, "precision": "street" if street else "town", "town": town, "county": county}
async def cb(*a, **k): pass

def call(nature, street="Meadow St", ts=T, city="Berlin", key=None):
    text = nature + (f", {street}" if street else "") + f", {city}"
    return Report("Calls", "Berlin FC", text, county="Worcester", posted_at=ts, key=key or f"{nature}{ts}{street}", fields={"nature": nature, "city": city, "street": street, "text": text})

@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setenv("HISTORY_FILE", str(tmp_path / "h.json")); return I.IncidentBoard({}, cb)
def feed(b, *reps):
    async def go():
        for r in reps: await run.handle_call(r, b, Geo())
    asyncio.run(go())
titles = lambda b: sorted(d["nature"] for d in b.last_24h())

def test_named_by_later_listing(board):
    feed(board, call("Nature Withheld"), call("Chest Pain", ts=T + 120))
    assert titles(board) == ["Chest Pain"] and "Withheld" not in board.last_24h()[0]["details"]
def test_other_category(board):
    feed(board, call("Nature Withheld"), call("Structure Fire", street="Meadow Street"))
    assert titles(board) == ["Structure Fire"] and board.last_24h()[0]["category"] == "fire"
def test_same_minute_no_address(board):
    feed(board, call("Withheld Due To Medical", street=""), call("Fall Injury", street="Main St"))
    assert titles(board) == ["Fall Injury"]
@pytest.mark.parametrize("k", [dict(street="Main St"), dict(ts=T + 1500), dict(city="Snow Hill")])
def test_unrelated_calls_never_rename(board, k):
    feed(board, call("Nature Withheld"), call("Chest Pain", **k))
    assert titles(board) == ["Chest Pain", I.NO_DETAILS]
def test_no_address_different_minute(board):
    feed(board, call("Nature Withheld", street=""), call("Chest Pain", street="", ts=T + 300))
    assert titles(board) == ["Chest Pain", I.NO_DETAILS]
def test_named_first(board):
    feed(board, call("Chest Pain"), call("Nature Withheld", ts=T + 60)); assert titles(board) == ["Chest Pain"]
def test_already_cleared(board):
    feed(board, call("Nature Withheld")); i = next(iter(board.items)); board._cleared(i); del board.items[i]
    feed(board, call("Chest Pain")); assert titles(board) == ["Chest Pain"] and not board.items
def test_restart(board):
    a, b = call("Nature Withheld", key="a"), call("Chest Pain", street="Meadow Street", key="b"); feed(board, a, b)
    again = I.IncidentBoard({}, cb); feed(again, a, b)
    assert titles(again) == ["Chest Pain"] and "Withheld" not in again.last_24h()[0]["details"]
def test_road_feeds(board):
    def inc(n, src, cat, **k): return I.Incident(county="Talbot", town="Easton", nature=n, category=cat, details="d", street="US 50", lat=38.774, lon=-76.076, precision="street", first_called=time.time(), source=src, chart_key=n, **k)
    async def go():
        await board.add(inc("Other", "CHART", "other"), "")
        await board.add(inc("Sudden slowdown: possible crash", "Speeds", "crash"), ""); assert titles(board) == [I.NO_DETAILS]
        nb = Report("Nextdoor", "Neighbor", "x", official=False); i = next(iter(board.items))
        await board.attach(i, nb, "x", "Shooting", "other"); assert titles(board) == [I.NO_DETAILS]
        await board.add(inc("Crash (traffic report)", "TomTom", "crash"), ""); assert titles(board) == ["Crash (traffic report)"]
    asyncio.run(go())
def test_chart_type_changes(board):
    def rep(t): return Report("CHART", "MD CHART", t, county="Talbot", lat=38.774, lon=-76.076, key="c1", posted_at=time.time(), fields={"type": t, "where": "US 50 AT DOVER RD"})
    async def go():
        await run.handle_chart(rep("Other"), board); assert titles(board) == [I.NO_DETAILS]
        await run.handle_chart(rep("Collision, Personal Injury"), board)
    asyncio.run(go()); assert titles(board) == ["Collision, Personal Injury"]
