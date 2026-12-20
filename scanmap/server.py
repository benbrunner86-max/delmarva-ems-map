"""Small web server: serves the map page and pushes live updates to it."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from aiohttp import web

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class LiveServer:
    def __init__(self, map_cfg: dict):
        self.map_cfg = map_cfg
        self.clients: set[asyncio.Queue] = set()
        self.state: list[dict] = []
        self.conditions: dict = {}

    async def publish(self, snapshot: list[dict], focus: str | None = None):
        self.state = snapshot
        msg = json.dumps({"incidents": snapshot, "focus": focus})
        for q in list(self.clients):
            q.put_nowait(msg)

    async def publish_conditions(self, cond: dict):
        self.conditions = cond
        msg = json.dumps({"conditions": cond})
        for q in list(self.clients):
            q.put_nowait(msg)

    async def history(self, request):
        rows = self.board.last_24h() if getattr(self, "board", None) else []
        return web.json_response(rows)

    async def events(self, request):
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream",
                                           "Cache-Control": "no-cache", "Connection": "keep-alive"})
        await resp.prepare(request)
        q: asyncio.Queue = asyncio.Queue()
        self.clients.add(q)
        try:
            await resp.write(f"data: {json.dumps({'incidents': self.state, 'focus': None})}\n\n".encode())
            if self.conditions:
                await resp.write(f"data: {json.dumps({'conditions': self.conditions})}\n\n".encode())
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20)
                    await resp.write(f"data: {msg}\n\n".encode())
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self.clients.discard(q)
        return resp

    async def music_list(self, request):
        """Background music: audio files in web/music with their credits (credits.json)."""
        folder = WEB_DIR / "music"
        try:
            credits = json.loads((folder / "credits.json").read_text())
        except Exception:
            credits = {}
        files = sorted(f.name for f in folder.glob("*") if f.suffix.lower() in (".mp3", ".m4a", ".ogg", ".wav"))
        return web.json_response([{"file": f, **(credits.get(f) or {})} for f in files])

    async def settings(self, request):
        return web.json_response(self.map_cfg)

    async def index(self, request):
        return web.FileResponse(WEB_DIR / "index.html")

    async def start(self, host: str, port: int, uploads=None):
        app = web.Application(client_max_size=10 * 1024 * 1024)
        if uploads is not None:
            uploads.routes(app)
        app.router.add_get("/", self.index)
        app.router.add_get("/events", self.events)
        app.router.add_get("/settings", self.settings)
        app.router.add_get("/history", self.history)
        app.router.add_get("/music/list.json", self.music_list)
        app.router.add_static("/music/", WEB_DIR / "music", show_index=False)
        app.router.add_get("/counties.js", lambda r: web.FileResponse(WEB_DIR / "counties.js"))
        app.router.add_get("/roads.js", lambda r: web.FileResponse(WEB_DIR / "roads.js"))
        app.router.add_get("/labels.js", lambda r: web.FileResponse(WEB_DIR / "labels.js"))
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, host, port).start()
        log.info("Map running at http://localhost:%s", port)
