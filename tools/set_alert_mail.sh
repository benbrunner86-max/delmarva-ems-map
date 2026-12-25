#!/usr/bin/env bash
# Lets the map read county alert emails (Talbot County Citizen Alert / Everbridge, etc.) from a Gmail inbox.
# Run on the map server:  sudo bash tools/set_alert_mail.sh
# You type the Gmail app password yourself; it's stored only in /etc/delmarva-ems.env (readable by root).
# The map only reads messages from the alert senders, read-only: nothing is marked read, moved or deleted.
set -euo pipefail
ENV_FILE=/etc/delmarva-ems.env
[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo bash tools/set_alert_mail.sh"; exit 1; }

read -r -p "Gmail address that gets the alerts [gohavefunmedia@gmail.com]: " USER_ADDR
USER_ADDR=${USER_ADDR:-gohavefunmedia@gmail.com}
echo "Paste the 16-letter Gmail app password (nothing shows while you type), then press Enter:"
read -r -s PASS; echo
PASS=${PASS// /}
[[ ${#PASS} -ge 16 ]] || { echo "That doesn't look like an app password (16 letters). Nothing changed."; exit 1; }

# check it works before saving
if ! U="$USER_ADDR" P="$PASS" python3 - <<'PY'
import imaplib, os, sys
try:
    m = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30); m.login(os.environ["U"], os.environ["P"]); m.logout()
except Exception as e:
    print("Gmail didn't accept it:", e); sys.exit(1)
PY
then
  echo "Nothing changed."; exit 1
fi

touch "$ENV_FILE"; chmod 600 "$ENV_FILE"
sed -i '/^ALERT_MAIL_USER=/d;/^ALERT_MAIL_PASSWORD=/d' "$ENV_FILE"
printf 'ALERT_MAIL_USER=%s\nALERT_MAIL_PASSWORD=%s\n' "$USER_ADDR" "$PASS" >> "$ENV_FILE"
unset PASS
systemctl restart delmarva-ems
echo "Saved. The map now checks $USER_ADDR for county alert emails every 2 minutes."
