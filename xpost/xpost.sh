#!/usr/bin/env bash
# Posts calls, alerts, road work and the daily Short to X, through Buffer. On the map server, from the delmarva-ems-map folder:
#   sudo bash xpost/xpost.sh practice   install/update; it only writes down what it would post
#   sudo bash xpost/xpost.sh on         install/update; it posts for real (needs the Buffer key: sudo bash set-key.sh, then 8)
#   sudo bash xpost/xpost.sh off        stop it
#   sudo bash xpost/xpost.sh review     the latest posts, or would-be posts
#   sudo bash xpost/xpost.sh preview    what it would say about what's on the map now
#   sudo bash xpost/xpost.sh check      test the Buffer key and find the X account
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo"; exit 1; }
APP=/opt/delmarva-ems-map
ENV_FILE=/etc/delmarva-ems.env
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
copy() { if [[ "$SRC" != "$APP" ]]; then mkdir -p "$APP/xpost"; cp "$SRC"/xpost/*.py "$APP/xpost/"; chown -R delmarva: "$APP/xpost"; fi; }
run() { set -a; . "$ENV_FILE"; set +a
        cd "$APP" && sudo -u delmarva --preserve-env=BUFFER_API_KEY,SHORTS_DIR HOME=/var/lib/delmarva venv/bin/python -m xpost "$@"; }
case "${1:-}" in
  practice|on)
    copy
    [[ "$1" == practice ]] && P=1 || P=0
    if [[ $P == 0 ]]; then run check || { echo "Not turned on."; exit 1; }; fi
    cat > /etc/systemd/system/delmarva-xpost.service <<UNIT
[Unit]
Description=Delmarva Incidents Now posts to X
After=network-online.target delmarva-ems.service
Wants=network-online.target

[Service]
User=delmarva
WorkingDirectory=$APP
EnvironmentFile=$ENV_FILE
Environment=HOME=/var/lib/delmarva XPOST_PRACTICE=$P PYTHONUNBUFFERED=1
ExecStart=$APP/venv/bin/python -m xpost
Restart=always
RestartSec=30
Nice=5
MemoryHigh=180M
MemoryMax=230M

[Install]
WantedBy=multi-user.target
UNIT
    systemctl daemon-reload; systemctl enable -q delmarva-xpost; systemctl restart delmarva-xpost
    sleep 4; journalctl -u delmarva-xpost -n 3 --no-pager -o cat ;;
  off)     systemctl disable --now delmarva-xpost; echo "Posting to X is off." ;;
  preview) copy; run preview ;;
  review|check) run "$1" ;;
  *)       sed -n '2,9p' "${BASH_SOURCE[0]}" ;;
esac
