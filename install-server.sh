#!/usr/bin/env bash
# Delmarva EMS Incident Map: one-command install for a cloud server
# Works on Google Cloud (free e2-micro), Oracle Cloud (free Ampere A1) or any Ubuntu 22.04/24.04 server.
#
# Run from inside the delmarva-ems-map folder:
#     sudo bash install-server.sh
#
# What it does:
#   - installs Python, ffmpeg and the bot (in /opt/delmarva-ems-map)
#   - runs the bot as a service that starts on boot and restarts if it crashes
#   - puts the map behind a username + password, with HTTPS (Caddy + Let's Encrypt)
#   - opens ports 80/443 in the server's own firewall
# Safe to run again: it keeps your settings and passwords unless you choose to change them.
set -euo pipefail

APP_DIR=/opt/delmarva-ems-map
ENV_FILE=/etc/delmarva-ems.env
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ $EUID -ne 0 ]]; then echo "Please run with sudo:  sudo bash install-server.sh"; exit 1; fi
if [[ ! -f "$SRC_DIR/run.py" ]]; then echo "Run this from inside the delmarva-ems-map folder."; exit 1; fi

# Small servers (Google Cloud's free e2-micro has 1 GB of memory) get a swap file so installs
# and the backup speech model don't run out of memory.
MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [[ $MEM_MB -lt 3000 && ! -f /swapfile ]]; then
  echo "Small server (${MEM_MB} MB memory): adding a 2 GB swap file…"
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
if [[ $MEM_MB -lt 3000 ]]; then LOCAL_MODEL=tiny.en; else LOCAL_MODEL=base.en; fi

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

# ---------------------------------------------------------------- packages
say "Installing system packages (Python, ffmpeg, firewall tools)…"
export DEBIAN_FRONTEND=noninteractive
# an earlier version added Caddy's own package source; if its signing key didn't import,
# every "apt-get update" fails, so remove it (Caddy now comes from Ubuntu itself)
rm -f /etc/apt/sources.list.d/caddy-stable.list
apt-get update -y
apt-get install -y python3 python3-venv python3-pip ffmpeg curl ca-certificates \
                   debian-keyring debian-archive-keyring apt-transport-https gnupg iptables-persistent \
                   libcairo2 fonts-dejavu-core
apt-get install -y fonts-inter 2>/dev/null || true      # the daily Short's font (DejaVu is the fallback)

# ---------------------------------------------------------------- app files
say "Copying the bot to $APP_DIR…"
id -u delmarva >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/delmarva --shell /usr/sbin/nologin delmarva
mkdir -p "$APP_DIR"
# keep an existing config.yaml (your edits) when updating
if [[ -f "$APP_DIR/config.yaml" ]]; then cp "$APP_DIR/config.yaml" /tmp/delmarva-config.keep; fi
if [[ "$SRC_DIR" != "$APP_DIR" ]]; then cp -R "$SRC_DIR"/. "$APP_DIR"/; fi
if [[ -f /tmp/delmarva-config.keep ]]; then mv /tmp/delmarva-config.keep "$APP_DIR/config.yaml"; fi
mkdir -p "$APP_DIR/tr_captures"
chown -R delmarva:delmarva "$APP_DIR"

say "Installing Python packages (this takes a few minutes the first time)…"
sudo -u delmarva python3 -m venv "$APP_DIR/venv"
sudo -u delmarva "$APP_DIR/venv/bin/pip" install --upgrade pip -q
sudo -u delmarva "$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

# ---------------------------------------------------------------- settings
ask_secret() { local p="$1" v; read -r -s -p "$p" v; echo >&2; printf '%s' "$v"; }

NEED_PASS=n
if [[ ! -f /etc/caddy/Caddyfile ]] || ! grep -Eq "basic_?auth" /etc/caddy/Caddyfile; then NEED_PASS=y; fi

if [[ -f "$ENV_FILE" ]]; then
  say "Keeping your existing settings in $ENV_FILE"
  read -r -p "Change the map username/password or API keys? [y/N] " redo
else
  redo=y
fi

