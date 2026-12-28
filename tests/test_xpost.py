import asyncio, json, sys, time

import pytest

from xpost import text as T


def call(**k):
    return dict({"id": "a", "nature": "Residential Structure Fire", "category": "fire", "town": "Lewes", "county": "Sussex", "road": "Gravel Hill Rd",
                 "block": "20500 block", "first_called": time.time() - 60, "phase": "active", "lat": 38.77, "lon": -75.2}, **k)


def test_call_post():
    p = T.call_post(call())
    assert "Gravel Hill Rd, Lewes, Sussex County, DE" in p and "20500" not in p and T.size(p) <= 280
    for t in ("#StructureFire", "#LewesDE", "#SussexCountyDE", "#Delmarva", "#Delaware"):
        assert t in p


@pytest.mark.parametrize("n,c", [("Medical Emergency", "medical"), ("Bravo Fall", "medical"), ("Incident - no details available", "other"),
                                 ("Fire Alarm Residential", "fire"), ("Lift Assist", "other"), ("Overdose", "other")])
def test_never_posted(n, c):
    assert T.call_post(call(nature=n, category=c)) is None


def test_crash_wording():
    assert T.call_post(call(nature="Mvc - Bls", category="crash")).startswith("🚗 Crash: ")


def test_small_things():
    p = T.call_post(call(nature="F Lp Gas Leak", category="other", town="Talbot County", county="Talbot", road="Washington Street"))
    assert p.startswith("⚠️ LP Gas Leak: Washington Street, Talbot County, MD\n")
    import datetime as dt
    s = T.short_post("https://youtube.com/shorts/abc", dt.date(2026, 12, 28))
    assert s.count("http") == 1 and s.endswith("/shorts/abc") and "live stream" in s or "live 24/7" in s


def test_everything_fits():
    a = {"event": "High Wind Warning", "counties": T.MD + T.DE + T.VA, "ends": "2026-12-28T19:00:00-05:00", "note": "gusts to 65 mph " * 10}
    assert T.size(T.alert_post("High Wind Warning", [a])) <= 280
    assert T.size(T.call_post(call(cross_streets="Very Long Road Name Northbound at Another Very Long Road Name " * 5))) <= 280
    r = [{"id": k, "kind": "closure", "where": "Powell Farm Rd closed between Burbage Rd and Daisy Rd due to road work", "county": "Sussex"} for k in range(3)]
    assert T.size(T.roads_post(r, "Before you head out: road work on Delmarva")) <= 280


@pytest.fixture
def poster(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["xpost", "review"])
    import importlib
    monkeypatch.setenv("XPOST_DIR", str(tmp_path))
    sys.modules.pop("xpost.__main__", None)
    m = importlib.import_module("xpost.__main__")
    monkeypatch.setattr(m, "GAP", 0); monkeypatch.setattr(m, "SETTLE", 0); monkeypatch.setattr(m, "ROAD_HOURS", ())
    out = []

    class S:
        async def post(self, t): out.append(t)
    p = m.Poster(S()); p.out = out
    p.map = {"incidents": [], "conditions": {"alerts": []}}
    asyncio.run(p.look())
    return p


def go(p, n=2):
    for _ in range(n):
        asyncio.run(p.look())


def test_one_fire_from_three_companies(poster):
    poster.map["incidents"] = [call(id="a"), call(id="b", town="Milton", lat=38.78, lon=-75.31), call(id="c", town="Georgetown", lat=38.69, lon=-75.385)]
    go(poster, 4)
    assert len(poster.out) == 1


def test_alert_once_and_wider_later(poster):
    a = {"id": "1", "event": "High Wind Warning", "counties": ["Accomack"], "ends": None}
    poster.map["conditions"]["alerts"] = [a]; go(poster)
    poster.map["conditions"]["alerts"] = [dict(a, id="2")]; go(poster)
    assert len(poster.out) == 1                         # a reissue isn't news
    poster.map["conditions"]["alerts"] = [dict(a, id="3", counties=["Accomack", "Worcester"])]; go(poster)
    assert len(poster.out) == 2 and "Worcester" in poster.out[1]


def test_what_was_already_there_is_not_news(tmp_path, monkeypatch, poster):
    m = sys.modules["xpost.__main__"]
    m.STATE.unlink()
    q = m.Poster(poster.sender)
    q.map = {"incidents": [call()], "conditions": {"alerts": [{"id": "9", "event": "Flood Watch", "counties": ["Talbot"], "ends": None}]}}
    go(q, 3)
    assert poster.out == []


def test_old_road_work(poster):
    import datetime as dt
    m = sys.modules["xpost.__main__"]
    d = dt.date(2026, 12, 28)
    assert m.old({"where": "DE-9 is closed until July 3, 2026.", "detail": ""}, d)
    assert not m.old({"where": "Powell Farm Rd closed", "detail": "Seek alternate route. Until Fri, Jan 8, 2027."}, d)
