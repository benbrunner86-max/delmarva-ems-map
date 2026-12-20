"""Receives radio calls pushed to this server by a scanner recorder.

Two upload formats are accepted, so the same calls that feed OpenMHz can also be sent here:

* Rdio Scanner format   POST /api/call-upload           (Trunk Recorder's rdioscanner_uploader
                                                         plugin, SDRTrunk "Rdio Scanner" streaming)
* OpenMHz format        POST /openmhz/<system>/upload   (Trunk Recorder's built-in uploader:
                                                         "uploadServer": "https://<map>/openmhz")

Both need the upload key (UPLOAD_KEY in /etc/delmarva-ems.env). Only Fire/EMS talkgroups in the
seven counties are kept; everything else is dropped without being stored or transcribed.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import tempfile
import time
import uuid
from pathlib import Path

from aiohttp import web

from scanmap.sources import OPENMHZ_DEFAULT, Transmission, _FIRE_TG, _NOT_FIRE

log = logging.getLogger(__name__)
COUNTIES = ("Talbot", "Queen Anne's", "Wicomico", "Somerset", "Kent", "Dorchester", "Caroline")
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".ogg", ".opus", ".flac"}
MAX_BYTES = 8 * 1024 * 1024


class CallUploads:
    def __init__(self, key: str, queue: asyncio.Queue, talkgroups: dict | None = None):
        self.key, self.queue = key, queue
        self.outdir = Path(tempfile.gettempdir()) / "delmarva-ems"
        self.outdir.mkdir(exist_ok=True)
        # talkgroup number -> county; config entries are added to the built-in Fire/EMS list
        self.tg: dict[int, str] = {}
        for sysd in OPENMHZ_DEFAULT:
            for n, county in (sysd.get("talkgroups") or {}).items():
                self.tg[int(n)] = county
        for n, county in (talkgroups or {}).items():
            self.tg[int(n)] = county
        self.received = self.kept = 0

    def routes(self, app: web.Application):
        app.router.add_post("/api/call-upload", self.rdio)
        app.router.add_post("/api/trunk-recorder-call-upload", self.rdio)
        app.router.add_post("/openmhz/{system}/upload", self.openmhz)

    # ------------------------------------------------------------------ helpers
    def _key_ok(self, given: str | None) -> bool:
        return bool(self.key) and bool(given) and hmac.compare_digest(str(given), self.key)

    def _county(self, tg: int | None, label: str = "", system: str = "") -> str | None:
        if tg is not None and tg in self.tg:
            return self.tg[tg]
        text = f" {label} {system} ".lower()
        if not any(w in text for w in _FIRE_TG) or any(w in text for w in _NOT_FIRE):
            return None
        for c in COUNTIES:
            short = c.lower().replace("'", "").split()[0]          # "queen", "talbot", ...
            if c.lower() in text or short in text.replace("'", ""):
                return c
        if "wic" in text or "salisbury" in text:
            return "Wicomico"
        return None

    async def _read(self, request) -> tuple[dict, bytes | None, str]:
        fields: dict = {}
        audio, name = None, ""
        reader = await request.multipart()
        async for part in reader:
            if part.filename:
                name = part.filename
                data = bytearray()
                while chunk := await part.read_chunk(65536):
                    data += chunk
                    if len(data) > MAX_BYTES:
                        raise web.HTTPRequestEntityTooLarge(max_size=MAX_BYTES, actual_size=len(data))
                audio = bytes(data)
            else:
                fields[part.name] = (await part.text())[:500]
        return fields, audio, name

    async def _accept(self, county: str | None, audio: bytes | None, name: str, start: float, tag: str):
        self.received += 1
        if not county:
            return web.Response(text="Call received\n")              # not Fire/EMS in our counties
        ext = Path(name).suffix.lower()
        if not audio or ext not in AUDIO_EXT:
            return web.Response(status=400, text="audio file missing\n")
        path = self.outdir / f"upload-{uuid.uuid4().hex}{ext}"
        path.write_bytes(audio)
        self.kept += 1
        log.info("Upload: %s call for %s (%d kept of %d received)", tag, county, self.kept, self.received)
        await self.queue.put(Transmission(county, received_at=start or time.time(), audio_path=str(path)))
        return web.Response(text="Call imported successfully.\n")

    # ------------------------------------------------------------------ formats
    async def rdio(self, request):
        fields, audio, name = await self._read(request)
        if not self._key_ok(fields.get("key")):
            return web.Response(status=401, text="Invalid API key\n")
        try:
            tg = int(fields.get("talkgroup") or "")
        except ValueError:
            tg = None
        label = " ".join(fields.get(k, "") for k in ("talkgroupLabel", "talkgroupName", "talkgroupGroup",
                                                     "talkgroupTag"))
        try:
            start = float(fields.get("dateTime") or 0)
            if start > 1e12:
                start /= 1000
        except ValueError:
            start = 0
        county = self._county(tg, label, fields.get("systemLabel", ""))
        return await self._accept(county, audio, name or fields.get("audioName", ""), start, f"tg {tg}")

    async def openmhz(self, request):
        fields, audio, name = await self._read(request)
        if not self._key_ok(fields.get("api_key")):
            return web.Response(status=401, text="Invalid API key\n")
        system = request.match_info["system"]
        try:
            tg = int(fields.get("talkgroup_num") or "")
        except ValueError:
            tg = None
        try:
            start = float(fields.get("start_time") or 0)
        except ValueError:
            start = 0
        county = self._county(tg, "", system)
        return await self._accept(county, audio, name, start, f"{system} tg {tg}")
