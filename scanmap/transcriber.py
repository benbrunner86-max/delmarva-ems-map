"""Speech-to-text.

- With GROQ_API_KEY set: Groq's hosted Whisper (whisper-large-v3-turbo). Free tier, very fast,
  and accurate. Used on small cloud servers that can't run Whisper themselves.
- Otherwise, or if Groq is unavailable or over its free limit: faster-whisper on this machine.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

from .places import vocabulary

log = logging.getLogger(__name__)


class Transcriber:
    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self._model = None
        self._groq_paused_until = 0.0

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            name = self.cfg.get("model", "small.en")
            log.info("Loading Whisper model %s (first run downloads it)…", name)
            self._model = WhisperModel(name, device=self.cfg.get("device", "auto"),
                                       compute_type=self.cfg.get("compute_type", "auto"))
        return self._model

    def _transcribe(self, path: str, county: str) -> str:
        model = self._load()
        segments, _ = model.transcribe(
            path, language="en", beam_size=5, vad_filter=True,
            initial_prompt=vocabulary(county), condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segments).strip()
        return text

    async def _groq(self, path: str, county: str) -> str | None:
        key = os.environ.get("GROQ_API_KEY")
        if not key or time.time() < self._groq_paused_until:
            return None
        import httpx
        try:
            with open(path, "rb") as f:
                audio = f.read()
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.post("https://api.groq.com/openai/v1/audio/transcriptions",
                                 headers={"Authorization": f"Bearer {key}"},
                                 data={"model": self.cfg.get("groq_model", "whisper-large-v3-turbo"),
                                       "language": "en", "response_format": "json",
                                       "prompt": vocabulary(county)[:800]},
                                 files={"file": (os.path.basename(path), audio)})
            if r.status_code == 429:                       # free limit reached: use local model a while
                wait = float(r.headers.get("retry-after") or 300)
                self._groq_paused_until = time.time() + wait
                log.warning("Groq free limit reached; using the local model for %.0f s", wait)
                return None
            r.raise_for_status()
            return (r.json().get("text") or "").strip()
        except Exception as e:
            log.warning("Groq transcription failed (%s); using the local model", e)
            return None

    async def transcribe(self, path: str, county: str) -> str:
        try:
            text = await self._groq(path, county)
            if text is not None:
                return text
            return await asyncio.to_thread(self._transcribe, path, county)
        finally:
            # only delete temp clips we made, never Trunk Recorder's archive
            if "delmarva-ems" in path:
                try:
                    os.remove(path)
                except OSError:
                    pass
