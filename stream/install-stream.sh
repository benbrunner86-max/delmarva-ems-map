#!/usr/bin/env bash
# Sets up the 24/7 YouTube stream of the Delmarva Incidents Now map on this server
# (made for an Oracle Cloud Always Free Ampere server with Ubuntu; works on any Ubuntu 22.04/24.04).
# Run:  sudo bash install-stream.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo bash install-stream.sh"; exit 1; }
say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/delmarva-stream
ENV_FILE=/etc/delmarva-stream.env

say "Installing the screen, sound and video tools…"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q xvfb pulseaudio pulseaudio-utils ffmpeg python3-venv fonts-noto-core fonts-noto-color-emoji \
  fonts-dejavu-core ca-certificates libatomic1     # libatomic1: Playwright's helper needs it on Arm (Ampere) servers

say "Setting up the stream account and files…"
id -u streamer >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/streamer --shell /usr/sbin/nologin streamer
mkdir -p "$APP"
cp "$SRC_DIR/browser.py" "$SRC_DIR/run-stream.sh" "$APP/"
chmod +x "$APP/run-stream.sh"
if [[ ! -x "$APP/venv/bin/python" ]]; then python3 -m venv "$APP/venv"; fi
"$APP/venv/bin/pip" install -q --upgrade pip playwright
say "Installing the Chromium browser (a few minutes the first time)…"
PLAYWRIGHT_BROWSERS_PATH=$APP/browsers "$APP/venv/bin/python" -m playwright install --with-deps chromium
chown -R streamer:streamer "$APP"

if [[ -n "${STREAM_PRESET:-}" && -s "$STREAM_PRESET" ]]; then
  # shellcheck disable=SC1090
  source "$STREAM_PRESET"; keep=preset           # address and key were entered in Oracle Cloud Shell
elif [[ -f "$ENV_FILE" ]]; then
  read -r -p "Keep the saved map address and YouTube stream key? [Y/n] " keep
else
  keep=n
fi
if [[ "$keep" == preset ]]; then
  KEY="$YOUTUBE_STREAM_KEY"
fi
if [[ "$keep" == preset || "${keep,,}" == n* ]]; then
  if [[ "$keep" != preset ]]; then
  echo
  echo "Map address for the stream: the PUBLIC view, https://<your map>/public/<token>/"
  echo "(on the map server: sudo grep STREAM_TOKEN /etc/delmarva-ems.env)"
  read -r -p "Map address: " MAP_URL
  echo
  echo "YouTube stream key: YouTube Studio -> Create -> Go live -> Stream -> Stream key."
  echo "It stays hidden while you paste it."
  read -r -s -p "Stream key: " KEY; echo
  fi
  KEY="${KEY//[[:space:]]/}"
  half=$(( ${#KEY} / 2 ))
  if (( ${#KEY} % 2 == 0 && half > 0 )) && [[ "${KEY:0:half}" == "${KEY:half}" ]]; then
    KEY="${KEY:0:half}"; echo "The stream key was pasted twice; using it once."
  fi
  [[ -n "$KEY" && -n "$MAP_URL" ]] || { echo "Both are needed. Nothing was changed."; exit 1; }
  # a 1-core server can't film and encode 30 frames a second; the map barely moves, so 15 is plenty
  if [[ $(nproc) -lt 2 ]]; then FPS=15; KBPS=2000; X264=ultrafast; else FPS=30; KBPS=3000; X264=veryfast; fi
  umask 077
  cat > "$ENV_FILE" <<ENV
MAP_URL=$MAP_URL
YOUTUBE_STREAM_KEY=$KEY
STREAM_SIZE=1280x720
STREAM_FPS=$FPS
VIDEO_KBPS=$KBPS
X264_PRESET=$X264
PLAYWRIGHT_BROWSERS_PATH=$APP/browsers
ENV
  chown root:streamer "$ENV_FILE"; chmod 640 "$ENV_FILE"
fi

cat > /etc/systemd/system/delmarva-stream.service <<UNIT
[Unit]
Description=Delmarva Incidents Now 24/7 YouTube stream
After=network-online.target
Wants=network-online.target

[Service]
User=streamer
EnvironmentFile=$ENV_FILE
ExecStart=$APP/run-stream.sh
Restart=always
RestartSec=10
KillMode=control-group

[Install]
WantedBy=multi-user.target
UNIT
loginctl enable-linger streamer 2>/dev/null || true
systemctl daemon-reload
systemctl enable delmarva-stream
# stream/HOLD in the repo: set everything up but don't go live yet (another broadcast is still on the air;
# it gets ended first, then: sudo systemctl start delmarva-stream)
if [[ -f "$(dirname "$0")/HOLD" ]]; then
  echo "Stream installed and ready, holding: start it with  sudo systemctl start delmarva-stream"
else
  systemctl restart delmarva-stream
fi

say "Done. The stream starts in about 30 seconds."
cat <<TXT
  Check it:   sudo systemctl status delmarva-stream
  Watch log:  sudo journalctl -u delmarva-stream -f
  Stop it:    sudo systemctl stop delmarva-stream
  Change the key or address: sudo bash install-stream.sh  (answer n to keep)
TXT
