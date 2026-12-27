import asyncio, json, time
import scanmap.incidents as I

def test_titles():
    for t in ("Other", "OTHER", "other ", "Withheld", "Nature Withheld", "Withheld Due To Medical", "Other Incident", "Nature: Withheld", "Call Type Withheld", "Information Withheld"):
        assert I.title_text(t) == I.NO_DETAILS, t
    for t in ("Other Fire", "Structure Fire", "Incident", "Mother In Labor", "Disabled In Roadway", "EFD", "", "Fire - Address Withheld", "Another Crash"):
        assert I.title_text(t) != I.NO_DETAILS, t
    assert I.title_text(I.NO_DETAILS) == I.NO_DETAILS

def inc(n, **k):
    a = dict(county="Talbot", town="Easton", nature=n, category="other", details="Nature Withheld, Main St", street="Main St", lat=38.774, lon=-76.076, precision="street", first_called=time.time()); a.update(k)
    return I.Incident(**a)

def test_board(tmp_path, monkeypatch):
    f = tmp_path / "h.json"; monkeypatch.setenv("HISTORY_FILE", str(f))
    old = inc("Nature Withheld", id="old").public(); old.update(nature="Nature Withheld", label="Nature Withheld", last_heard=time.time())
    f.write_text(json.dumps({"old": old}))
    async def cb(*a, **k): pass
    async def go():
        b = I.IncidentBoard({}, cb); assert b.snapshot()[0]["nature"] == I.NO_DETAILS          # already on the map
        assert b.history["old"]["label"] == I.NO_DETAILS                                      # and in the 24-hour list
        await b.add(inc("Other", id="n", lat=38.4, lon=-75.6, town="Salisbury", county="Wicomico"), "x")
        s = {d["id"]: d for d in b.snapshot()}; assert s["n"]["nature"] == s["n"]["label"] == I.NO_DETAILS
        b.items["n"].phase = "traffic"; assert b.items["n"].public()["label"] == "Possible traffic impact because of an incident"
        await b.update("n", {"nature": "Vehicle Fire"}, "x"); await b.update("n", {"nature": "Other"}, "x")
        assert b.items["n"].nature == "Vehicle Fire"
    asyncio.run(go())
