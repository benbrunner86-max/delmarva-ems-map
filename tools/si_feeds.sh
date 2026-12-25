#!/usr/bin/env bash
# Lists the scanner-call service's feeds for MD, DE and VA (name, state, county) using the saved key.
#   sudo bash tools/si_feeds.sh
set -euo pipefail
source /etc/delmarva-ems.env
for st in MD DE VA; do
  curl -s -H "Authorization: Bearer $SCANNERINTEL_API_KEY" "https://api.scannerintel.com/v1/feeds?state=$st&limit=500" |
    python3 -c 'import json,sys; d=json.load(sys.stdin); fs=d.get("feeds",d) if isinstance(d,dict) else d
print(sys.argv[1], len(fs), "feeds; keys:", sorted(fs[0].keys()) if fs else "-")
for f in fs[:400]: print("  ", f.get("id") or f.get("feed_id"), "|", f.get("name"), "|", f.get("state"), "|", f.get("county") or f.get("location") or "")' "$st"
done
