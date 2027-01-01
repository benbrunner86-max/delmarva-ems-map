"""Small web server: serves the map page and pushes live updates to it."""
from __future__ import annotations

QUEUE_MAX = 20        # updates waiting for one viewer before it is dropped
WRITE_TIMEOUT = 30    # seconds a viewer may take to accept one update

import os
import asyncio
import json
import re
import logging
from pathlib import Path

from aiohttp import web

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


# songs only the YouTube stream may play (YouTube Audio Library's standard license): kept on the server,
# never in the public code, never on the regular map page
STREAM_MUSIC = Path(os.environ.get("STREAM_MUSIC_DIR") or "/var/lib/delmarva/stream-music")
PRIVATE_AUTHORS = {"Google News"}       # feeds licensed for personal use only: never on the public stream


def public_incidents(rows: list[dict]) -> list[dict]:
    """The calls the public stream may show: no call that came only from a personal-use feed,
    and no updates quoted from one."""
    out = []
    for r in rows:
        reps = r.get("reports") or []
        if r.get("source") == "News" and (not reps or all(x.get("author") in PRIVATE_AUTHORS for x in reps)):
            continue
        r = dict(r, reports=[x for x in reps if x.get("author") not in PRIVATE_AUTHORS])
        out.append(r)
    return out


def public_conditions(cond: dict) -> dict:
    return dict(cond, public_alerts=[a for a in cond.get("public_alerts") or [] if not a.get("private")])


CHECK = {"Cache-Control": "no-cache"}                 # ask whether it changed; the file itself is only sent if it did
KEEP = {"Cache-Control": "public, max-age=2592000"}     # songs: a browser downloads each one once and keeps it


