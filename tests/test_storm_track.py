from scanmap.conditions import storm_track


def test_track():
    t = storm_track({"eventMotionDescription": ["2026-12-27T05:15:00-00:00...storm...264DEG...30KT...38.33,-75.62"]})
    assert t["toward"] == 84 and t["mph"] == 35 and (t["lat"], t["lon"]) == (38.33, -75.62) and t["at"] == 1798348500


def test_none():
    assert storm_track({}) is None and storm_track({"eventMotionDescription": ["garbled"]}) is None
