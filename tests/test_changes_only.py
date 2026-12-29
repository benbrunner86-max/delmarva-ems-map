"""Open pages get the whole board once, then only what changed (data leaving the server costs money)."""
import asyncio, json, math
from scanmap.server import LiveServer
from scanmap.conditions import thin


def got(q):
    out = []
    while not q.empty():
        out.append(json.loads(q.get_nowait()))
    return out


def test_only_changes_are_sent():
    async def go():
        s = LiveServer({}); q, pub = asyncio.Queue(50), asyncio.Queue(50)
        s.clients = {q: False, pub: True}
        cond = {"alerts": [{"id": 1}], "speeds": [1], "updated": 1, "public_alerts": [{"title": "x", "private": True}]}
        await s.publish_conditions(cond); got(q); got(pub)
        cond["updated"] = 2
        await s.publish_conditions(cond)
        assert got(q) == [] and got(pub) == []                       # nothing changed: nothing sent
        cond["speeds"] = [2]
        await s.publish_conditions(cond)
        assert got(q) == [{"changed": {"speeds": [2]}}]
        got(pub)
        cond["public_alerts"].append({"title": "y", "private": True})
        await s.publish_conditions(cond)
        assert got(pub) == [] and len(got(q)) == 1                   # private ones never reach the stream
        a, b = {"id": "a", "n": 1}, {"id": "b", "n": 1}
        await s.publish([a]); assert got(q) == [{"rows": [a], "order": ["a"], "focus": None}]
        await s.publish([b, a], "b"); assert got(q) == [{"rows": [b], "order": ["b", "a"], "focus": "b"}]
        await s.publish([b, a]); assert got(q) == []
        a["n"] = 2                                                   # changed in place
        await s.publish([b, a]); assert got(q) == [{"rows": [a], "order": None, "focus": None}]
        await s.publish([a]); assert got(q) == [{"rows": [], "order": ["a"], "focus": None}]
    asyncio.run(go())


def test_thin_outlines():
    big = [[-75 + math.cos(i / 1000) * .5 + .0005 * math.sin(i), 38 + math.sin(i / 1000) * .5] for i in range(6283)]
    big.append(big[0])
    r = thin({"type": "Polygon", "coordinates": [big]})["coordinates"][0]
    assert 20 < len(r) < 120 and abs(r[0][0] - r[-1][0]) < 1e-3
    small = {"type": "Polygon", "coordinates": [[[-75, 38], [-75.1, 38], [-75.1, 38.12345678], [-75, 38]]]}
    assert thin(small) == small
