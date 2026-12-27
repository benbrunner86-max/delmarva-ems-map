"""python -m modbot                    run the bot (MODBOT_PRACTICE=1: only log what it would do)
python -m modbot test "a message"   see what the rules say about a message
python -m modbot review             list what was deleted, and why"""
import asyncio
import datetime as dt
import json
import logging
import os
import sys

from .bot import HOME, Bot, load_settings
from .rules import LABELS, Rules


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "test":
        from .ai import SecondLook
        text = " ".join(sys.argv[2:])
        hit = Rules(load_settings()).check(text)
        if hit:
            print(f"DELETE: {LABELS[hit[0]]} ({hit[1]})")
        else:
            flags = asyncio.run(SecondLook().check([text]))
            print(f"DELETE: {LABELS[flags[0]]} (AI)" if flags else "OK")
    elif cmd == "review":
        f = HOME / "modbot-log.jsonl"
        for ln in f.read_text().splitlines()[-100:] if f.exists() else []:
            d = json.loads(ln)
            print(f"{dt.datetime.fromtimestamp(d['at']):%b %d %H:%M}  [{LABELS[d['rule']]}; {d['why']}; {d['result']}]  {d['who']}: {d['text']}")
    elif cmd == "run":
        from tools.youtube_upload import access_token
        from .ai import SecondLook
        practice = os.environ.get("MODBOT_PRACTICE", "") == "1"
        asyncio.run(Bot(load_settings(), practice, access_token, SecondLook()).run())
    else:
        print(__doc__)


main()
