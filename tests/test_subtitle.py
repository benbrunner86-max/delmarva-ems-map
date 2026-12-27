import asyncio, time, json
import httpx, pytest, run
import scanmap.incidents as I, scanmap.feeds as F
from scanmap.feeds import Report
from tests.test_confirm import board, feed, call, cb

def test_clean():
    c = I.clean_details
    assert c("Nature Withheld, Meadow St, Berlin") == "Meadow St, Berlin"
    assert c("Withheld Due To Medical, Townsend") == "Townsend"
    assert c("Withheld 1 2 3 4 5, Wyoming") == "Wyoming"
    assert c("Nature Withheld at Hyatt Place, Main St") == "Hyatt Place, Main St"
    for same in ("Structure Fire at Hyatt Place, Main St", "1 vehicle involved · no lanes closed", "Other Fire, Main St", "", "Fire, address withheld"): assert c(same) == same

def test_withheld_subtitle(board):
    feed(board, call("Nature Withheld")); d = board.last_24h()[0]
    assert d["nature"] == I.NO_DETAILS and d["details"] == "Meadow St, Berlin"
    n = board.items[d["id"]].last_heard; feed(board, call("Nature Withheld")); assert board.items[d["id"]].last_heard == n

class Chart:
    """Runs CHART's real reader on made-up pages of its feed."""
    def __init__(s, monkeypatch, b): s.row = None; s.b = b; s.f = F.ChartFeed("http://x", ["Talbot"]); s.mp = monkeypatch
    def show(s, **k):
        rows = [] if k is None else [{"id": 1, "county": "Talbot", "lat": 38.774, "lon": -76.076, "type": 2, "description": "Other @ US 50 AT DOVER RD", "incidentType": "Other", "startTime": time.time() * 1000, "vehicles": "0 vehicles involved.", **k}]
        real = httpx.AsyncClient
        s.mp.setattr(F.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": rows}))))
        async def go():
            for r in await s.f.fetch(): await run.handle_chart(r, s.b)
        asyncio.run(go()); s.mp.setattr(F.httpx, "AsyncClient", real)
        return s.b.last_24h()[0]

def test_traffic_feed(board, monkeypatch):
    c = Chart(monkeypatch, board)
    d = c.show(); assert d["details"] == "no lanes closed" and d["nature"] == I.NO_DETAILS
    d = c.show(vehicles="2 vehicles involved.", participants=["Fire Dept"], participantOnScene=True)
    assert d["details"] == "2 vehicles involved · no lanes closed · Fire on scene" and d["reports"] == []       # no false "Lanes reopened"
    d = c.show(vehicles="2 vehicles involved.", lanesStatus="1 lane closed", incidentType="Collision, Personal Injury")
    assert d["nature"] == "Collision, Personal Injury" and d["category"] == "crash" and "1 lane closed" in d["details"]
    d = c.show(vehicles="2 vehicles involved.", incidentType="Collision, Personal Injury")
    assert d["details"] == "2 vehicles involved · no lanes closed" and [r["text"] for r in d["reports"]] == ["1 lane closed", "Lanes reopened"]

def test_restart_no_false_update(board, monkeypatch):
    Chart(monkeypatch, board).show(); again = I.IncidentBoard({}, cb)
    assert Chart(monkeypatch, again).show()["reports"] == []

def test_slowdown_note_goes_once_confirmed(board):
    i = lambda n, s, d: I.Incident(county="Talbot", town="Easton", nature=n, category="crash", details=d, street="US 50", lat=38.774, lon=-76.076, precision="street", first_called=time.time(), source=s, chart_key=n)
    async def go():
        await board.add(i("Sudden slowdown: possible crash", "Speeds", "Slow. Not confirmed: shown until speeds recover"), "")
        await board.add(i("Crash (traffic report)", "TomTom", "Accident · traffic delayed about 9 min"), "")
    asyncio.run(go()); assert board.last_24h()[0]["details"] == "Accident · traffic delayed about 9 min"

def test_zero_vehicles(board, monkeypatch):
    c = I.clean_details
    assert c("0 vehicles involved · no lanes closed") == "no lanes closed" and c("0 vehicles involved.") == ""
    for same in ("10 vehicles involved · no lanes closed", "1 vehicle involved · 1 lane closed", "20 vehicles involved"): assert c(same) == same
    f = Chart(monkeypatch, board)
    assert f.show()["details"] == "no lanes closed"
    assert f.show(vehicles="1 vehicle involved.")["details"] == "1 vehicle involved · no lanes closed"
    assert f.show(vehicles="3 vehicles involved.")["details"] == "3 vehicles involved · no lanes closed"
