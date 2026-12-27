import asyncio, json, time
import httpx, pytest
from modbot import bot as B
from modbot.rules import Rules

CFG = B.load_settings()
R = Rules(CFG)

BAD = {
 "curse": ["what the fuck happened", "holy sh1t", "f u c k this", "this is bullshit", "f*ck", "damn that's bad", "kick his ass"],
 "hate": ["go back to your country"],
 "name": ["I heard it was John Smith", "john smith got hurt", "Praying for Tammy Bradshaw", "Is it Michael J. Tull?", "Robert Wojcik was driving"],
 "address": ["It's at 1234 Ocean Gateway Dr", "fire at 27 Main St", "1200 block of Snow Hill Rd", "405 N Division Street", "house number 23", "he lives at 415"],
 "vehicle": ["a red pickup flipped", "It was a Honda", "blue Ford F-150", "2015 Dodge Charger", "white van in the ditch", "the truck was black", "silver four-door sedan"],
 "plate": ["tag 7AB1234", "plate number is ABC-1234", "Delaware tag 123456", "3CD4567 hit me"],
 "political": ["Trump would fix this", "typical democrats", "vote for him"],
 "caps": ["WHAT HAPPENED there", "THIS IS CRAZY", "oh MY GOD"],
 "graphic": ["blood everywhere", "he was decapitated", "I saw a dead body", "severed arm"],
 "blame": ["the driver was drunk", "that was her fault", "he ran the red light", "she was texting", "they had it coming", "the homeowner started the fire", "he shouldn't have been driving"],
 "legal": ["he was charged with manslaughter", "the lawsuit is pending", "she goes to court Monday", "his attorney says so"],
 "responders": ["EMS took forever", "those lazy cops", "the fire department is useless", "Dispatch messed up", "paramedics don't care"],
}
GOOD = ["What happened on Route 50?", "Crash at Rt 404 and Rt 16 near Denton", "Prayers for everyone involved", "Thank you EMS and fire crews!",
 "EMS on scene of an MVA in MD", "Is US 50 EB closed?", "Heavy smoke in St. Michaels", "Tornado WARNING for Kent County", "Hi from Queen Anne", "Love the music",
 "2 trees down on Ocean Dr", "3 cars involved on Main St", "Two car crash, 2 lanes blocked on Salisbury Blvd", "I live near James Taylor Road", "Engine 602 responding to Easton",
 "black ice on the bridge", "red fire truck just went by", "Hello Mike", "Thanks John! Stay safe", "The assistant said class is cancelled", "Any update on the fire in Cambridge?",
 "Route 13 Business is backed up", "Be careful, slow down for police", "That's a bad crash, hope police get there", "The volunteers are amazing", "I hear sirens in Ocean City", "Snow Hill Road is closed",
 "is it raining in Rehoboth", "911 call volume is high tonight", "Peninsula Regional is TidalHealth now", "How do I report a downed wire?", "Traffic is slow on 50, police are there", "10 minutes from Laurel", "Power is out for 500 people on Church St",
 "Medic 12 is transporting", "Good morning from Dover DE", "I passed 2 ambulances on Rt 1", "Grapefruit and cocktails at Dickens parade", "No bad weather tonight", "Christmas parade at 7 on Main Street"]

@pytest.mark.parametrize("rule,text", [(r, t) for r, ts in BAD.items() for t in ts])
def test_bad(rule, text):
    hit = R.check(text); assert hit, text
    assert hit[0] == rule or text in ("he was charged with manslaughter",), hit

@pytest.mark.parametrize("text", GOOD)
def test_good(text): assert R.check(text) is None

def test_welcome_is_allowed_length(): assert len(CFG["welcome"]) <= 200

def test_quota_lasts_all_day(monkeypatch):
    """24 hours of a busy chat must never overspend, and must keep reading to the end."""
    for busy in (0, .1, 1):
        q = B.Quota(10000, {}); t = 0.0; longest = 0
        monkeypatch.setattr(B.Quota, "seconds_left", property(lambda s: max(60, 86400 - t)))
        hour = -1
        while t < 86400:
            if int(t // 3600) != hour: hour = int(t // 3600); q.spend("write")
            if t % 600 < 5: q.spend("lookup")
            q.spend("read")
            w = B.next_wait(q, CFG, (t % 3600) < 3600 * busy); longest = max(longest, w); t += w
        print(busy, q.left, longest)
        assert q.left >= 0 and longest < 200

class AI:
    async def check(self, texts): return {i: "blame" for i, t in enumerate(texts) if "sneaky" in t}

def fake(calls):
    def msg(i, text, **a): return {"id": i, "snippet": {"type": "textMessageEvent", "textMessageDetails": {"messageText": text}}, "authorDetails": {"displayName": "x", **a}}
    def h(req):
        assert req.headers["authorization"] == "Bearer T"
        calls.append((req.method, req.url.path.split("v3/")[1], dict(req.url.params), req.content.decode()))
        if "liveBroadcasts" in req.url.path: return httpx.Response(200, json={"items": [{"snippet": {"title": "Map", "liveChatId": "C"}}]})
        if req.method == "GET": return httpx.Response(200, json={"nextPageToken": "P", "pollingIntervalMillis": 3000, "items": [
            msg("1", "hello all"), msg("2", "it was John Smith"), msg("3", "sneaky one"), msg("4", "WHAT IS THIS", isChatOwner=True), msg("5", "WHAT IS THIS", isChatModerator=True)]})
        return httpx.Response(204 if req.method == "DELETE" else 200, json=None if req.method == "DELETE" else {})
    return httpx.AsyncClient(transport=httpx.MockTransport(h))

@pytest.mark.parametrize("practice", [False, True])
def test_round(tmp_path, monkeypatch, practice):
    monkeypatch.setattr(B, "HOME", tmp_path); calls = []
    async def go():
        b = B.Bot(CFG, practice, lambda: "T", AI(), fake(calls))
        w = await b.step(); await b.step(); b.save(); return b, w
    b, w = asyncio.run(go())
    deletes = [c[2]["id"] for c in calls if c[0] == "DELETE"]; posts = [c for c in calls if c[0] == "POST"]
    assert deletes == ([] if practice else ["2", "3"]) and len(posts) == (0 if practice else 1)
    assert w == 10 and [c for c in calls if c[1] == "liveChat/messages" and c[0] == "GET"][1][2]["pageToken"] == "P"
    assert len((tmp_path / "modbot-log.jsonl").read_text().splitlines()) == 2
