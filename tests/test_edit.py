import asyncio, time
from scanmap.incidents import Incident, IncidentBoard


def test_hand_wording_sticks(tmp_path, monkeypatch):
    monkeypatch.setenv("HISTORY_FILE", str(tmp_path / "h.json"))

    async def go():
        async def cb(*a, **k): pass
        b = IncidentBoard({}, cb)
        i = Incident(county="Talbot", town="Easton", nature="Collision, Personal Injury", category="crash", details="2 vehicles involved · All lanes open",
                     street="US 50", lat=38.77, lon=-76.07, precision="street", first_called=time.time(), source="CHART", chart_key="chart:1")
        b.items[i.id] = i
        assert await b.edit(i.id, nature="Crash", details="Expect delays", traffic_note="Expect delays")
        await b.refresh(i.id, details="3 vehicles involved", traffic_note="Lanes reopened")      # the feed moves on
        b2 = IncidentBoard({}, cb)                                                               # and a restart
        for d in (b.snapshot()[0], b.last_24h()[0], b2.snapshot()[0]):
            assert (d["nature"], d["label"], d["details"], d["traffic_note"]) == ("Crash", "Crash", "Expect delays", "Expect delays")
        assert not await b.edit("nope", nature="x") and not await b.edit(i.id, lat="1")
    asyncio.run(go())