class LiveServer:
    def __init__(self, map_cfg: dict):
        import os
        self.map_cfg = map_cfg
        self.stream_token = os.environ.get("STREAM_TOKEN", "")
        self.clients: dict[asyncio.Queue, bool] = {}          # queue -> public view?
        self.state: list[dict] = []
        self.conditions: dict = {}
        self._sent_rows: dict = {}           # public view? -> what its pages already have
        self._sent_cond: dict = {}

    # Every open page gets the whole board once, when it connects. After that only what changed is sent:
    # the weather outlines alone can be megabytes, and data leaving the server is the one thing that costs money.
    async def publish(self, snapshot: list[dict], focus: str | None = None):
        self.state = snapshot
        for public in (False, True):
            rows = public_incidents(snapshot) if public else snapshot
            old, new = self._sent_rows.get(public) or {}, {r["id"]: json.dumps(r) for r in rows}
            self._sent_rows[public] = new
            foc = focus if not public or focus in new else None
            changed = [v for k, v in new.items() if old.get(k) != v]
            same = list(old) == list(new)
            if not changed and same and not foc:
                continue
            msg = '{"rows": [%s], "order": %s, "focus": %s}' % (", ".join(changed), "null" if same else json.dumps(list(new)),
                                                               json.dumps(foc))
            self._send(public, msg)

    def _send(self, public: bool, msg: str):
        for q, p in list(self.clients.items()):
            if p == public:
                self._offer(q, msg)

    def _offer(self, q: asyncio.Queue, msg: str):
        """Queue an update for one viewer. A viewer that has stopped reading (asleep, hung, half-closed
        connection) is dropped once its queue is full; its browser reconnects and gets the whole board again."""
        if q.full():
            self.clients.pop(q, None)
            return
        q.put_nowait(msg)

    async def publish_conditions(self, cond: dict):
        # a show asked for by hand (sudo touch ~delmarva/preview_wind): every open map runs it once, next
        from pathlib import Path
        try:
            at = (Path.home() / "preview_wind").stat().st_mtime
            cond = dict(cond, preview={"kind": "wind", "at": at})
        except OSError:
            pass
        self.conditions = cond
        for public in (False, True):
            view = public_conditions(cond) if public else cond
            old, new = self._sent_cond.get(public) or {}, {k: json.dumps(v) for k, v in view.items()}
            self._sent_cond[public] = new
            diff = [f"{json.dumps(k)}: {v}" for k, v in new.items() if old.get(k) != v and k != "updated"]
            diff += [f"{json.dumps(k)}: null" for k in old if k not in new]
            if diff:
                self._send(public, '{"changed": {%s}}' % ", ".join(diff))

    def _own_page(self, request):
        """Changes are taken from the password-protected map only, never the public view or another site."""
        if request.get("public") or request.path.startswith("/public/"):
            raise web.HTTPForbidden()
        origin = request.headers.get("Origin")
        if origin and origin.split("://", 1)[-1] != request.host:      # only from the map's own page
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()

    async def edit(self, request):
        """POST /api/edit {"id": ..., "nature": ..., "details": ..., "traffic_note": ...}"""
        self._own_page(request)
        data = await request.json()
        words = {k: v for k, v in data.items() if k in ("nature", "details", "traffic_note")}
        ok = await self.board.edit(str(data.get("id", "")), **words) if getattr(self, "board", None) else False
        return web.json_response({"changed": bool(ok)})

    async def remove(self, request):
        """POST /api/remove {"id": ...}"""
        self._own_page(request)
        data = await request.json()
        ok = await self.board.remove(str(data.get("id", ""))) if getattr(self, "board", None) else False
        return web.json_response({"removed": bool(ok)})

    async def history(self, request):
        rows = self.board.last_24h() if getattr(self, "board", None) else []
        return web.json_response(public_incidents(rows) if request.get("public") else rows)

    # ---- the public view used by the 24/7 stream: /public/<token>/ (no login; token required) ----
    @web.middleware
    async def public_gate(self, request, handler):
        if request.path.startswith("/public/"):
            parts = request.path.split("/")
            import hmac
            if len(parts) < 3 or not self.stream_token or not hmac.compare_digest(parts[2], self.stream_token):
                raise web.HTTPNotFound()
            request["public"] = True
        return await handler(request)

    async def public_music(self, request):
        name = request.match_info["name"]
        for folder in (STREAM_MUSIC, WEB_DIR / "music"):
            f = (folder / name).resolve()
            if f.parent == folder.resolve() and f.is_file():
                return web.FileResponse(f, headers=KEEP)
        raise web.HTTPNotFound()

    async def own_music(self, request):
        f = (WEB_DIR / "music" / request.match_info["name"]).resolve()
        if f.parent == (WEB_DIR / "music").resolve() and f.is_file():
            return web.FileResponse(f, headers=KEEP)
        raise web.HTTPNotFound()

    async def events(self, request):
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream",
                                           "Cache-Control": "no-cache", "Connection": "keep-alive"})
        await resp.prepare(request)
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_MAX)
        public = bool(request.get("public"))
        self.clients[q] = public
        try:
            rows = public_incidents(self.state) if public else self.state
            await resp.write(f"data: {json.dumps({'incidents': rows, 'focus': None})}\n\n".encode())
            if self.conditions:
                cond = public_conditions(self.conditions) if public else self.conditions
                await resp.write(f"data: {json.dumps({'conditions': cond})}\n\n".encode())
            while q in self.clients:                      # dropped by _offer when it fell too far behind
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20)
                    data = f"data: {msg}\n\n".encode()
                except asyncio.TimeoutError:
                    data = b": keepalive\n\n"
                await asyncio.wait_for(resp.write(data), timeout=WRITE_TIMEOUT)   # a stalled viewer is let go
        except (ConnectionResetError, asyncio.CancelledError, asyncio.TimeoutError, RuntimeError):
            pass
        finally:
            self.clients.pop(q, None)
        return resp

    # ---- daily forecast Shorts (behind the map login): watch, download, copy the title and description ----
    @staticmethod
    def _shorts_dir():
        import os
        return Path(os.environ.get("SHORTS_DIR") or Path.home() / "shorts")

    async def shorts_page(self, request):
        import html
        if request.get("public"):
            raise web.HTTPForbidden()
        d = self._shorts_dir()
        items = sorted(d.glob("20*.mp4"), reverse=True)[:14] if d.exists() else []
        cards = []
        for i, f in enumerate(items):
            txt = f.with_suffix(".txt")
            body = txt.read_text() if txt.exists() else ""
            title, _, desc = body.partition("\n\n")
            cards.append(f"""<section><h2>{html.escape(f.stem)}{' (today)' if i == 0 else ''}</h2>
<video src="{f.name}" controls playsinline preload="{'metadata' if i == 0 else 'none'}"></video>
<p><a class="b" href="{f.name}" download>Download video</a>{(' &nbsp; <a class="b" style="background:#2a7d4f" href="' + html.escape(f.with_suffix('.posted').read_text().split()[0]) + '">On YouTube</a><br><small>' + html.escape(' '.join(f.with_suffix('.posted').read_text().split()[1:])) + '</small>') if f.with_suffix('.posted').exists() else ''}</p>
<label>Title <button onclick="cp(this)">Copy</button></label><textarea rows="2" readonly>{html.escape(title.strip())}</textarea>
<label>Description <button onclick="cp(this)">Copy</button></label><textarea rows="8" readonly>{html.escape(desc.strip())}</textarea>
</section>""")
        page = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Daily forecast Shorts</title><style>
