#!/usr/bin/env python3
"""One-off: what the public power-outage sources offer (fields, utilities). Prints a short summary."""
import json

import httpx

c = httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "DelmarvaEMSMap/1.0"})
MD = "https://geodata.md.gov/imap/rest/services/UtilityTelecom/MD_PowerOutages/MapServer"
for lid in (1, 2):
    try:
        meta = c.get(f"{MD}/{lid}", params={"f": "pjson"}).json()
        print(f"MD layer {lid} {meta.get('name')}: fields", [f["name"] for f in meta.get("fields") or []])
        q = c.get(f"{MD}/{lid}/query", params={"where": "1=1", "outFields": "*", "returnGeometry": "false",
                                               "resultRecordCount": 2, "f": "json"}).json()
        for ft in (q.get("features") or [])[:2]:
            print("   sample:", json.dumps(ft.get("attributes"))[:300])
    except Exception as e:
        print(f"MD layer {lid}: {e}")
try:
    st = c.get("https://odin.ornl.gov/odi/status")
    print("ODIN status", st.status_code, st.headers.get("content-type"))
    txt = st.text
    for word in ("Delmarva", "Delaware Electric", "Choptank", "A&N", "Eastern Shore", "Easton", "Dover", "Seaford"):
        i = txt.find(word)
        print(f"   {word}: {'yes ' + txt[max(0, i - 80):i + 120].replace(chr(10), ' ') if i >= 0 else 'no'}")
except Exception as e:
    print("ODIN status:", e)
try:
    docs = c.get("https://odin.ornl.gov/v3/api-docs")
    if docs.status_code != 200:
        docs = c.get("https://odin.ornl.gov/v2/api-docs")
    d = docs.json()
    print("ODIN api paths:", [p for p in d.get("paths", {})][:25])
except Exception as e:
    print("ODIN docs:", e)
