"""List the route-number prefixes in web/roads-full.js (e.g. 'US', 'MD', 'DE', 'I') with counts."""
import collections, json, re, sys
from pathlib import Path
js = (Path(__file__).resolve().parent.parent / "web" / "roads-full.js").read_text()
roads = json.loads(js[js.index("=") + 1:].rstrip().rstrip(";"))
c = collections.Counter()
ex = {}
for k, ref, name, pts in roads:
    for r in (ref or "").split(";"):
        r = r.strip()
        if not r: continue
        m = re.match(r"([A-Za-z\- ]*?)\s*([0-9].*)$", r)
        p = (m.group(1) if m else r) or "(bare)"
        c[(p, k)] += 1; ex.setdefault(p, r)
for (p, k), n in sorted(c.items(), key=lambda x: -x[1])[:40]:
    print(f"{p!r:12} class {k}: {n}   e.g. {ex[p]}")
print("roads:", len(roads))
