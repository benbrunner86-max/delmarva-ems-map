import asyncio, datetime as dt, json, time
import httpx, pytest
from modbot import bot as B, tornado as T
from scanmap.conditions import COUNTY_FIPS
CFG = B.load_settings(); SENT = "TAKE SHELTER IMMEDIATELY! Get to the lowest and innermost area of the building you are in. If you are in a mobile home, move to a more secure structure if it is safe."
fips = lambda n: next(k for k, v in COUNTY_FIPS.items() if v == n)
TEXT = """TORAKQ

The National Weather Service in Wakefield has issued a

* Tornado Warning for...
  Wicomico County in southeastern Maryland...

* Until 1245 AM EST.

* At 1215 AM EST, a severe thunderstorm capable of producing a tornado
  was located over Fruitland, or near Salisbury, moving east at 35 mph.

  HAZARD...Tornado.

  SOURCE...Radar indicated rotation.

* This dangerous storm will be near...
  Salisbury around 1225 AM EST.
  Powellville around 1235 AM EST."""
def feat(id="a", num="0012", text=TEXT, counties=("Wicomico",), mins=30, **k):
    return {"properties": {"id": id, "event": "Tornado Warning", "status": "Actual", "messageType": "Alert", "sent": "2026-12-27T00:15:00-05:00", "geocode": {"SAME": [fips(c) for c in counties]},
      "ends": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=mins)).isoformat(), "description": text, "parameters": {"VTEC": [f"/O.NEW.KAKQ.TO.W.{num}.261227T0515Z-261227T0545Z/"], "tornadoDetection": ["RADAR INDICATED"]}, **k}}

def msgs(f):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": [f]}))) as c: return [T.messages(w) for w in await T.active(c)]
    return asyncio.run(go())

def test_words():
    m = msgs(feat())[0]; print(*m, sep="\n")
    assert m[0].startswith("TORNADO WARNING: Wicomico County, in effect until ") and m[-1] == SENT
    assert m[1] == "At 12:15 AM, a severe thunderstorm capable of producing a tornado was located over Fruitland, or near Salisbury, moving east at 35 mph."
    assert "Salisbury around 12:25 AM" in m[2] and all(len(x) <= 200 for x in m)

def test_long_and_odd():
    long = TEXT.replace("Fruitland", "Fruitland and " + "Eden and " * 40)
    for t in (long, "", "Tornado."):
        m = msgs(feat(text=t, counties=("Wicomico", "Worcester", "Kent (DE)")))[0]
        assert all(0 < len(x) <= 200 for x in m) and m[-1] == SENT and "Kent, DE; Wicomico; Worcester Counties" in m[0]

def test_ignored():
    assert msgs(feat(status="Test")) == msgs(feat(messageType="Cancel")) == msgs(feat(mins=-1)) == msgs(feat(geocode={"SAME": ["024003"]})) == []

def bot(tmp_path, monkeypatch, alerts, posts, fail=0, live=True, practice=False):
    monkeypatch.setattr(B, "HOME", tmp_path); n = {"f": fail}
    async def nap(*a): pass
    monkeypatch.setattr(B.asyncio, "sleep", nap)
    def h(r):
        if "weather.gov" in r.url.host: return httpx.Response(200, json={"features": alerts})
        if "liveBroadcasts" in r.url.path: return httpx.Response(200, json={"items": [{"snippet": {"title": "Map", "liveChatId": "C"}}] if live else []})
        if n["f"]: n["f"] -= 1; return httpx.Response(429, json={"error": {"errors": [{"reason": "rateLimitExceeded"}]}})
        posts.append(json.loads(r.content)["snippet"]["textMessageDetails"]["messageText"]); return httpx.Response(200, json={})
    return B.Bot(CFG, practice, lambda: "T", None, httpx.AsyncClient(transport=httpx.MockTransport(h)))

def track(lat=38.33, lon=-75.65, ago=0): return {"VTEC": ["/O.NEW.KAKQ.TO.W.0012.261227T0515Z-261227T0545Z/"], "eventMotionDescription": [f"{dt.datetime.fromtimestamp(time.time()-ago, dt.timezone.utc).isoformat()}...storm...270DEG...30KT...{lat},{lon}"]}

