import asyncio, types
from aiohttp.test_utils import TestClient, TestServer
import scanmap.server as S
from aiohttp import web

def test_stream_only(tmp_path, monkeypatch):
    (tmp_path / "Secret Song.mp3").write_bytes(b"abc"); (tmp_path.parent / "x.mp3").write_bytes(b"no")
    monkeypatch.setattr(S, "STREAM_MUSIC", tmp_path)
    cls = next(c for c in vars(S).values() if isinstance(c, type) and hasattr(c, "music_list"))
    s = cls.__new__(cls); s.stream_token = "tok"
    async def go():
        app = web.Application(middlewares=[s.public_gate])
        app.router.add_get("/music/list.json", s.music_list); app.router.add_static("/music/", S.WEB_DIR / "music")
        app.router.add_get("/public/{token}/music/list.json", s.music_list); app.router.add_get("/public/{token}/music/{name}", s.public_music)
        async with TestClient(TestServer(app)) as c:
            names = lambda d: [x["file"] for x in d]
            assert "Secret Song.mp3" not in names(await (await c.get("/music/list.json")).json())
            pub = names(await (await c.get("/public/tok/music/list.json")).json())
            assert "Secret Song.mp3" in pub and len(pub) == len(set(pub))
            assert (await c.get("/music/Secret%20Song.mp3")).status == 404
            assert await (await c.get("/public/tok/music/Secret%20Song.mp3")).read() == b"abc"
            assert (await c.get("/public/tok/music/..%2Fx.mp3")).status == 404
            assert (await c.get("/public/bad/music/Secret%20Song.mp3")).status == 404
    asyncio.run(go())
