#!/usr/bin/env bash
# Creates the free Google Cloud server for the Delmarva EMS map and starts the installer.
# Run in Google Cloud Shell:  bash delmarva-ems-map/gcloud-setup.sh
#
# Free tier: one e2-micro in us-east1, with a 30 GB *standard* disk.
set -euo pipefail
NAME=delmarva-ems
REPO=https://github.com/benbrunner86-max/delmarva-ems-map.git

echo "==> Turning on Compute Engine (first time takes a minute)…"
gcloud services enable compute.googleapis.com

ZONE=""
if gcloud compute instances describe "$NAME" --zone us-east1-b >/dev/null 2>&1; then ZONE=us-east1-b; fi
for z in us-east1-b us-east1-c us-east1-d; do
  [[ -n "$ZONE" ]] && break
  echo "==> Creating the free e2-micro server in $z…"
  if gcloud compute instances create "$NAME" --zone="$z" --machine-type=e2-micro \
       --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
       --boot-disk-size=30GB --boot-disk-type=pd-standard \
       --tags=http-server,https-server; then
    ZONE=$z
  else
    echo "    (not available in $z, trying the next zone)"
  fi
done
[[ -z "$ZONE" ]] && { echo "No e2-micro capacity in us-east1 right now. Try again in a while."; exit 1; }

echo "==> Opening web ports 80 and 443…"
gcloud compute firewall-rules describe delmarva-allow-web >/dev/null 2>&1 || \
  gcloud compute firewall-rules create delmarva-allow-web --allow=tcp:80,tcp:443 \
    --target-tags=http-server,https-server --quiet

echo "==> Waiting for the server to boot…"
for _ in $(seq 1 30); do
  gcloud compute ssh "$NAME" --zone "$ZONE" --quiet --command "true" >/dev/null 2>&1 && break
  sleep 10
done

echo "==> Connecting and starting the installer. Answer its questions below."
gcloud compute ssh "$NAME" --zone "$ZONE" --quiet -- -t \
  "if [ -d delmarva-ems-map ]; then git -C delmarva-ems-map pull -q; else git clone -q $REPO; fi && cd delmarva-ems-map && sudo bash install-server.sh"
