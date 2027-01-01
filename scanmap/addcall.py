"""The "Add a call" page (/add-call, behind the map login): one recording picked by hand, checked, then posted.

Someone with the map login downloads a call they heard, drops the file here, and the server writes out what was
said, works out the type of call and the place, and shows it. Nothing reaches the map until they press
"Put it on the map". It handles one recording at a time and never fetches anything from OpenMHz itself: their terms
(openmhz.com/terms) allow reusing calls with credit, but not collecting them automatically without permission.

What is posted: type of call, road by the hundred block, town. House numbers are dropped, and medical calls carry no
details. The transcript is only shown to the person adding the call; it isn't saved.
"""
from __future__ import annotations

import logging
import re
import tempfile
import time
import uuid
from pathlib import Path

from aiohttp import web

from .incidents import Incident, hundred_block, street_name, title_text
from .places import TOWNS, in_coverage
from .uploads import AUDIO_EXT, MAX_BYTES

log = logging.getLogger(__name__)
PAGE = Path(__file__).resolve().parent.parent / "web" / "add-call.html"
CATEGORIES = ("medical", "fire", "crash", "safety", "other")
MAX_AGE = 24 * 3600                       # the map's list covers 24 hours
SOURCE = "OpenMHz"                        # the map page shows their credit when a call has this source

_ROAD = (r"(?:street|st|road|rd|avenue|ave|drive|dr|lane|ln|court|ct|circle|cir|boulevard|blvd|highway|hwy|way|place|pl"
         r"|terrace|ter|trail|trl|parkway|pkwy|pike)")
# "at 612 North Race Street" -> "at North Race Street"; "Route 50" and "2 vehicles" are left alone
_HOUSE = re.compile(rf"\b\d{{1,6}}[a-z]?\s+(?=(?:[a-z][\w.']*\s+){{1,4}}?{_ROAD}\b)", re.I)
_AGE = re.compile(r"\b(?:an?\s+)?\d{1,3}[- ]?(?:y/?o|years?[- ]old|year[- ]olds?|months?[- ]old|month[- ]olds?)\b[,]?\s*"
                  r"(?:(?:male|female|man|woman|boy|girl|patient)\b[,]?\s*)?", re.I)
_STAMP = re.compile(r"(?<!\d)(1[6-9]\d{8}|2\d{9})(?!\d)")


def block_only(street: str) -> str:
    """'612 Race Street' -> '600 block of Race Street'; 'Route 50 at Route 404' stays as it is."""
    street = " ".join((street or "").split())[:120]
    block = hundred_block(street)
    if not block:
        return street
    return street_name(street) if block == "1-99 block" else f"{block} of {street_name(street)}"


def scrub(text: str, category: str) -> str:
    """The line under the title. None for medical calls; no house numbers or ages on the others."""
    if category == "medical":
        return ""
    text = _AGE.sub("", _HOUSE.sub("", " ".join((text or "").split())))
    return re.sub(r"\s{2,}", " ", text).strip(" ,;·")[:140]


def time_in_name(name: str) -> float | None:
    """Recorders often put the call's start time (seconds since 1970) in the file name."""
    for m in _STAMP.finditer(name or ""):
        t = float(m.group(1))
        if 0 <= time.time() - t <= MAX_AGE:
            return t
    return None


