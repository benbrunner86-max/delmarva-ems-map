import json, time
import scanmap.incidents as I
from scanmap.feeds import parse_run_log
J = "Medical Emergency Members Links Backstage DEMRS Email Follow us on Facebook! Magnolia Fire Co. 2 North Main St. P.O. Box 55 Magnolia, DE 19962 302.335.3260 © 20"
def test_trim():
    assert I.title_text(J) == I.clean_details(J) == "Medical Emergency"
    assert I.spell_out("Reopened: " + J[:80]) == "Reopened: Medical Emergency"
    assert I.trim_site("Medical Emergency L Ive D Ispatch Listen To Live Fireground Radio From The Kent County") == "Medical Emergency"
    assert I.title_text("Withheld 1 2 3 4 5 6 7 8 9 10 11 14") == I.NO_DETAILS
    for ok in ("Alarms - Residential (Single)", "2 vehicles involved · 1 lane closed · Fire on scene", "Crash at Rt 1 and Rt 24", "Vehicle fire, 1234 Main St", "Fire at Members First Credit Union, Main St", "Broken link fence", ""): assert I.spell_out(ok) == ok
def test_last_call_on_page():
    for sep in (" ", "\n"):
        page = f"<p>Saturday, December 26, 2026 @ 21:10</p><p>Nature: Medical Emergency</p><p>City: Magnolia</p><p>Saturday, December 26, 2026 @ 20:24</p><p>Nature: Medical Emergency{sep}<a>Members</a> <a>Links</a> <a>Backstage</a> <a>DEMRS</a> <a>Email</a> Follow us on Facebook! Magnolia Fire Co. 2 North Main St. P.O. Box 55</p>"
        r = parse_run_log(page); assert [x["nature"] for x in r] == ["Medical Emergency"] * 2, r
        assert "Box" not in json.dumps(r) and "Facebook" not in json.dumps(r)
def test_saved_calls(tmp_path, monkeypatch):
    f = tmp_path / "h.json"; monkeypatch.setenv("HISTORY_FILE", str(f))
    i = I.Incident(county="Kent (DE)", town="Magnolia", nature="x", category="medical", details="x", street="", lat=39.073, lon=-75.477, precision="town", first_called=time.time() - 600, id="m", source="Calls").public()
    i.update(nature=J, label=J, details=J, last_heard=time.time(), cleared_at=time.time(), reports=[{"text": "Reopened: " + J, "time": "11:07 PM"}]); f.write_text(json.dumps({"m": i}))
    async def cb(*a, **k): pass
    d = I.IncidentBoard({}, cb).last_24h()[0]; assert d["nature"] == d["label"] == d["details"] == "Medical Emergency" and d["reports"][0]["text"] == "Reopened: Medical Emergency"

def mk(ts, key, **k):
    d = I.Incident(county="Kent (DE)", town="Magnolia", nature="Medical Emergency", category="medical", details="Medical Emergency, Magnolia", street=k.pop("street", ""), lat=39.073, lon=-75.477, precision="town", first_called=ts, id=k.pop("id"), source="Calls", chart_key=key)
    r = d.public(); r.update(street=d.street, chart_key=key, last_heard=ts, cleared_at=time.time() - 60, extra_keys=[], **k); return r
async def cb(*a, **k): pass
def test_twins_removed(tmp_path, monkeypatch):
    f = tmp_path / "h.json"; monkeypatch.setenv("HISTORY_FILE", str(f)); t = time.time() - 7200
    h = {"a": mk(t, f"runlog:Magnolia Fire Company:{int(t)}:{J}:", id="a"), "b": mk(t, f"runlog:Magnolia Fire Company:{int(t)}:Medical Emergency:", id="b"),
         "c": mk(t + 3600, f"runlog:Magnolia Fire Company:{int(t)+3600}:Medical Emergency:", id="c"), "d": mk(t, f"runlog:X:{int(t)}:Medical Emergency:1 A St", id="d", street="1 A St"), "e": mk(t, f"runlog:X:{int(t)}:Medical Emergency:9 B St", id="e", street="9 B St")}
    f.write_text(json.dumps(h)); assert set(I.IncidentBoard({}, cb).history) == {"b", "c", "d", "e"}
def test_later_emergency_is_its_own_call(tmp_path, monkeypatch):
    import asyncio
    f = tmp_path / "h.json"; monkeypatch.setenv("HISTORY_FILE", str(f)); t = time.time() - 9000; f.write_text(json.dumps({"a": {**mk(t, "runlog:M:1:Medical Emergency:", id="a"), "cleared_at": t + 2700}}))
    b = I.IncidentBoard({}, cb)
    asyncio.run(b.add(I.Incident(county="Kent (DE)", town="Magnolia", nature="Medical Emergency", category="medical", details="Medical Emergency, Magnolia", street="", lat=39.073, lon=-75.477, precision="town", first_called=time.time() - 60, source="Calls", chart_key="runlog:M:2:Medical Emergency:"), ""))
    assert len(b.history) == 2 and not b.history["a"]["reports"]
