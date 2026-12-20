#!/usr/bin/env bash
# Run in Oracle Cloud Shell:  bash delmarva-ems-map/stream/oracle-setup.sh
# Creates (or reuses) an Always Free Ampere server "delmarva-stream" (4 cores, 24 GB, Ubuntu 24.04),
# its network, and then installs the 24/7 YouTube streamer on it.
set -euo pipefail
say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
C="${OCI_TENANCY:?Run this in Oracle Cloud Shell}"     # the root compartment
NAME=delmarva-stream
REPO=https://github.com/benbrunner86-max/delmarva-ems-map

q() { oci "$@" 2>/dev/null; }

say "Checking for an existing server…"
ID=$(q compute instance list -c "$C" --display-name "$NAME" --lifecycle-state RUNNING --query 'data[0].id' --raw-output || true)

if [[ -z "$ID" || "$ID" == "null" ]]; then
  say "Setting up the network…"
  VCN=$(q network vcn list -c "$C" --display-name "$NAME-net" --query 'data[0].id' --raw-output || true)
  if [[ -z "$VCN" || "$VCN" == "null" ]]; then
    VCN=$(oci network vcn create -c "$C" --display-name "$NAME-net" --cidr-blocks '["10.0.0.0/16"]' \
          --wait-for-state AVAILABLE --query 'data.id' --raw-output)
  fi
  IGW=$(q network internet-gateway list -c "$C" --vcn-id "$VCN" --query 'data[0].id' --raw-output || true)
  if [[ -z "$IGW" || "$IGW" == "null" ]]; then
    IGW=$(oci network internet-gateway create -c "$C" --vcn-id "$VCN" --is-enabled true --display-name "$NAME-igw" \
          --wait-for-state AVAILABLE --query 'data.id' --raw-output)
  fi
  RT=$(oci network vcn get --vcn-id "$VCN" --query 'data."default-route-table-id"' --raw-output)
  oci network route-table update --rt-id "$RT" --force \
    --route-rules "[{\"destination\":\"0.0.0.0/0\",\"destinationType\":\"CIDR_BLOCK\",\"networkEntityId\":\"$IGW\"}]" >/dev/null
  SUB=$(q network subnet list -c "$C" --vcn-id "$VCN" --query 'data[0].id' --raw-output || true)
  if [[ -z "$SUB" || "$SUB" == "null" ]]; then
    SUB=$(oci network subnet create -c "$C" --vcn-id "$VCN" --cidr-block 10.0.0.0/24 --display-name "$NAME-subnet" \
          --wait-for-state AVAILABLE --query 'data.id' --raw-output)
  fi

  say "Finding the Ubuntu 24.04 image for Ampere…"
  IMG=$(oci compute image list -c "$C" --operating-system "Canonical Ubuntu" --operating-system-version "24.04" \
        --shape VM.Standard.A1.Flex --sort-by TIMECREATED --sort-order DESC --query 'data[0].id' --raw-output)

  [[ -f ~/.ssh/id_rsa.pub ]] || ssh-keygen -t rsa -b 4096 -N "" -f ~/.ssh/id_rsa -q

  ADS=$(oci iam availability-domain list -c "$C" --query 'data[].name' --raw-output | tr -d '[]",')
  TRIES="${TRIES:-30}"                       # rounds; one round every ~3 minutes
  for round in $(seq 1 "$TRIES"); do
    say "Creating the server, round $round of $TRIES (4 cores/24 GB, or 2 cores/12 GB)…"
    for SIZE in '{"ocpus":4,"memoryInGBs":24}' '{"ocpus":2,"memoryInGBs":12}'; do
      for AD in $ADS; do
        if ID=$(oci compute instance launch -c "$C" --availability-domain "$AD" --display-name "$NAME" \
                  --shape VM.Standard.A1.Flex --shape-config "$SIZE" \
                  --image-id "$IMG" --subnet-id "$SUB" --assign-public-ip true \
                  --boot-volume-size-in-gbs 50 --ssh-authorized-keys-file ~/.ssh/id_rsa.pub \
                  --wait-for-state RUNNING --query 'data.id' --raw-output 2>/tmp/launch.err); then
          echo "  created in $AD with $SIZE"
          break 3
        fi
        ID=""
        echo "  $AD $SIZE: $(grep -o '"message": "[^"]*"' /tmp/launch.err | head -1 | cut -d'"' -f4)"
      done
    done
    [[ "$round" -lt "$TRIES" ]] && sleep 150
  done
  if [[ -z "$ID" ]]; then
    echo
    echo "Oracle still has no free Ampere capacity. Run this script again later; it picks up where it left off."
    exit 1
  fi
fi

IP=$(oci compute instance list-vnics --instance-id "$ID" --query 'data[0]."public-ip"' --raw-output)
say "Server is running at $IP. Waiting for it to accept connections…"
for _ in $(seq 1 40); do
  ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=5 "ubuntu@$IP" true 2>/dev/null && break
  sleep 6
done

say "Installing the streamer on the server (answer its two questions)…"
ssh -t -o StrictHostKeyChecking=accept-new "ubuntu@$IP" \
  "sudo apt-get update -q && sudo apt-get install -y -q git >/dev/null &&
   (cd delmarva-ems-map 2>/dev/null && git pull -q || git clone -q $REPO) &&
   sudo bash delmarva-ems-map/stream/install-stream.sh"
say "All set. Server: ubuntu@$IP  (connect again from Oracle Cloud Shell with: ssh ubuntu@$IP)"
