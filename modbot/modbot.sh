#!/usr/bin/env bash
# The live chat moderator bot. On the map server, from the delmarva-ems-map folder:
#   sudo bash modbot/modbot.sh practice   install/update; it only logs what it would post and delete
#   sudo bash modbot/modbot.sh on         install/update; it posts and deletes for real
#   sudo bash modbot/modbot.sh off        stop it
#   sudo bash modbot/modbot.sh review     the messages it deleted (or would have), and why
#   sudo bash modbot/modbot.sh test "some message"
#   sudo bash modbot/modbot.sh log        watch it work (Ctrl+C to leave)
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo"; exit 1; }
APP=/opt/delmarva-ems-map
ENV_FILE=/etc/delmarva-ems.env
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bot() { set -a; . "$ENV_FILE"; set +a
        cd "$APP" && sudo -u delmarva --preserve-env=GROQ_API_KEY,ANTHROPIC_API_KEY HOME=/var/lib/delmarva venv/bin/python -m modbot "$@"; }
case "${1:-}" in
  practice|on)
    [[ -x $APP/venv/bin/python ]] || { echo "Install the map first: sudo bash install-server.sh"; exit 1; }
    [[ -s /var/lib/delmarva/youtube_token.json ]] || { echo "Sign in to YouTube first: sudo bash tools/set_youtube.sh"; exit 1; }
    if [[ "$SRC" != "$APP" ]]; then
      mkdir -p "$APP/modbot"; cp -R "$SRC/modbot/." "$APP/modbot/"; chown -R delmarva: "$APP/modbot"
    fi
    [[ "$1" == practice ]] && P=1 || P=0
    cat > /etc/systemd/system/delmarva-modbot.service <<UNIT
[Unit]
Description=Delmarva Incidents Now live chat moderator
After=network-online.target
Wants=network-online.target

[Service]
User=delmarva
WorkingDirectory=$APP
EnvironmentFile=$ENV_FILE
Environment=HOME=/var/lib/delmarva MODBOT_PRACTICE=$P PYTHONUNBUFFERED=1
ExecStart=$APP/venv/bin/python -m modbot
Restart=always
RestartSec=30
Nice=5
MemoryMax=200M

[Install]
WantedBy=multi-user.target
UNIT
    systemctl daemon-reload; systemctl enable -q delmarva-modbot; systemctl restart delmarva-modbot
    sleep 5; journalctl -u delmarva-modbot -n 5 --no-pager -o cat ;;
  off)    systemctl disable --now delmarva-modbot; echo "Moderator bot is off." ;;
  review) bot review ;;
  test)   shift; bot test "$@" ;;
  log)    journalctl -u delmarva-modbot -f -o cat ;;
  *)      sed -n '2,8p' "${BASH_SOURCE[0]}" ;;
esac
