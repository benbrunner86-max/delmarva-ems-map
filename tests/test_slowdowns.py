"""Red means a slowdown: learned normal speeds, and congestion reported by HERE."""
from scanmap.conditions import NORMAL_MIN, level_for
from scanmap.feeds import here_shape


def test_cutoffs_until_a_sensor_is_learned():
    assert level_for(28, []) == "red" and level_for(40, [40] * (NORMAL_MIN - 1)) == "yellow" and level_for(55, []) == "green"


def test_slow_road_is_green_at_its_normal_speed():
    past = [38, 39, 40, 41] * 20
    assert level_for(39, past) == "green" and level_for(34, past) == "yellow" and level_for(28, past) == "red"


def test_highway_slowdown_is_red_well_above_the_cutoff():
    assert level_for(46, [64, 65, 66] * 20) == "red"


def test_here_shape_is_thinned_and_keeps_both_ends():
    pts = [{"lat": 38 + i / 1000, "lng": -75.5} for i in range(200)]
    out = here_shape({"location": {"shape": {"links": [{"points": pts[:90]}, {"points": pts[90:]}]}}})
    assert len(out) <= 41 and out[0] == [38.0, -75.5] and out[-1] == [38.199, -75.5]
    assert here_shape({}) == []
