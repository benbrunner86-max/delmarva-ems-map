import time
from scanmap.water import Water, read, place, headline
from xpost import text as T

OC = "Ocean City Issues Boil Water Advisory for 120th Street Bayside Area. The advisory will be lifted once tests are clear."


def test_reading():
    assert read(OC) == ("boil", False)
    assert read("Ocean City Lifts Boil Water Advisory for 120th Street Area") == ("boil", True)
    assert read("Boil water advisory lifted in Crisfield") == ("boil", True)
    assert read("Boil water advisory in Crisfield remains in effect until lifted") == ("boil", False)
    assert read("Water main break closes Race Street in Cambridge. Crews are on scene.") == ("main", False)
    assert read("Water main break in Lewes has been repaired") == ("main", True)
    for no in ("How to boil water during an advisory", "Council approves grant to end water main breaks in Easton", "Flushing in Dover; water main repair crews",
               "High water closes Route 13", "Firefighters rescue man from water", "Scheduled water outage in Denton Tuesday"):
        assert read(no) is None, no


def test_places():
    assert place(OC)[:2] == ("Ocean City", "Worcester")
    assert place("Crews on Cambridge St in Salisbury")[:2] == ("Salisbury", "Wicomico")
    assert place("Kent County, Delaware residents")[1] == "Kent (DE)"
    assert place("Newark, New Castle County")[1] == "New Castle"
    assert place("Baltimore County, Cockeysville") is None and place("Fort Washington area") is None


def test_life_of_a_notice():
    w, now, calls = Water(), time.time(), []
    w.on_change = lambda: calls.append(1)
    w.see("Water main break in Ocean City", "WBOC", now - 7200)
    w.see(OC, "Town of Ocean City", now - 3600)
    w.see("Ocean City boil water advisory: what to know", "WBOC", now - 1800)
    a = w.active()
    assert [x["title"] for x in a] == ["BOIL WATER ADVISORY"] and "Ocean City, Worcester County" in a[0]["text"] and len(calls) == 2
    w.see("Ocean City lifts boil water advisory", "WBOC", now - 60)
    assert w.active() == []
    w.see(OC, "Town of Ocean City", now - 3600)                  # the older story is still in the feed
    assert w.active() == []
    w.see("Boil water advisory for Crisfield", "WBOC", now - 80 * 3600); assert w.active() == []       # too old


def test_company_page():
    w = Water()
    w.page("Artesian Water", "\nNo outages to report at this time.\n"); assert w.active() == []
    w.page("Artesian Water", "\nWater main break in Middletown, crews are on site\n"); assert len(w.active()) == 1
    w.page("Artesian Water", "\nNo outages to report at this time.\n"); assert w.active() == []


def test_wording():
    assert headline("Main break at 1204 Race Street") == "Main break at Race Street"
    assert headline("St. Michaels issues boil water notice. More text") == "St. Michaels issues boil water notice"
    w = Water(); w.see(OC, "Town of Ocean City"); p = T.public_post(w.active()[0])
    assert "911" not in p and "Ocean City" in p and "one minute" in p and len(p) <= 280
