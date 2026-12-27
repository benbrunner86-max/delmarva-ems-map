import json, time
import scanmap.incidents as I
from tests.test_confirm import board, feed, call
def test_words():
    for n in ("Bravo Obvious Death", "Delta Pregnancy / Miscarriage", "Suicidal Subject", "Expected Death", "Sexual Assault", "DOA", "Attempted Suicide", "Psychiatric / Suicide Attempt", "Strangulation / Hanging"): assert I.title_text(n) == "Medical Emergency", n
    assert I.clean_details("Bravo Obvious Death, Main St, Dover") == "Medical Emergency, Main St, Dover"
    assert I.spell_out("Reopened: Bravo Obvious Death: Bravo Obvious Death, Main St") == "Reopened: Medical Emergency: Medical Emergency, Main St"
    for ok in ("Delta Fall", "Charlie Stroke / Tia", "Delta Assault", "Tree limb hanging over road", "Rapid water rescue", "Collision, Fatality", "Dead End Rd wires down", "Deathridge", I.NO_DETAILS, ""): assert I.spell_out(ok) == ok, ok
def test_everywhere_on_the_map(board):
    feed(board, call("Bravo Obvious Death")); shown = json.dumps(board.snapshot()) + json.dumps([{k: v for k, v in r.items() if k not in ("chart_key", "extra_keys")} for r in board.last_24h()])
    assert "death" not in shown.lower() and board.last_24h()[0]["nature"] == "Medical Emergency"
