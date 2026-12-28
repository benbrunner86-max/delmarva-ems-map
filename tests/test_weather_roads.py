"""Delaware flooding and weather closures, and no house numbers in road notices."""
from scanmap.conditions import no_house_number, weather_road as w


def test_flooding():
    assert w("W", "COASTAL HWY (DE-1) AT SUGAR HILL RD: FLOODING", "USE CAUTION.") == \
        ("flood", "Coastal Hwy (DE-1) at Sugar Hill Rd", "Flooding on the road. Use caution.")
    assert w("W", "HARDSCRABBLE RD NEAR HOMESTEAD RD: FLOODING ON ROADWAY", "USE CAUTION.")[2] == "Flooding on the road. Use caution."


def test_closed():
    k, where, note = w("W", "TUB MILL POND RD NEAR FORK BRANCH RD CLOSED DUE TO FLOODING", "SEEK ALTERNATE ROUTE")
    assert (k, where, note) == ("closure", "Tub Mill Pond Rd near Fork Branch Rd closed due to flooding", "Seek alternate route")


def test_house_numbers_are_dropped():
    assert w("W", "FLOODING ON EAST TRAP POND RD NEAR 30233 EAST TRAP POND RD IN LAUREL", "")[1] == "East Trap Pond Rd in Laurel"
    assert w("W", "FLOODING ON CHESTNUT ST NEAR 36 CHESTNUT ST", "")[1] == "Chestnut St"
    assert no_house_number("DOWNED TREE IN ROAD AT 681 CLAYTON DELANEY RD") == "DOWNED TREE IN ROAD ON CLAYTON DELANEY RD"
    assert no_house_number("US-13 NORTHBOUND AT PADDOCK RD") == "US-13 NORTHBOUND AT PADDOCK RD"


def test_not_flooding_or_closed():
    assert w("W", "I-495 REDUCED SPEED LIMIT TO 55 MPH DUE TO WEATHER", "USE CAUTION") is None
    assert w("C", "X RD CLOSED DUE TO FLOODING", "") is None


def test_snow_emergency():
    from scanmap.conditions import MD_COUNTIES, snow_emergency
    rows = [{"name": "Garrett", "timeLifted": -1}, {"name": "Talbot", "timeLifted": -1}, {"name": "Queen Anne's County", "timeLifted": -1},
            {"name": "Cecil", "timeLifted": 1798440000000}]
    a = snow_emergency(rows, MD_COUNTIES)
    assert a["counties"] == ["Queen Anne's", "Talbot"] and a["event"] == "Snow Emergency" and a["kind"] == "warning"
    assert snow_emergency(rows[:1], MD_COUNTIES) is None and snow_emergency([], MD_COUNTIES) is None


def test_snow_emergency_post():
    from scanmap.conditions import MD_COUNTIES, snow_emergency
    from xpost.text import alert_post, size
    t = alert_post("Snow Emergency", [snow_emergency([{"name": "Talbot"}], MD_COUNTIES)])
    assert "SNOW EMERGENCY" in t and "Talbot" in t and "until" not in t.lower() and size(t) <= 280


def test_maryland_weather_event():
    from scanmap.conditions import md_weather_road
    x = {"id": "9", "text": "Weather Service Event @ US 50 EAST/WEST AT MM 32.4 FOG WARNINGS", "county": "Queen Anne's", "lat": 39.0, "lon": -76.4}
    r = md_weather_road(x)
    assert r["kind"] == "weather" and r["where"].startswith("US 50 East/West at")
    assert md_weather_road(dict(x, text="Weather Service Event @ MD 349 AT WILLOW CREEK DR HIGH WATER"))["kind"] == "flood"


def test_chart_keeps_backups_and_weather_apart_from_calls(monkeypatch):
    import asyncio
    from scanmap import feeds
    rows = {"data": [{"type": 251, "id": "a", "county": "Queen Anne's", "description": "Congestion Event @ US 50", "lat": 38.97, "lon": -76.3},
                     {"type": 253, "id": "b", "county": "Wicomico", "description": "Weather Service Event @ MD 349", "lat": 38.3, "lon": -75.7}]}

    class R:
        def json(self): return rows

    class C:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def get(self, u): return R()
    monkeypatch.setattr(feeds.httpx, "AsyncClient", C)
    out = asyncio.run(feeds.ChartFeed("u", ["Queen Anne's", "Wicomico"]).fetch())
    assert out == [] and feeds.ChartFeed.backups == [[38.97, -76.3]] and feeds.ChartFeed.weather[0]["county"] == "Wicomico"
