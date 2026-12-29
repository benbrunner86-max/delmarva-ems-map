"""Free road speeds: what counts as a live reading, and staying under TomTom's free amount."""
from scanmap import conditions as c


def seg(now, free, conf=1, closed=False, n=100):
    return {"currentSpeed": now, "freeFlowSpeed": free, "confidence": conf, "roadClosure": closed,
            "coordinates": {"coordinate": [{"latitude": 38 + i / 1000, "longitude": -75.5} for i in range(n)]}}


def test_levels_and_thinning():
    x = c.flow_road("US 13", seg(25, 39, .98))
    assert x["level"] == "red" and x["normal"] == 39 and len(x["line"]) <= 41 and x["line"][-1] == [38.099, -75.5]
    assert c.flow_road("a", seg(53, 53))["level"] == "green" and c.flow_road("a", seg(33, 40))["level"] == "yellow"


def test_not_live():
    assert c.flow_road("a", seg(37, 37, .5)) is None and c.flow_road("a", seg(37, 37, 1, True)) is None and c.flow_road("a", {}) is None


def test_stays_free():
    n = len(c.FLOW_SPOTS)
    assert n * (22 + 4) <= c.FLOW_DAY and n * (22 + 4) * 31 < c.FLOW_MONTH and c.FLOW_MONTH < 20000 and c.FLOW_DAY * 31 < 20000


def test_caps_stop_the_lookups(tmp_path, monkeypatch):
    import asyncio, json, time
    monkeypatch.setenv("SPEED_NORMAL_FILE", str(tmp_path / "n.json")); monkeypatch.setenv("TOMTOM_API_KEY", "x")
    asked = []

    class C:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def get(self, *a, **k): asked.append(1); raise RuntimeError
    monkeypatch.setattr(c.httpx, "AsyncClient", C)
    async def nap(_): pass
    monkeypatch.setattr(c.asyncio, "sleep", nap)
    t = time.gmtime()
    (tmp_path / "flow_usage.json").write_text(json.dumps({"day": time.strftime("%Y-%m-%d", t), "month": time.strftime("%Y-%m", t), "today": 0, "total": c.FLOW_MONTH - 5}))
    async def pub(_): pass
    asyncio.run(c.Conditions({}, pub).flow_spots()); assert not asked
    (tmp_path / "flow_usage.json").unlink()
    asyncio.run(c.Conditions({}, pub).flow_spots()); assert len(asked) == len(c.FLOW_SPOTS)
    assert json.loads((tmp_path / "flow_usage.json").read_text())["total"] == len(c.FLOW_SPOTS)
