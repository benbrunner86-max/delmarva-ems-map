"""Audio sources. Each one yields Transmission objects onto an asyncio queue.

- BroadcastifySource: pulls a licensed live stream with ffmpeg and cuts it into
  individual transmissions wherever the audio goes quiet.
- TrunkRecorderSource: watches Trunk Recorder's output folder (your own SDR).
  Trunk Recorder already saves one file per transmission with its talkgroup.
- DemoSource: plays a scripted evening of calls (text only, no audio needed).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import tempfile
import time
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000


@dataclass
class Transmission:
    county: str
    received_at: float = field(default_factory=time.time)
    audio_path: str | None = None   # wav file to transcribe
    text: str | None = None         # already-known text (demo mode)


# ---------------------------------------------------------------- Broadcastify
class BroadcastifySource:
    """Reads one live stream continuously and splits it into transmissions."""

    SILENCE_RMS = 350          # below this = quiet (16-bit PCM)
    SILENCE_GAP = 1.2          # seconds of quiet that ends a transmission
    MIN_LEN = 1.0              # ignore blips shorter than this
    MAX_LEN = 60.0             # force a cut on very long transmissions
    SKIP_START = 35.0          # skip the pre-roll ad at the start of a stream

    def __init__(self, county: str, url: str):
        self.county, self.url = county, url
        self.outdir = Path(tempfile.gettempdir()) / "delmarva-ems"
        self.outdir.mkdir(exist_ok=True)

    async def run(self, queue: asyncio.Queue):
        while True:
            try:
                await self._stream_once(queue)
            except Exception as e:  # network drops are normal; reconnect
                log.warning("%s stream error: %s", self.county, e)
            log.info("%s: reconnecting in 10s", self.county)
            await asyncio.sleep(10)

    async def _stream_once(self, queue):
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-loglevel", "error", "-reconnect", "1", "-reconnect_streamed", "1",
            "-i", self.url, "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-",
            stdout=asyncio.subprocess.PIPE)
        chunk_s = 0.1
        chunk_bytes = int(SAMPLE_RATE * chunk_s) * 2
        buf, quiet, elapsed = bytearray(), 0.0, 0.0
        log.info("%s: connected", self.county)
        try:
            while True:
                data = await proc.stdout.readexactly(chunk_bytes)
                elapsed += chunk_s
                if elapsed < self.SKIP_START:
                    continue
                samples = array("h", data)
                rms = (sum(s * s for s in samples) / len(samples)) ** 0.5
                if rms >= self.SILENCE_RMS:
                    buf += data
                    quiet = 0.0
                elif buf:
                    buf += data
                    quiet += chunk_s
                length = len(buf) / 2 / SAMPLE_RATE
                if buf and (quiet >= self.SILENCE_GAP or length >= self.MAX_LEN):
                    if length - quiet >= self.MIN_LEN:
                        await queue.put(Transmission(self.county, audio_path=self._save(buf)))
                    buf, quiet = bytearray(), 0.0
        finally:
            if proc.returncode is None:
                proc.kill()

    def _save(self, pcm: bytes) -> str:
        path = self.outdir / f"{self.county.replace(' ', '_').replace(chr(39), '')}_{time.time():.3f}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SAMPLE_RATE)
            w.writeframes(pcm)
        return str(path)


# ------------------------------------------------------------- Trunk Recorder
class TrunkRecorderSource:
    """Picks up each finished call that Trunk Recorder writes (audio + .json)."""

    def __init__(self, capture_dir: str, talkgroups: dict):
        self.dir = Path(capture_dir)
        self.talkgroups = {int(k): v for k, v in (talkgroups or {}).items()}
        self.seen: set[str] = set()

    async def run(self, queue: asyncio.Queue):
        self.dir.mkdir(parents=True, exist_ok=True)
        # don't replay calls that were already on disk at startup
        self.seen.update(str(p) for p in self.dir.rglob("*.json"))
        log.info("Watching %s for Trunk Recorder calls", self.dir)
        while True:
            for meta in sorted(self.dir.rglob("*.json")):
                key = str(meta)
                if key in self.seen:
                    continue
                self.seen.add(key)
                try:
                    info = json.loads(meta.read_text())
                except Exception:
                    continue
                county = self.talkgroups.get(int(info.get("talkgroup", -1)))
                if not county:
                    continue
                audio = next((meta.with_suffix(ext) for ext in (".wav", ".m4a", ".mp3")
                              if meta.with_suffix(ext).exists()), None)
                if audio:
                    await queue.put(Transmission(county, received_at=info.get("start_time", time.time()),
                                                 audio_path=str(audio)))
            await asyncio.sleep(1)


# -------------------------------------------------------------------- OpenMHz
# Community-run Trunk Recorder feeds of the Maryland FiRST system, published on openmhz.com.
# Only Fire/EMS dispatch and fireground talkgroups are used.
OPENMHZ_DEFAULT = [
    {"system": "esps", "talkgroups": {
        **{n: "Queen Anne's" for n in range(11301, 11307)},
        **{n: "Talbot" for n in range(11501, 11508)},
        **{n: "Caroline" for n in range(12001, 12007)},
        **{n: "Kent" for n in (12801, 12802, 12803, 12804, 12805, 12806, 12810, 12824)}}},
    # Wicomico's own P25 system; talkgroups are picked automatically (Fire/EMS names)
    {"system": "wicmdp25", "county": "Wicomico", "auto": True},
]
_FIRE_TG = ("fire", "ems", "medic", "rescue", "fd ", "fd-", "fireground", "fg ", "disp")
_NOT_FIRE = ("law", "pd", "police", "sheriff", "so ", "detention", "school", "bus", "public works", "roads",
             "water", "parks", "court", "aging")


class OpenMhzSource:
    API = "https://api.openmhz.com"

    def __init__(self, systems: list[dict], every: float = 20.0, min_len: float = 1.5):
        self.systems, self.every, self.min_len = systems, every, min_len
        self.outdir = Path(tempfile.gettempdir()) / "delmarva-ems"
        self.outdir.mkdir(exist_ok=True)
        self.seen: set[str] = set()

    async def _talkgroups(self, c, sysd: dict) -> dict:
        tgs = {int(k): v for k, v in (sysd.get("talkgroups") or {}).items()}
        if sysd.get("auto"):
            r = await c.get(f"{self.API}/{sysd['system']}/talkgroups")
            data = r.json()
            rows = data.get("talkgroups", data) if isinstance(data, dict) else data
            rows = rows.values() if isinstance(rows, dict) else rows
            for t in rows:
                name = f"{t.get('alpha', '')} {t.get('description', '')}".lower()
                if any(w in name for w in _FIRE_TG) and not any(w in name for w in _NOT_FIRE):
                    tgs[int(t["num"])] = sysd["county"]
            log.info("OpenMHz %s: using %d Fire/EMS talkgroups", sysd["system"], len(tgs))
        return tgs

    async def run(self, queue: asyncio.Queue):
        import httpx
        headers = {"User-Agent": "DelmarvaEMSMap/1.0 (private incident dashboard)"}
        async with httpx.AsyncClient(timeout=20, headers=headers, follow_redirects=True) as c:
            tg_maps = {}
            for sysd in self.systems:
                try:
                    tg_maps[sysd["system"]] = await self._talkgroups(c, sysd)
                except Exception as e:
                    log.warning("OpenMHz %s talkgroups: %s", sysd["system"], e)
                    tg_maps[sysd["system"]] = {int(k): v for k, v in (sysd.get("talkgroups") or {}).items()}
            first = True
            while True:
                for sysd in self.systems:
                    name, tgs = sysd["system"], tg_maps.get(sysd["system"], {})
                    if not tgs:
                        continue
                    try:
                        calls = (await c.get(f"{self.API}/{name}/calls")).json().get("calls", [])
                    except Exception as e:
                        log.warning("OpenMHz %s: %s", name, e)
                        continue
                    for call in sorted(calls, key=lambda x: x.get("time", "")):
                        cid = call.get("_id")
                        if not cid or f"{name}:{cid}" in self.seen:
                            continue
                        self.seen.add(f"{name}:{cid}")
                        if first:
                            continue                     # don't replay calls from before startup
                        county = tgs.get(int(call.get("talkgroupNum", -1)))
                        if not county or float(call.get("len") or 0) < self.min_len or not call.get("url"):
                            continue
                        try:
                            audio = (await c.get(call["url"])).content
                        except Exception as e:
                            log.warning("OpenMHz audio %s: %s", cid, e)
                            continue
                        path = self.outdir / f"omhz_{name}_{cid}.m4a"
                        path.write_bytes(audio)
                        from datetime import datetime
                        try:
                            ts = datetime.fromisoformat(call["time"].replace("Z", "+00:00")).timestamp()
                        except Exception:
                            ts = time.time()
                        await queue.put(Transmission(county, received_at=ts, audio_path=str(path)))
                first = False
                if len(self.seen) > 20000:
                    self.seen = set(list(self.seen)[-5000:])
                await asyncio.sleep(self.every)


# ----------------------------------------------------------------------- Demo
DEMO_SCRIPT = [
    ("Talbot", "Talbot Medic 61, Station 60, respond to the 100 block of Goldsborough Street, Easton, for a 78 year old female, fall with hip injury."),
    ("Wicomico", "Salisbury Medic 1, Engine 16, respond Route 50 eastbound at Route 13, Salisbury, for a two vehicle MVA with injuries, one vehicle in the roadway, near the Riverwalk."),
    ("Queen Anne's", "Medic 14, respond to the 200 block of Thompson Creek Road, Stevensville, for a 54 year old male, chest pain, conscious and breathing."),
    ("Dorchester", "Cambridge Engine 1, Medic 1, respond to the 600 block of Race Street, Cambridge, reported kitchen fire, occupants out of the house."),
    ("Caroline", "Caroline Medic 100, respond to the 300 block of Market Street, Denton, for a diabetic emergency, 62 year old male."),
    ("Dorchester", "Cambridge command to Dorchester, we have heavy fire extending to the attic, strike a second alarm."),
    ("Kent", "Kent Medic 1, Chestertown, respond to the 100 block of High Street, Chestertown, for an unresponsive person."),
    ("Somerset", "Somerset Medic 3, respond Route 13 northbound near Princess Anne for a single vehicle crash, vehicle in the ditch, one patient."),
    ("Talbot", "Talbot Medic 61 transporting one patient to UM Easton, units in service."),
    ("Wicomico", "Command to Wicomico, Route 50 at Route 13 situation is under control, two patients transported, eastbound right lane still blocked for the tow."),
    ("Dorchester", "Cambridge command, fire is knocked down, situation under control, units will be clearing shortly."),
    ("Queen Anne's", "Medic 14 transporting one to Anne Arundel Medical Center, under control."),
]


class DemoSource:
    def __init__(self, pace: float = 12.0):
        self.pace = pace

    async def run(self, queue: asyncio.Queue):
        await asyncio.sleep(3)
        while True:
            for county, text in DEMO_SCRIPT:
                await queue.put(Transmission(county, text=text))
                await asyncio.sleep(self.pace + random.uniform(-3, 3))
            await asyncio.sleep(240)   # let the map empty out, then replay


def build_sources(cfg: dict, demo: bool):
    if demo or cfg.get("source") == "demo":
        return [DemoSource()]
    if cfg.get("source") == "openmhz":
        systems = (cfg.get("openmhz") or {}).get("systems") or OPENMHZ_DEFAULT
        log.info("Audio from OpenMHz: %s", ", ".join(x["system"] for x in systems))
        return [OpenMhzSource(systems)]
    if cfg.get("source") == "none":
        log.info("No radio audio source: showing real CHART, news, weather and alerts only")
        return []
    if cfg.get("source") == "trunk_recorder":
        tr = cfg.get("trunk_recorder", {})
        return [TrunkRecorderSource(tr.get("capture_dir", "./tr_captures"), tr.get("talkgroups", {}))]
    if cfg.get("source") == "broadcastify":
        feeds = [f for f in cfg.get("broadcastify", {}).get("feeds", []) if f.get("stream_url")]
        if not feeds:
            raise SystemExit("No Broadcastify stream_url values set in config.yaml "
                             "(these come with a Broadcastify Developer Program license).")
        return [BroadcastifySource(f["county"], f["stream_url"]) for f in feeds]
    raise SystemExit(f"Unknown source: {cfg.get('source')}")