def test_posting(tmp_path, monkeypatch):
    posts, alerts = [], [feat(parameters=track())]
    async def go():
        b = bot(tmp_path, monkeypatch, alerts, posts, fail=2); await b.tornado_step(); n = len(posts); assert n == 4 and posts[-1] == SENT and b.tornado_now
        await b.tornado_step(); assert len(posts) == n                                         # once
        b = bot(tmp_path, monkeypatch, alerts, posts); await b.tornado_step(); assert len(posts) == n  # not again after a restart
        b.state["tornado"]["KAKQ.0012.2026"]["spot_at"] -= 121; await b.tornado_step(); assert len(posts) == n + 1 and "estimated storm position" in posts[-1]
        alerts[0] = feat(id="b", text=TEXT.replace("Fruitland", "Willards"), parameters=track()); await b.tornado_step()    # the service's update: at once
        assert len(posts) == 2 * n + 1 and "Willards" in posts[n + 2]
        alerts.append(feat(id="c", num="0013", counties=("Sussex",))); await b.tornado_step(); assert "Sussex County" in posts[2 * n + 1]   # a second warning
        k = len(posts); del alerts[0]
        for _ in range(5): await b.tornado_step()
        assert len(posts) == k; await b.tornado_step(); assert posts[k:] == ["The Tornado Warning for Wicomico is no longer in effect. Stay alert: other warnings may still be active."]
        for _ in range(9): await b.tornado_step()
        assert len(posts) == k + 1
        alerts.clear()
        for _ in range(9): await b.tornado_step()
        assert len(posts) == k + 2 and not b.tornado_now
    asyncio.run(go())

def test_no_all_clear_if_reissued(tmp_path, monkeypatch):
    posts, alerts = [], [feat()]
    async def go():
        b = bot(tmp_path, monkeypatch, alerts, posts); await b.tornado_step(); alerts[0] = feat(id="z", num="0014")
        for _ in range(9): await b.tornado_step()
        assert len(posts) == 8 and not any("no longer" in p for p in posts)
    asyncio.run(go())

def test_estimate():
    mo = T.motion(track(ago=600)); assert mo["toward"] == 90 and 34 < mo["mph"] < 35
    e = T.estimate(mo, time.time()); print(e); assert "Salisbury" in e and "moving east at 35 mph" in e and len(e) <= 200
    assert T.estimate(mo, time.time() + 1300) == "" and T.motion({}) is None and T.motion({"eventMotionDescription": ["junk"]}) is None
    assert T.estimate({**mo, "lat": 36.0}, time.time()) == ""

def test_priorities(tmp_path, monkeypatch):
    async def go():
        b = bot(tmp_path, monkeypatch, [], []); b.tornado_now = True; b.quota.spend("read"); b.state["quota_used"] = 8000
        assert await b.step() == 30                                  # short on units: chat waits
        b.state["quota_used"] = 100; calls = []
        async def none(): return []
        async def hello(): calls.append(1)
        b.chat = "C"; b.chat_checked = time.time(); b.read = none; b.welcome = hello
        await b.step(); assert calls == []; b.tornado_now = False; await b.step(); assert calls == [1]
    asyncio.run(go())

def test_waits_for_stream_and_practice(tmp_path, monkeypatch):
    async def go():
        posts = []; b = bot(tmp_path, monkeypatch, [feat()], posts, live=False); await b.tornado_step(); assert posts == []
        b.chat = "C"; await b.tornado_step(); assert len(posts) == 4                        # goes out once the stream is live
        (tmp_path / "modbot-state.json").unlink(); posts = []; b = bot(tmp_path, monkeypatch, [feat()], posts, practice=True); await b.tornado_step(); assert posts == []
    asyncio.run(go())

def test_expiring_is_not_a_new_warning(tmp_path, monkeypatch):
    exp = lambda **k: feat(id="e", messageType="Update", text="The storm which prompted the warning has weakened below severe limits, and no longer appears capable of producing a tornado. Therefore, the warning will be allowed to expire.",
                      parameters={"VTEC": ["/O.EXP.KAKQ.TO.W.0012.000000T0000Z-261227T0545Z/"], "eventMotionDescription": track()["eventMotionDescription"]}, **k)
    async def go():
        posts, alerts = [], [exp()]; b = bot(tmp_path, monkeypatch, alerts, posts); await b.tornado_step(); assert posts == []       # never seen before: silent
        alerts[0] = feat(parameters=track()); await b.tornado_step(); assert len(posts) == 4
        alerts[0] = exp(); await b.tornado_step(); b.state["tornado"]["KAKQ.0012.2026"]["spot_at"] = 0; await b.tornado_step(); assert len(posts) == 4   # no shelter call, no positions
        alerts[0] = exp(mins=-1)
        for _ in range(9): await b.tornado_step()
        assert posts[4:] == ["The Tornado Warning for Wicomico is no longer in effect. Stay alert: other warnings may still be active."]
    asyncio.run(go())
def test_cancelled_for_one_county_only():
    can = feat(id="x", counties=("Wicomico",), parameters={"VTEC": ["/O.CAN.KAKQ.TO.W.0012.000000T0000Z-261227T0545Z/"]}); assert msgs(can) == []
