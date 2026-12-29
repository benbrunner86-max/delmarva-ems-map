import asyncio, json, os, time
from scanmap.conditions import Conditions


def test_a_restart_keeps_the_alerts(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDITIONS_FILE", str(tmp_path / "c.json"))
    a = Conditions({}, None)
    a.state["alerts"] = [{"id": 1, "ends": "2099-01-01T00:00:00-05:00"}, {"id": 2, "ends": "2020-01-01T00:00:00-05:00"}, {"id": 3, "ends": None}]
    a.state["public_alerts"] = [{"title": "SILVER ALERT"}]
    a.remember()
    b = Conditions({}, None)
    assert b.recall() and [x["id"] for x in b.state["alerts"]] == [1, 3] and b.state["public_alerts"] == []
    os.utime(tmp_path / "c.json", (time.time() - 7200,) * 2)
    assert not Conditions({}, None).recall()                     # too old to trust
