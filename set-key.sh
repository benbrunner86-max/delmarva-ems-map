#!/usr/bin/env bash
# Add or change one key on the server without re-running the whole installer.
#   sudo bash set-key.sh            (then pick which key)
set -euo pipefail
ENV_FILE=/etc/delmarva-ems.env
[[ $EUID -ne 0 ]] && { echo "Please run with sudo:  sudo bash set-key.sh"; exit 1; }
[[ -f $ENV_FILE ]] || { echo "Run install-server.sh first."; exit 1; }
echo "Which key?"
echo "  1) CARTO street map key      (carto.com/basemaps/apikey)"
echo "  2) Groq key                  (console.groq.com/keys)"
echo "  3) TomTom traffic key        (developer.tomtom.com)"
echo "  4) Anthropic key             (console.anthropic.com)"
echo "  5) Audio source              (demo / none / openmhz / broadcastify / trunk_recorder)"
echo "  6) X (Twitter) Bearer Token (console.x.com)"
echo "  7) HERE traffic key          (platform.here.com -> Access manager -> API key)"
echo "  8) Buffer key                (publish.buffer.com -> Settings -> API; posts to X)"
read -r -p "Number: " n
case "$n" in
  1) NAME=CARTO_API_KEY ;; 2) NAME=GROQ_API_KEY ;; 3) NAME=TOMTOM_API_KEY ;; 4) NAME=ANTHROPIC_API_KEY ;;
  5) NAME=SOURCE ;; 6) NAME=X_BEARER_TOKEN ;; 7) NAME=HERE_API_KEY ;; 8) NAME=BUFFER_API_KEY ;;
  *) echo "Pick 1-8."; exit 1 ;;
esac
if [[ $NAME == SOURCE ]]; then
  read -r -p "Source (demo / none / openmhz / broadcastify / trunk_recorder): " VAL
  case "$VAL" in demo|none|openmhz|broadcastify|trunk_recorder) ;; *) echo "Not a valid source."; exit 1 ;; esac
else
  read -r -s -p "Paste the key (it won't show), then press Enter: " VAL; echo
fi
VAL=$(printf '%s' "$VAL" | tr -d '[:space:]')
[[ -z "$VAL" ]] && { echo "No key entered; nothing changed."; exit 1; }
if [[ $NAME != SOURCE && ! "$VAL" =~ ^[A-Za-z0-9_.=/+%~:-]{16,}$ ]] || [[ $NAME == BUFFER_API_KEY && ! "$VAL" =~ ^[A-Za-z0-9_./=-]{16,}$ ]]; then
  echo "That doesn't look like a key (maybe something else was on the clipboard); nothing changed."; exit 1
fi
if grep -q "^$NAME=" "$ENV_FILE"; then
  sed -i "s|^$NAME=.*|$NAME=$VAL|" "$ENV_FILE"
else
  echo "$NAME=$VAL" >> "$ENV_FILE"
fi
systemctl restart delmarva-ems
echo "Saved $NAME and restarted the bot. Reload the map page to see the change."
