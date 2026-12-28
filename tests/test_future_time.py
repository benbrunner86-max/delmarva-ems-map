import time

from scanmap.feeds import Report


def test_a_call_is_never_stamped_later_than_now():
    r = Report("Calls", "Some VFC", "Chest pain", posted_at=time.time() + 7 * 60)
    assert r.posted_at <= time.time()


def test_past_times_are_kept():
    t = time.time() - 600
    assert Report("Calls", "Some VFC", "Chest pain", posted_at=t).posted_at == t
