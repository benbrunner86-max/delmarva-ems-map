"""Run-log calls stamped ahead of the real time: shown with the real time, but only when they clearly just went out."""
import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scanmap import feeds

Z = ZoneInfo("America/New_York")


def rec(mins, nature="Structure Fire", address="12 Main St"):
    d = datetime.fromtimestamp(time.time() + mins * 60, Z)
    return {"month": d.strftime("%B"), "day": d.day, "year": d.year, "hour": d.hour, "minute": d.minute,
            "nature": nature, "location": "", "address": address, "city": "Lewes", "cross": "", "details": [], "when": ""}


@pytest.fixture
def look(monkeypatch):
    f = feeds.RunLogFeed("Lewes FD", "https://example.org/runs", "Sussex", town="Lewes")
    f._waited = True

    class Client:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def get(self, url): return type("R", (), {"text": ""})
    monkeypatch.setattr(feeds.httpx, "AsyncClient", Client)

    def go(*recs):
        monkeypatch.setattr(feeds, "parse_run_log", lambda page: list(recs))
        return asyncio.run(f.fetch())
    go.feed = f
    return go


OLD = rec(-400, "Fall", "9 Elm St")


@pytest.mark.parametrize("ahead", [6, 42, 100])
def test_new_call_gets_the_real_time(look, ahead):
    look(OLD)
    out = look(rec(ahead), OLD)
    assert len(out) == 1 and abs(out[0].posted_at - time.time()) < 5
    assert look(rec(ahead), OLD) == []                         # once


def test_not_confirmed_at_the_first_look(look):
    call = rec(42)
    assert look(call, OLD) == [] and look(call, OLD) == []


def test_not_confirmed_after_a_long_gap(look):
    look(OLD); look.feed.listed_at -= 3600
    assert look(rec(42), OLD) == []


def test_wrong_date(look):
    look(OLD)
    assert look(rec(24 * 60), OLD) == []


def test_changed_time_is_not_a_new_call(look):
    look(rec(-300), OLD)
    assert look(rec(42), OLD) == []


def test_different_log_is_not_a_new_call(look):
    look(rec(-500, "Alarm", "1 Oak St"))
    assert look(rec(50, "Alarm", "2 Oak St"), OLD) == []


def test_normal_calls_unchanged(look):
    assert len(look(rec(-10), OLD)) == 1


def test_same_kind_of_call_falling_off_the_page(look):
    med = ("Medical Emergency", "")
    look(rec(-60, "Alarm", "1 Oak St"), OLD, rec(-500, *med))
    assert len(look(rec(42, *med), rec(-60, "Alarm", "1 Oak St"), OLD)) == 1


def test_two_new_calls_at_once(look):
    look(OLD)
    assert len(look(rec(42), rec(39, "Fall", "2 Oak St"), OLD)) == 2
