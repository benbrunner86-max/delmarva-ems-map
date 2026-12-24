"""List calls still marked Active in the saved history, with why (source, last heard, updates)."""
import json, os, time
from pathlib import Path
h = json.loads((Path(os.environ.get("HISTORY_FILE") or "/var/lib/delmarva/history.json")).read_text())
now = time.time()
for r in sorted(h.values(), key=lambda r: r.get("first_called", 0)):
    if r.get("cleared_at"):
        continue
    print(f'{time.strftime("%H:%M", time.localtime(r.get("first_called", 0)))} {r.get("nature","")[:22]:<22} '
          f'src={r.get("source")!s:<10} heard={int((now - (r.get("last_heard") or 0)) / 60)}m ago '
          f'reports={len(r.get("reports") or [])} key={str(r.get("chart_key"))[:40]}')