# settings were saved but the password step never finished (e.g. an earlier install stopped):
# ask only for the password
if [[ "${redo,,}" != y* && $NEED_PASS == y ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  say "Map password for user '$MAP_USER' (the earlier install stopped before saving it)"
  while true; do
    MAP_PASS=$(ask_secret "Password (at least 10 characters): ")
    [[ ${#MAP_PASS} -ge 10 ]] && break
    echo "Too short, try again."
  done
  MAP_HASH_PENDING="$MAP_PASS"
fi

if [[ "${redo,,}" == y* ]]; then
  say "Map login (you'll type these when you open the map)"
  read -r -p "Username [ben]: " MAP_USER; MAP_USER=${MAP_USER:-ben}
  while true; do
    MAP_PASS=$(ask_secret "Password (at least 10 characters): ")
    [[ ${#MAP_PASS} -ge 10 ]] && break
    echo "Too short, try again."
  done
  say "Optional keys (press Enter to skip any of them)"
  GROQ_API_KEY=$(ask_secret "Groq API key (free speech-to-text + call reading; console.groq.com): ")
  ANTHROPIC_API_KEY=$(ask_secret "Anthropic API key (optional, best call reading): ")
  CARTO_API_KEY=$(ask_secret "CARTO basemap key (free street map; carto.com/basemaps/apikey): ")
  TOMTOM_API_KEY=$(ask_secret "TomTom API key (traffic on every road + street names): ")
  read -r -p "Your own domain for the map, e.g. map.example.com (Enter = free automatic address): " MAP_DOMAIN
  read -r -p "Audio source: demo / broadcastify / trunk_recorder [demo]: " SOURCE; SOURCE=${SOURCE:-demo}

  # Caddy stores only a bcrypt hash of the password; the plain password isn't saved anywhere.
  MAP_HASH_PENDING="$MAP_PASS"
  umask 077
  cat > "$ENV_FILE" <<EOF
# Delmarva EMS map settings (read by the delmarva-ems service). Edit, then: sudo systemctl restart delmarva-ems
SOURCE=$SOURCE
SERVER_HOST=127.0.0.1
SERVER_PORT=8080
WHISPER_MODEL=$LOCAL_MODEL
WHISPER_DEVICE=cpu
WHISPER_COMPUTE=int8
GROQ_API_KEY=$GROQ_API_KEY
ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY
CARTO_API_KEY=$CARTO_API_KEY
TOMTOM_API_KEY=$TOMTOM_API_KEY
MAP_USER=$MAP_USER
MAP_DOMAIN=$MAP_DOMAIN
EOF
  chmod 600 "$ENV_FILE"
fi
# shellcheck disable=SC1090
source "$ENV_FILE"
# token for the public view that the 24/7 YouTube stream shows (https://<map>/public/<token>/)
if [[ -z "${STREAM_TOKEN:-}" ]]; then
  STREAM_TOKEN=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)
  echo "STREAM_TOKEN=$STREAM_TOKEN" >> "$ENV_FILE"
fi
# key that scanner recorders use to push calls to this server
if [[ -z "${UPLOAD_KEY:-}" ]]; then
  UPLOAD_KEY=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)
  echo "UPLOAD_KEY=$UPLOAD_KEY" >> "$ENV_FILE"
fi

# ---------------------------------------------------------------- roads and towns (OpenStreetMap)
# every route, highway and town on the Delmarva peninsula; rebuilt when missing or a month old
if [[ ! -f "$APP_DIR/web/roads-full.js" ]] || [[ -n "$(find "$APP_DIR/web/roads-full.js" -mtime +30 2>/dev/null)" ]]; then
  say "Downloading Delmarva roads and towns from OpenStreetMap (a few minutes)…"
  python3 "$APP_DIR/tools/build_osm.py" || echo "  Road download failed; the map keeps its basic highways. Run again later."
  chown -R delmarva: "$APP_DIR/web" "$APP_DIR/scanmap" 2>/dev/null || true
fi

# ---------------------------------------------------------------- ZIP code centers (power outages)
if [[ ! -f "$APP_DIR/scanmap/zips.json" ]]; then
  say "Downloading Delmarva ZIP code centers (Census Bureau)…"
  python3 "$APP_DIR/tools/build_zips.py" || echo "  ZIP download failed; power outages won't show until it's run again."
  chown delmarva: "$APP_DIR/scanmap/zips.json" 2>/dev/null || true
fi

# ---------------------------------------------------------------- fire companies' run logs
# finds the fire companies on Delmarva that post a public "Live Run Log" (weekly; runs in the background
# and restarts the bot when it's done, so the install doesn't wait for it)
if ! pgrep -f find_runlogs.py >/dev/null && { [[ ! -f "$APP_DIR/scanmap/run_logs.json" ]] || [[ -n "$(find "$APP_DIR/scanmap/run_logs.json" -mtime +7 2>/dev/null)" ]] || \
     [[ "$APP_DIR/tools/find_runlogs.py" -nt "$APP_DIR/scanmap/run_logs.json" ]]; }; then
  say "Looking for fire companies' live run logs in the background (about 10 minutes)…"
  nohup bash -c "sudo -u delmarva '$APP_DIR/venv/bin/python' -u '$APP_DIR/tools/find_runlogs.py' > /var/log/delmarva-runlogs.log 2>&1 && systemctl restart delmarva-ems" >/dev/null 2>&1 &
fi

# ---------------------------------------------------------------- bot service
say "Setting up the bot service…"
cat > /etc/systemd/system/delmarva-ems.service <<EOF
[Unit]
Description=Delmarva EMS Incident Map
After=network-online.target
Wants=network-online.target

[Service]
User=delmarva
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/run.py
Restart=always
RestartSec=10
# if the bot ever grows too big, only the bot restarts (the server and map stay up); calls carry over
MemoryHigh=450M
MemoryMax=600M
MemorySwapMax=400M

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now delmarva-ems
systemctl restart delmarva-ems

# ---------------------------------------------------------------- daily forecast Short (5:45 a.m. Eastern)
say "Setting up the daily forecast Short…"
cat > /etc/systemd/system/delmarva-short.service <<EOF
[Unit]
Description=Daily Delmarva forecast Short
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=delmarva
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/tools/daily_short.py
Nice=19
IOSchedulingClass=idle
MemoryMax=450M
TimeoutStartSec=40min
EOF
cat > /etc/systemd/system/delmarva-short.timer <<EOF
[Unit]
Description=Make the daily Delmarva forecast Short every morning

[Timer]
OnCalendar=*-*-* 05:45:00 America/New_York
Persistent=true
RandomizedDelaySec=120

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now delmarva-short.timer

# ---------------------------------------------------------------- HTTPS + password (Caddy)
if ! command -v caddy >/dev/null; then
  say "Installing Caddy (HTTPS + password in front of the map)…"
  apt-get install -y caddy        # from Ubuntu's own package archive
fi

if [[ -z "${MAP_DOMAIN:-}" ]]; then
  # Google Cloud, then Oracle Cloud, then a public lookup
  PUBLIC_IP=$(curl -fsS -m 3 -H "Metadata-Flavor: Google" \
              http://169.254.169.254/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip 2>/dev/null || true)
  [[ -z "$PUBLIC_IP" ]] && PUBLIC_IP=$(curl -fsS -m 3 -H "Authorization: Bearer Oracle" http://169.254.169.254/opc/v2/vnics/ 2>/dev/null \
              | grep -o '"publicIp" *: *"[0-9.]*"' | grep -o '[0-9.]*' | head -1 || true)
  [[ -z "$PUBLIC_IP" ]] && PUBLIC_IP=$(curl -fsS https://api.ipify.org || true)
  if [[ -z "$PUBLIC_IP" ]]; then echo "Couldn't find this server's public IP. Re-run and enter a domain."; exit 1; fi
  SITE="${PUBLIC_IP//./-}.sslip.io"      # free hostname that points at this server's IP
else
  SITE="$MAP_DOMAIN"
fi

if [[ -n "${MAP_HASH_PENDING:-}" ]]; then
  MAP_HASH=$(caddy hash-password --plaintext "$MAP_HASH_PENDING")
  unset MAP_HASH_PENDING MAP_PASS
  cat > /etc/caddy/Caddyfile <<EOF
# Delmarva EMS map: HTTPS + login in front of the bot (which only listens on this server)
$SITE {
	@protected not path /api/call-upload /api/trunk-recorder-call-upload /openmhz/* /public/*
	basicauth @protected {
		$MAP_USER $MAP_HASH
	}
	reverse_proxy 127.0.0.1:8080
	encode gzip
}
EOF
else
  # keep the existing password hash, update the address if it changed
  sed -i "0,/^[^#[:space:]].* {\$/s//$SITE {/" /etc/caddy/Caddyfile
fi
# the stream's public view uses its own token instead of the map login
if grep -q "@protected not path" /etc/caddy/Caddyfile && ! grep -q "/public/\*" /etc/caddy/Caddyfile; then
  sed -i 's|^\([[:space:]]*@protected not path.*\)$|\1 /public/*|' /etc/caddy/Caddyfile
fi
# call uploads use their own key instead of the map login
if ! grep -q "@protected" /etc/caddy/Caddyfile; then
  sed -i 's|^\([[:space:]]*\)basic_\?auth {|\1@protected not path /api/call-upload /api/trunk-recorder-call-upload /openmhz/* /public/*\n\1basicauth @protected {|' /etc/caddy/Caddyfile
fi
systemctl enable caddy
systemctl restart caddy

# ---------------------------------------------------------------- firewall
say "Opening ports 80 and 443 in the server's firewall…"
for port in 80 443; do
  iptables -C INPUT -p tcp --dport $port -m state --state NEW -j ACCEPT 2>/dev/null \
    || iptables -I INPUT 1 -p tcp --dport $port -m state --state NEW -j ACCEPT
done
netfilter-persistent save >/dev/null

# ---------------------------------------------------------------- done
say "Done!"
cat <<EOF

  Your map:   https://$SITE
  Username:   $MAP_USER

  Scanner recorders can push calls here (speech-to-text runs on each one):
    Rdio Scanner format (SDRTrunk, Trunk Recorder plugin):  https://$SITE/api/call-upload
    OpenMHz format (Trunk Recorder "uploadServer"):         https://$SITE/openmhz
    Upload key:  sudo grep UPLOAD_KEY $ENV_FILE

  Public view for the 24/7 YouTube stream (no login, Google News items left out):
    https://$SITE/public/<token>/      token: sudo grep STREAM_TOKEN $ENV_FILE

  If the page doesn't load yet:
    - Make sure ports 80 and 443 are open in the cloud's firewall
      (Google Cloud: "Allow HTTP/HTTPS traffic" on the VM; Oracle: the Security List). The HTTPS certificate is issued the first time
      the page is reached, which can take a minute.

  Useful commands:
    sudo systemctl status delmarva-ems        # is the bot running?
    sudo journalctl -u delmarva-ems -f        # watch the bot's live log
    sudo nano $APP_DIR/config.yaml            # change settings
    sudo nano $ENV_FILE                       # change source / keys
    sudo systemctl restart delmarva-ems       # apply changes
    sudo bash install-server.sh               # update after copying a new version

EOF
