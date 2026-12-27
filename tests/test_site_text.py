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
