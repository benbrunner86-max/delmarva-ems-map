#!/usr/bin/env python3
"""Posts the daily forecast Short to the channel through the YouTube Data API (official upload).

  Sign-in (once, run by tools/set_youtube.sh):  python3 tools/youtube_upload.py auth
      Shows a code; on any phone or computer go to google.com/device, enter it, sign in with the
      channel's Google account and allow. The server keeps only a refresh token (youtube_token.json,
      readable by the bot's user only). Revoke any time at myaccount.google.com > Security.
  Upload:  python3 tools/youtube_upload.py upload FILE.mp4 FILE.txt
      Uploads as private, scheduled to go public at SHORT_PUBLISH_AT (default 07:00 Eastern).

Needs YT_CLIENT_ID and YT_CLIENT_SECRET in the env file (an OAuth client of the type
"TVs and Limited Input devices" in the Google Cloud project, with the YouTube Data API v3 on).
"""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

TZ = ZoneInfo("America/New_York")
TOKEN = Path(os.environ.get("YT_TOKEN_FILE") or Path.home() / "youtube_token.json")
SCOPE = "https://www.googleapis.com/auth/youtube"     # the device sign-in allows this scope (it includes uploads)


def client():
    cid, sec = os.environ.get("YT_CLIENT_ID", "").strip(), os.environ.get("YT_CLIENT_SECRET", "").strip()
    if not cid or not sec:
        sys.exit("YT_CLIENT_ID / YT_CLIENT_SECRET aren't set: run  sudo bash tools/set_youtube.sh")
    return cid, sec


def auth():
    cid, sec = client()
    r = httpx.post("https://oauth2.googleapis.com/device/code", data={"client_id": cid, "scope": SCOPE}, timeout=30)
    if r.status_code != 200:
        sys.exit(f"Google refused the sign-in request: {r.text}")
    d = r.json()
    print("\n  1. On your phone or computer, open:  " + d["verification_url"])
    print("  2. Enter this code:                  " + d["user_code"])
    print("  3. Sign in with the CHANNEL's Google account (gohavefunmedia), then Allow.")
    print("     If Google says the app isn't verified: Advanced > Go to ... (it's your own project).\n")
    print("  Waiting for you to allow (up to 15 minutes)…", flush=True)
    end = time.time() + d.get("expires_in", 900)
    while time.time() < end:
        time.sleep(d.get("interval", 5))
        t = httpx.post("https://oauth2.googleapis.com/token", timeout=30, data={
            "client_id": cid, "client_secret": sec, "device_code": d["device_code"],
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}).json()
        if "refresh_token" in t:
            TOKEN.write_text(json.dumps({"refresh_token": t["refresh_token"]}))
            os.chmod(TOKEN, 0o600)
            ch = httpx.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet", "mine": "true"},
                           headers={"Authorization": f"Bearer {t['access_token']}"}, timeout=30).json()
            names = [i["snippet"]["title"] for i in ch.get("items", [])]
            print(f"\n  Signed in. Daily Shorts will post to: {', '.join(names) or '(no channel found on that account!)'}")
            return
        err = t.get("error")
        if err == "slow_down":
            time.sleep(5)
        elif err not in ("authorization_pending",):
            sys.exit(f"\n  Sign-in stopped: {err} {t.get('error_description', '')}")
    sys.exit("\n  The code expired. Run the setup again.")


def access_token():
    cid, sec = client()
    rt = json.loads(TOKEN.read_text())["refresh_token"]
    r = httpx.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "client_id": cid, "client_secret": sec, "refresh_token": rt, "grant_type": "refresh_token"})
    if r.status_code != 200:
        raise RuntimeError(f"YouTube sign-in no longer works ({r.text[:200]}): run sudo bash tools/set_youtube.sh again")
    return r.json()["access_token"]


def publish_time(now=None):
    """Today's publish time (or tomorrow's, if today's has passed), as UTC RFC 3339."""
    now = now or dt.datetime.now(TZ)
    hh, mm = (os.environ.get("SHORT_PUBLISH_AT") or "07:00").split(":")
    t = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    if t <= now + dt.timedelta(minutes=10):
        t += dt.timedelta(days=1)
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), t


def upload(mp4: Path, txt: Path):
    title, _, desc = txt.read_text().partition("\n\n")
    tags = [w.lstrip("#") for w in desc.split() if w.startswith("#")]
    when, local = publish_time()
    meta = {"snippet": {"title": title.strip()[:100], "description": desc.strip()[:4900], "tags": tags[:15],
                        "categoryId": "25", "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": {"privacyStatus": "private", "publishAt": when, "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": False, "embeddable": True}}
    tok = access_token()
    size = mp4.stat().st_size
    r = httpx.post("https://www.googleapis.com/upload/youtube/v3/videos",
                   params={"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "true"},
                   headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8",
                            "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                   content=json.dumps(meta), timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"YouTube didn't start the upload: {r.status_code} {r.text[:300]}")
    url = r.headers["Location"]
    for attempt in range(5):
        try:
            with mp4.open("rb") as f:
                u = httpx.put(url, content=f.read(), headers={"Content-Type": "video/mp4"}, timeout=600)
            if u.status_code in (200, 201):
                v = u.json()
                return v["id"], local, v.get("status", {})
            if u.status_code < 500:
                raise RuntimeError(f"Upload refused: {u.status_code} {u.text[:300]}")
        except httpx.TransportError:
            pass
        time.sleep(20 * (attempt + 1))
    raise RuntimeError("Upload kept failing")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "auth":
        auth()
    elif len(sys.argv) >= 4 and sys.argv[1] == "upload":
        vid, local, st = upload(Path(sys.argv[2]), Path(sys.argv[3]))
        print(f"Uploaded https://youtube.com/shorts/{vid}  (goes public {local:%a %-I:%M %p}; status {st})")
    else:
        print(__doc__)
