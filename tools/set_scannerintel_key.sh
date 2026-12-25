#!/usr/bin/env bash
# Lets the map use ScannerIntel's transcribed scanner calls. Run on the map server:
#   sudo bash tools/set_scannerintel_key.sh
# You paste the API key yourself (nothing shows while you type); it's kept only in /etc/delmarva-ems.env.
set -euo pipefail
ENV_FILE=/etc/delmarva-ems.env
[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo bash tools/set_scannerintel_key.sh"; exit 1; }
echo "Paste your ScannerIntel API key (starts with sis_), then press Enter:"
read -r -s KEY; echo
KEY=${KEY// /}
[[ $KEY == sis_* ]] || { echo "That doesn't look like a ScannerIntel key (sis_...). Nothing changed."; exit 1; }
code=$(curl -s -o /tmp/si_check.json -w '%{http_code}' -H "Authorization: Bearer $KEY" https://api.scannerintel.com/v1/org || true)
if [[ $code != 200 ]]; then echo "ScannerIntel didn't accept the key (HTTP $code). Nothing changed."; rm -f /tmp/si_check.json; exit 1; fi
rm -f /tmp/si_check.json
touch "$ENV_FILE"; chmod 600 "$ENV_FILE"
sed -i '/^SCANNERINTEL_API_KEY=/d' "$ENV_FILE"
printf 'SCANNERINTEL_API_KEY=%s\n' "$KEY" >> "$ENV_FILE"
unset KEY
systemctl restart delmarva-ems
sleep 20
echo "Saved. Feeds it found for Delmarva:"
journalctl -u delmarva-ems --since -1min | grep -o 'ScannerIntel: .*' | tail -2