body{{font-family:system-ui,sans-serif;background:#0b1726;color:#e8f1fa;margin:0;padding:16px;max-width:560px;margin:auto}}
h1{{font-size:22px}} h2{{font-size:18px;color:#4fb3e8}} section{{background:#132438;border-radius:14px;padding:14px;margin:14px 0}}
video{{width:100%;max-height:70vh;border-radius:10px;background:#000}} textarea{{width:100%;box-sizing:border-box;background:#0b1726;color:#e8f1fa;border:1px solid #2a4560;border-radius:8px;padding:8px;font:14px system-ui}}
label{{display:flex;justify-content:space-between;align-items:center;margin-top:10px;font-weight:600}}
button,.b{{background:#ff5c3a;color:#fff;border:0;border-radius:8px;padding:8px 14px;font-weight:700;text-decoration:none;display:inline-block}}
p.n{{color:#9db3c8;font-size:14px}}</style></head><body>
<h1>Daily forecast Shorts</h1>
<p class="n">A new one is made every morning around 5:45. Download it, then post it in the YouTube app as a Short and paste the title and description. You can add a song from YouTube's library in the app.</p>
{''.join(cards) or '<p>No Shorts yet: the first one is made tomorrow morning.</p>'}
<script>function cp(b){{const t=b.parentNode.nextElementSibling;t.select();navigator.clipboard.writeText(t.value);b.textContent='Copied';setTimeout(()=>b.textContent='Copy',1500)}}</script>
</body></html>"""
        return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-store"})

    async def shorts_file(self, request):
        if request.get("public"):
            raise web.HTTPForbidden()
        name = request.match_info["name"]
        if not re.fullmatch(r"20\d\d-\d\d-\d\d\.mp4", name):
            raise web.HTTPNotFound()
        f = self._shorts_dir() / name
        if not f.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(f, headers={"Content-Disposition": f'inline; filename="delmarva-forecast-{name}"'})

    async def music_list(self, request):
        """Background music: audio files in web/music with their credits (credits.json)."""
        folder = WEB_DIR / "music"
        try:
            credits = json.loads((folder / "credits.json").read_text())
        except Exception:
            credits = {}
        folders = [folder, STREAM_MUSIC] if request.get("public") else [folder]      # stream-only songs: stream view only
        files = sorted({f.name for d in folders if d.is_dir() for f in d.glob("*")
                        if f.suffix.lower() in (".mp3", ".m4a", ".ogg", ".wav")})
        return web.json_response([{"file": f, **(credits.get(f) or {})} for f in files])

    async def settings(self, request):
        return web.json_response(self.map_cfg)

    async def flow(self, request):
        from .conditions import FLOW
        return web.json_response(FLOW, headers={"Cache-Control": "no-cache"})

    async def index(self, request):
        # always check for a newer page: browsers were reusing an old copy
        return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @staticmethod
    async def _optional_js(name: str):
        f = WEB_DIR / name
        if f.exists():
            return web.FileResponse(f, headers={"Cache-Control": "max-age=3600"})
        return web.Response(text="// not built yet: run tools/build_osm.py\n", content_type="application/javascript")

    async def start(self, host: str, port: int, uploads=None):
        app = web.Application(client_max_size=10 * 1024 * 1024, middlewares=[self.public_gate])
        if uploads is not None:
            uploads.routes(app)
        app.router.add_get("/", self.index)
        app.router.add_get("/events", self.events)
        app.router.add_get("/settings", self.settings)
        app.router.add_get("/flow.json", self.flow)
        app.router.add_get("/history", self.history)
        app.router.add_get("/shorts", lambda r: web.HTTPFound("/shorts/"))
        app.router.add_get("/shorts/", self.shorts_page)
        app.router.add_get("/shorts/{name}", self.shorts_file)
        app.router.add_post("/api/remove", self.remove)
        app.router.add_post("/api/edit", self.edit)
        app.router.add_get("/music/list.json", self.music_list)
        app.router.add_get("/music/{name}", self.own_music)
        app.router.add_get("/counties.js", lambda r: web.FileResponse(WEB_DIR / "counties.js", headers=CHECK))
        app.router.add_get("/roads.js", lambda r: web.FileResponse(WEB_DIR / "roads.js", headers=CHECK))
        app.router.add_get("/labels.js", lambda r: web.FileResponse(WEB_DIR / "labels.js", headers=CHECK))
        for js in ("roads-full.js", "places-full.js"):      # built on the server by tools/build_osm.py
            app.router.add_get(f"/{js}", lambda r, js=js: self._optional_js(js))
        pre = "/public/{token}"
        app.router.add_get(pre, lambda r: web.HTTPFound(r.path + "/"))
        app.router.add_get(pre + "/", self.index)
        app.router.add_get(pre + "/events", self.events)
        app.router.add_get(pre + "/settings", self.settings)
        app.router.add_get(pre + "/flow.json", self.flow)
        app.router.add_get(pre + "/history", self.history)
        app.router.add_get(pre + "/music/list.json", self.music_list)
        app.router.add_get(pre + "/music/{name}", self.public_music)
        for js in ("counties.js", "roads.js", "labels.js"):
            app.router.add_get(f"{pre}/{js}", lambda r, js=js: web.FileResponse(WEB_DIR / js, headers=CHECK))
        for js in ("roads-full.js", "places-full.js"):
            app.router.add_get(f"{pre}/{js}", lambda r, js=js: self._optional_js(js))
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, host, port).start()
        log.info("Map running at http://localhost:%s", port)
