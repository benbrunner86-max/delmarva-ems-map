"""Keeps the map open full screen (kiosk mode, no browser bars) in Chromium on the virtual display that
ffmpeg films. Restarts Chromium if it exits, and every few hours so the stream never freezes."""
import os
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

URL = os.environ["MAP_URL"]
W, H = (int(x) for x in os.environ.get("STREAM_SIZE", "1280x720").split("x"))
RELOAD_HOURS = float(os.environ.get("RELOAD_HOURS", "6"))

with sync_playwright() as p:
    chrome = p.chromium.executable_path           # the Chromium that Playwright installed

profile = os.path.join(tempfile.gettempdir(), "delmarva-stream-profile")
args = [chrome, "--kiosk", URL, f"--window-size={W},{H}", "--window-position=0,0",
        f"--user-data-dir={profile}", "--autoplay-policy=no-user-gesture-required",
        "--no-first-run", "--no-default-browser-check", "--disable-infobars", "--noerrdialogs",
        "--disable-session-crashed-bubble", "--disable-features=Translate,MediaRouter", "--hide-scrollbars",
        "--password-store=basic", "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows"]
# Ubuntu 24.04 blocks the user namespaces Chromium's sandbox needs (AppArmor), so Chromium would exit at once.
# The browser only ever opens our own map page, in its own service account.
args += ["--no-sandbox", "--disable-dev-shm-usage"]

while True:
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        proc.wait(timeout=RELOAD_HOURS * 3600)
        print("browser: Chromium exited; starting it again", file=sys.stderr, flush=True)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
    time.sleep(5)
