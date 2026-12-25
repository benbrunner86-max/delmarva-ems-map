#!/usr/bin/env bash
# Lets the server post the daily forecast Short to YouTube. Run on the map server:
#   gcloud compute ssh delmarva-ems --zone us-east1-b -- -t sudo bash delmarva-ems-map/tools/set_youtube.sh
# 1) You paste the OAuth client ID and secret (nothing shows while you type the secret);
#    they're kept only in /etc/delmarva-ems.env.
#    Or: sudo bash tools/set_youtube.sh --json /tmp/yt_client.json  (the "Download JSON" file)
# 2) You sign in to the channel's Google account on google.com/device with the code it shows.
set -euo pipefail
ENV_FILE=/etc/delmarva-ems.env
APP_DIR=/opt/delmarva-ems-map
[[ $EUID -eq 0 ]] || { echo "Run with sudo"; exit 1; }
if [[ "${1:-}" == "--json" && -f "${2:-}" ]]; then
  # the client file downloaded from Google Cloud ("Download JSON"); its secret is never printed
  read -r CID SEC < <(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); c=d.get("installed") or d.get("web") or d; print(c["client_id"], c["client_secret"])' "$2")
  [[ $CID == *.apps.googleusercontent.com && ${#SEC} -ge 20 ]] || { echo "That file doesn't hold an OAuth client. Nothing changed."; exit 1; }
  touch "$ENV_FILE"; chmod 600 "$ENV_FILE"
  sed -i '/^YT_CLIENT_ID=/d;/^YT_CLIENT_SECRET=/d' "$ENV_FILE"
  printf 'YT_CLIENT_ID=%s\nYT_CLIENT_SECRET=%s\n' "$CID" "$SEC" >> "$ENV_FILE"
  unset SEC; shred -u "$2" 2>/dev/null || rm -f "$2"
  echo "Client saved from the file (file deleted)."
elif ! grep -q '^YT_CLIENT_ID=' "$ENV_FILE" 2>/dev/null || [[ "${1:-}" == "--new-client" ]]; then
  echo "Paste the OAuth Client ID (ends in .apps.googleusercontent.com), then press Enter:"
  read -r CID; CID=${CID// /}
  [[ $CID == *.apps.googleusercontent.com ]] || { echo "That doesn't look like a client ID. Nothing changed."; exit 1; }
  echo "Paste the Client secret (nothing shows while you paste), then press Enter:"
  read -r -s SEC; echo; SEC=${SEC// /}
  [[ ${#SEC} -ge 20 ]] || { echo "That secret looks too short. Nothing changed."; exit 1; }
  touch "$ENV_FILE"; chmod 600 "$ENV_FILE"
  sed -i '/^YT_CLIENT_ID=/d;/^YT_CLIENT_SECRET=/d' "$ENV_FILE"
  printf 'YT_CLIENT_ID=%s\nYT_CLIENT_SECRET=%s\n' "$CID" "$SEC" >> "$ENV_FILE"
  unset SEC
fi
grep -q '^SHORT_PUBLISH_AT=' "$ENV_FILE" || echo 'SHORT_PUBLISH_AT=07:00' >> "$ENV_FILE"
set -a; . "$ENV_FILE"; set +a
sudo -u delmarva --preserve-env=YT_CLIENT_ID,YT_CLIENT_SECRET HOME=/var/lib/delmarva \
  "$APP_DIR/venv/bin/python" "$APP_DIR/tools/youtube_upload.py" auth
echo
echo "Done. Each morning's Short now uploads by itself, scheduled for ${SHORT_PUBLISH_AT} Eastern."
echo "To change the time:  sudo sed -i 's/^SHORT_PUBLISH_AT=.*/SHORT_PUBLISH_AT=08:30/' $ENV_FILE"