class AddCall:
    def __init__(self, board, transcriber, extractor, geocoder):
        self.board, self.transcriber, self.extractor, self.geocoder = board, transcriber, extractor, geocoder
        self.outdir = Path(tempfile.gettempdir()) / "delmarva-ems"     # the transcriber deletes clips kept here
        self.outdir.mkdir(exist_ok=True)
        self.busy = False

    def routes(self, app: web.Application):
        app.router.add_get("/add-call", self.page)
        app.router.add_get("/add-call/towns.json", self.towns)
        app.router.add_post("/add-call/read", self.read)
        app.router.add_post("/add-call/locate", self.locate)
        app.router.add_post("/add-call/post", self.post)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _own_page(request):
        """Only from the map's own pages: another website can't use a logged-in browser to post calls."""
        origin = request.headers.get("Origin")
        if origin and origin.split("://", 1)[-1] != request.host:
            raise web.HTTPForbidden()

    async def _json(self, request) -> dict:
        self._own_page(request)
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest()
        return data

    @staticmethod
    def _say(text: str, status: int = 400):
        return web.json_response({"error": text}, status=status)

    @staticmethod
    def _place(data: dict) -> tuple[str, str, str]:
        county = str(data.get("county") or "")
        return (county if county in TOWNS else ""), " ".join(str(data.get("town") or "").split())[:60], \
            block_only(str(data.get("street") or ""))

    async def _find(self, street: str, town: str, county: str) -> dict:
        loc = await self.geocoder.locate(street, town, county)
        return dict(loc, sure=loc["precision"] != "county")

    # ------------------------------------------------------------------ pages
    async def page(self, request):
        return web.FileResponse(PAGE, headers={"Cache-Control": "no-cache"})

    async def towns(self, request):
        return web.json_response({c: sorted(t) for c, t in TOWNS.items()})

    async def read(self, request):
        """One recording in, a draft out. Nothing is posted."""
        self._own_page(request)
        if not request.content_type.startswith("multipart/"):
            raise web.HTTPUnsupportedMediaType()
        if self.busy:
            return self._say("Still working on the last recording. Try again in a moment.", 429)
        self.busy = True
        path = None
        try:
            county, audio, name = "", None, ""
            async for part in await request.multipart():
                if part.filename and audio is None:
                    name, data = part.filename, bytearray()
                    while chunk := await part.read_chunk(65536):
                        data += chunk
                        if len(data) > MAX_BYTES:
                            return self._say("That file is too big for a single radio call (8 MB at most).", 413)
                    audio = bytes(data)
                elif part.name == "county":
                    county = (await part.text())[:40]
            if county not in TOWNS:
                return self._say("Pick the county first.")
            ext = Path(name).suffix.lower()
            if not audio or ext not in AUDIO_EXT:
                return self._say("That isn't a sound file the map can read (m4a, mp3, wav, aac, ogg, opus or flac).")
            path = self.outdir / f"added-{uuid.uuid4().hex}{ext}"
            path.write_bytes(audio)
            try:
                text = (await self.transcriber.transcribe(str(path), county) or "").strip()
            except Exception:
                log.exception("Add a call: could not transcribe")
                return self._say("Couldn't make out that recording. Try it again, or try another one.", 502)
            if not text:
                return self._say("No speech was heard in that recording.", 422)
            info = await self.extractor.extract(text, county, [])
            info = info if isinstance(info, dict) else {}
            category = info.get("category") if info.get("category") in CATEGORIES else "other"
            street = block_only(info.get("street") or "")
            loc = await self._find(street, str(info.get("town") or ""), county)
            return web.json_response({
                "transcript": text, "county": loc["county"], "town": loc["town"], "street": street,
                "nature": title_text(info["nature"]) if info.get("nature") else "", "category": category,
                "details": scrub(info.get("details") or "", category),
                "cross_streets": scrub(info.get("cross_streets") or "", "crash") if category == "crash" else "",
                "traffic_impact": bool(info.get("traffic_impact")), "time": time_in_name(name),
                "dispatch": info.get("action") == "new", "location": loc})
        finally:
            self.busy = False
            if path is not None:
                path.unlink(missing_ok=True)

    async def locate(self, request):
        county, town, street = self._place(await self._json(request))
        if not county:
            return self._say("Pick the county first.")
        return web.json_response(dict(await self._find(street, town, county), street=street))

    async def post(self, request):
        """The person checked it and pressed the button."""
        data = await self._json(request)
        county, town, street = self._place(data)
        nature = " ".join(str(data.get("nature") or "").split())[:80]
        category = data.get("category")
        if not county or not nature or category not in CATEGORIES:
            return self._say("Fill in the county, the type of call and what it is.")
        now = time.time()
        try:
            at = float(data.get("time") or 0)
        except (TypeError, ValueError):
            at = 0
        if not now - MAX_AGE <= at <= now + 120:
            return self._say("The time has to be within the last 24 hours.")
        at = min(at, now)
        loc = await self._find(street, town, county)
        if not loc["sure"]:
            return self._say("The map can't find that place. Pick the nearest town.", 422)
        if not in_coverage(loc["county"], loc["town"] or town, loc["lat"], loc["lon"]):
            return self._say("That place is outside the area the map covers.", 422)
        inc = Incident(
            county=loc["county"], town=loc["town"] or town, nature=_HOUSE.sub("", nature), category=category,
            details=scrub(str(data.get("details") or ""), category), street=street,
            lat=loc["lat"], lon=loc["lon"], precision=loc["precision"], first_called=at,
            # the 45-minute Active clock runs from the call itself, so an older one isn't shown as happening now
            last_heard=at, source=SOURCE, traffic_impact=bool(data.get("traffic_impact")),
            cross_streets=scrub(str(data.get("cross_streets") or ""), "crash") if category == "crash" else "",
            alarm=1 if category == "fire" else None)
        await self.board.add(inc, "")
        if inc.id in self.board.items:
            log.info("Added by hand: %s in %s, %s (%s-level pin)", inc.nature, inc.town, inc.county, inc.precision)
            return web.json_response({"added": True, "id": inc.id})
        return web.json_response({"added": False})
