"""Approximate town centers for all 14 Delmarva counties (MD, DE and VA).

Used to (1) bias geocoding, (2) fall back to a town-level pin when a street
address can't be resolved, and (3) give Whisper a vocabulary of local names.
Coordinates are approximate town centers.
"""

TOWNS = {
    "Talbot": {
        "Easton": (38.774, -76.076), "St. Michaels": (38.785, -76.224),
        "Oxford": (38.686, -76.172), "Tilghman": (38.711, -76.336),
        "Trappe": (38.658, -76.058), "Cordova": (38.875, -75.999),
        "Queen Anne": (38.920, -75.953), "Wittman": (38.792, -76.296),
        "Royal Oak": (38.736, -76.177), "Bozman": (38.770, -76.275),
    },
    "Queen Anne's": {
        "Centreville": (39.042, -76.066), "Stevensville": (38.981, -76.317),
        "Chester": (38.975, -76.289), "Grasonville": (38.958, -76.210),
        "Queenstown": (38.989, -76.157), "Sudlersville": (39.186, -75.858),
        "Church Hill": (39.144, -75.980), "Kent Island": (38.940, -76.300),
        "Kennedyville": (39.297, -75.995), "Barclay": (39.144, -75.866),
        "Crumpton": (39.236, -75.928), "Ruthsburg": (39.003, -75.975),
    },
    "Caroline": {
        "Denton": (38.885, -75.827), "Federalsburg": (38.694, -75.772),
        "Greensboro": (38.973, -75.805), "Preston": (38.711, -75.908),
        "Ridgely": (38.948, -75.884), "Goldsboro": (39.033, -75.787),
        "Henderson": (39.074, -75.766), "Marydel": (39.113, -75.751),
        "Hillsboro": (38.917, -75.938), "Choptank": (38.683, -75.950),
    },
    "Kent": {
        "Chestertown": (39.209, -76.067), "Rock Hall": (39.138, -76.235),
        "Galena": (39.342, -75.877), "Millington": (39.259, -75.838), "Georgetown": (39.364, -75.885),
        "Betterton": (39.367, -76.063), "Worton": (39.287, -76.097),
        "Tolchester": (39.213, -76.238), "Kennedyville": (39.297, -75.995),
    },
    "Dorchester": {
        "Cambridge": (38.563, -76.079), "Hurlock": (38.624, -75.855),
        "East New Market": (38.598, -75.923), "Secretary": (38.609, -75.948),
        "Vienna": (38.484, -75.825), "Taylors Island": (38.470, -76.300),
        "Church Creek": (38.503, -76.152), "Linkwood": (38.540, -75.950),
        "Eldorado": (38.583, -75.785), "Hoopers Island": (38.300, -76.240),
        "Madison": (38.510, -76.225), "Galestown": (38.564, -75.716),
    },
    "Wicomico": {
        "Salisbury": (38.361, -75.599), "Fruitland": (38.322, -75.620),
        "Delmar": (38.456, -75.577), "Hebron": (38.420, -75.687),
        "Mardela Springs": (38.459, -75.755), "Sharptown": (38.540, -75.720),
        "Pittsville": (38.395, -75.413), "Willards": (38.389, -75.351),
        "Parsonsburg": (38.385, -75.470), "Allen": (38.287, -75.690),
        "Nanticoke": (38.268, -75.905), "Quantico": (38.343, -75.770),
        "Powellville": (38.330, -75.370), "Bivalve": (38.300, -75.880),
    },
    "Somerset": {
        "Princess Anne": (38.203, -75.692), "Crisfield": (37.984, -75.854),
        "Westover": (38.120, -75.700), "Deal Island": (38.152, -75.948),
        "Marion Station": (38.030, -75.750), "Eden": (38.280, -75.650),
        "Mount Vernon": (38.230, -75.840), "Fairmount": (38.110, -75.800),
        "Smith Island": (37.990, -76.030),
    },
    "Cecil": {
        "Elkton": (39.607, -75.833), "North East": (39.600, -75.941), "Rising Sun": (39.698, -76.063),
        "Perryville": (39.560, -76.072), "Port Deposit": (39.604, -76.116), "Chesapeake City": (39.528, -75.811),
        "Cecilton": (39.404, -75.871), "Charlestown": (39.574, -75.979), "Conowingo": (39.680, -76.155),
        "Earleville": (39.427, -75.932), "Warwick": (39.418, -75.776), "Colora": (39.669, -76.096),
        "Calvert": (39.700, -75.975), "Childs": (39.645, -75.865), "Fair Hill": (39.700, -75.860),
    },
    "Worcester": {
        "Snow Hill": (38.177, -75.393), "Ocean City": (38.337, -75.085), "Berlin": (38.323, -75.218),
        "Pocomoke City": (38.076, -75.568), "Ocean Pines": (38.395, -75.151), "West Ocean City": (38.332, -75.106),
        "Bishopville": (38.443, -75.187), "Girdletree": (38.094, -75.392), "Stockton": (38.047, -75.410),
        "Newark": (38.255, -75.289), "Showell": (38.401, -75.213), "Whaleyville": (38.396, -75.290),
        "Public Landing": (38.150, -75.290),
    },
    "New Castle": {
        "Wilmington": (39.739, -75.540), "Newark": (39.684, -75.750), "New Castle": (39.662, -75.566),
        "Middletown": (39.450, -75.716), "Bear": (39.629, -75.658), "Hockessin": (39.788, -75.697),
        "Claymont": (39.801, -75.460), "Delaware City": (39.578, -75.589), "Odessa": (39.457, -75.662),
        "Townsend": (39.395, -75.692), "Glasgow": (39.605, -75.745), "Newport": (39.714, -75.609),
        "Elsmere": (39.739, -75.598), "Pike Creek": (39.731, -75.704), "Brookside": (39.667, -75.727),
        "Wilmington Manor": (39.687, -75.584), "Christiana": (39.665, -75.659), "Port Penn": (39.516, -75.577),
        "St. Georges": (39.555, -75.651), "Arden": (39.809, -75.487), "Greenville": (39.779, -75.598),
    },
    "Kent (DE)": {
        "Dover": (39.158, -75.524), "Smyrna": (39.300, -75.605), "Milford": (38.913, -75.428),
        "Camden": (39.113, -75.542), "Wyoming": (39.118, -75.559), "Harrington": (38.924, -75.578),
        "Marydel": (39.110, -75.746),   # Marydel straddles the state line (also listed under Caroline)
        "Felton": (39.008, -75.578), "Clayton": (39.290, -75.634), "Frederica": (39.009, -75.466),
        "Magnolia": (39.073, -75.477), "Hartly": (39.169, -75.713), "Kenton": (39.228, -75.666),
        "Leipsic": (39.244, -75.518), "Cheswold": (39.219, -75.585), "Houston": (38.917, -75.506),
        "Bowers Beach": (39.058, -75.400), "Little Creek": (39.166, -75.449), "Marydel (DE)": (39.112, -75.746),
        "Dover AFB": (39.130, -75.466), "Rising Sun-Lebanon": (39.100, -75.507),
    },
    "Sussex": {
        "Georgetown": (38.690, -75.386), "Lewes": (38.775, -75.139), "Rehoboth Beach": (38.721, -75.076),
        "Delmar": (38.456, -75.577),     # Delmar straddles the state line (also listed under Wicomico)
        "Seaford": (38.641, -75.611), "Laurel": (38.557, -75.572), "Millsboro": (38.592, -75.291),
        "Milton": (38.778, -75.310), "Bridgeville": (38.743, -75.605), "Selbyville": (38.460, -75.221),
        "Dewey Beach": (38.693, -75.075), "Bethany Beach": (38.540, -75.055), "Fenwick Island": (38.462, -75.051),
        "Ocean View": (38.545, -75.089), "Millville": (38.548, -75.121), "Long Neck": (38.620, -75.151),
        "Blades": (38.636, -75.609), "Greenwood": (38.807, -75.591), "Ellendale": (38.807, -75.425),
        "Frankford": (38.521, -75.234), "Dagsboro": (38.549, -75.246), "Slaughter Beach": (38.913, -75.306),
        "Harbeson": (38.723, -75.276), "Lincoln": (38.866, -75.413), "Gumboro": (38.468, -75.384),
        "Delmar (DE)": (38.457, -75.577), "Bethel": (38.574, -75.620), "Angola": (38.665, -75.170),
    },
    "Accomack": {
        "Accomac": (37.719, -75.666), "Chincoteague": (37.933, -75.379), "Onancock": (37.712, -75.749),
        "Parksley": (37.787, -75.653), "Onley": (37.692, -75.712), "Bloxom": (37.829, -75.621),
        "Tangier": (37.825, -75.993), "Wachapreague": (37.606, -75.687), "Saxis": (37.922, -75.724),
        "New Church": (37.980, -75.534), "Wallops Island": (37.940, -75.466), "Melfa": (37.650, -75.741),
        "Painter": (37.584, -75.782), "Keller": (37.620, -75.764), "Atlantic": (37.901, -75.504),
        "Temperanceville": (37.893, -75.549), "Oak Hall": (37.955, -75.557), "Belle Haven": (37.555, -75.827),
        "Hallwood": (37.877, -75.590), "Greenbackville": (38.000, -75.385),
    },
    "Northampton": {
        "Eastville": (37.353, -75.946), "Cape Charles": (37.264, -76.018), "Exmore": (37.532, -75.829),
        "Nassawadox": (37.473, -75.857), "Cheriton": (37.290, -75.965), "Machipongo": (37.405, -75.896),
        "Oyster": (37.288, -75.924), "Willis Wharf": (37.517, -75.807), "Bayview": (37.330, -75.983),
        "Kiptopeke": (37.167, -75.990),
    },
}

COUNTIES = list(TOWNS)

# Extra towns and villages from OpenStreetMap, written by tools/build_osm.py on the server.
# A name found there that is not listed above is added to its county.
# the main towns (before the OpenStreetMap villages and hamlets are added): for naming an area
MAIN_TOWNS = {c: dict(ts) for c, ts in TOWNS.items()}

# OpenStreetMap names that aren't towns people use there and clash with a real town elsewhere
# (OSM has a "Milton" point in Dorchester; every Milton call is Milton, Delaware)
OSM_SKIP = {"Dorchester": {"milton"}}

try:
    import json as _json
    from pathlib import Path as _Path
    _osm = _Path(__file__).with_name("places_osm.json")
    if _osm.exists():
        for _c, _ts in _json.loads(_osm.read_text()).items():
            if _c in TOWNS:
                for _n, _ll in _ts.items():
                    if _n.lower() in OSM_SKIP.get(_c, set()):
                        continue
                    TOWNS[_c].setdefault(_n, tuple(_ll))
except Exception:      # a bad file must never stop the bot
    pass

# The whole Delmarva peninsula, used to keep geocoding results local.
DELMARVA_BOUNDS = {"south": 37.05, "west": -76.45, "north": 39.85, "east": -74.98}



def town_lookup(town: str | None, county: str | None):
    """Return (lat, lon, town, county) for a town name, or None."""
    if not town:
        return None
    t = town.strip().lower()
    counties = [county] if county in TOWNS else COUNTIES
    for c in counties:
        for name, (lat, lon) in TOWNS[c].items():
            if name.lower() == t:
                return lat, lon, name, c
    return None


def town_counties(town: str) -> list[str]:
    """Every covered county that has a town by this name (Milton -> ['Sussex']; Georgetown -> several)."""
    k = " ".join((town or "").lower().replace("saint ", "st ").replace(".", "").split())
    if not k:
        return []
    return [c for c, ts in TOWNS.items()
            if any(" ".join(n.lower().replace("saint ", "st ").replace(".", "").split()) == k for n in ts)]


def fix_county(town: str, county: str) -> str:
    """The right county for a call in `town`: the given county if it has that town, otherwise the one
    other covered county that does (a source that files a Milton, DE call under Dorchester)."""
    have = town_counties(town)
    if not have or county in have:
        return county
    return have[0] if len(have) == 1 else county


def county_center(county: str):
    towns = TOWNS.get(county)
    if not towns:
        return None
    lats = [v[0] for v in towns.values()]
    lons = [v[1] for v in towns.values()]
    return sum(lats) / len(lats), sum(lons) / len(lons)


def vocabulary(county: str | None = None) -> str:
    """Prompt text that helps Whisper spell local names correctly."""
    names = []
    for c in ([county] if county in TOWNS else COUNTIES):
        names.extend(TOWNS[c])
    extra = ("Route 50, Route 13, Route 301, Route 404, Route 213, Route 16, Route 331, Route 1, Route 113, Route 9, Route 40, "
             "Medic, Ambo, Engine, Squad, Rescue, Tanker, Brush, Chief, MVA, "
             "unresponsive, difficulty breathing, chest pain, fall, structure fire, "
             "under control, in service, transporting, en route, on scene")
    return f"EMS dispatch, Delmarva Peninsula. {', '.join(names)}. {extra}."


# New Castle County is covered only around Newark and Smyrna (the rest of the county is left off the map)
NEW_CASTLE_KEEP = {"newark": (39.684, -75.750, 3.5), "smyrna": (39.300, -75.605, 3.0)}   # lat, lon, miles


# the Chesapeake Bay Bridge (US 50/301), Sandy Point to Kent Island: kept even though its west end is in Anne Arundel
BAY_BRIDGE = (38.993, -76.372)


def on_bay_bridge(lat, lon) -> bool:
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return 38.975 <= lat <= 39.015 and -76.415 <= lon <= -76.335


_outlines: list | None = None


def in_area(lat, lon, slack_miles: float = 0.2) -> bool:
    """True for a point inside the covered counties, by the map's own county outlines (web/counties.js), with a
    little slack because the outlines are simplified. New Castle County counts only around Newark and Smyrna."""
    global _outlines
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    if _outlines is None:
        import json
        from pathlib import Path
        s = (Path(__file__).resolve().parent.parent / "web" / "counties.js").read_text()
        _outlines = [(c["n"], ring) for c in json.JSONDecoder().raw_decode(s[s.index("["):])[0] for ring in c["r"]]
    if on_bay_bridge(lat, lon):
        return True
    for name, ring in _outlines:
        inside, close, j = False, False, len(ring) - 1
        for i in range(len(ring)):
            (y1, x1), (y2, x2) = ring[j], ring[i]
            if (y2 > lat) != (y1 > lat) and lon < (x1 - x2) * (lat - y2) / (y1 - y2) + x2:
                inside = not inside
            # distance in miles to this stretch of the outline
            ax, ay, bx, by = (x1 - lon) * 53.8, (y1 - lat) * 69.0, (x2 - lon) * 53.8, (y2 - lat) * 69.0
            dx, dy = bx - ax, by - ay
            t = max(0.0, min(1.0, -(ax * dx + ay * dy) / ((dx * dx + dy * dy) or 1)))
            close = close or (ax + t * dx) ** 2 + (ay + t * dy) ** 2 <= slack_miles ** 2
            j = i
        if (inside or close) and in_coverage(name, "", lat, lon):
            return True
    return False


def in_coverage(county: str, town: str = "", lat: float | None = None, lon: float | None = None) -> bool:
    """False for a call in New Castle County that isn't in or near Newark or Smyrna."""
    t = (town or "").strip().lower()
    if t in NEW_CASTLE_KEEP:
        return True
    near_kept = False
    if lat is not None and lon is not None:
        import math
        for la, lo, mi in NEW_CASTLE_KEEP.values():
            d = math.hypot((lat - la) * 69.0, (lon - lo) * 53.6)
            if d <= mi:
                near_kept = True
    if (county or "").strip() == "New Castle":
        # a call named for another New Castle County town (Wilmington, Bear, Glasgow, New Castle...) is left off
        # even when its pin is close; neighborhoods with no town of their own go by distance
        other = {n.lower() for n in TOWNS.get("New Castle", {})} - set(NEW_CASTLE_KEEP)
        if t in other:
            return False
        return near_kept
    # a pin with no county that lands in northern New Castle (above Smyrna's area) is left off too
    if lat is not None and lon is not None and not county and 39.38 < lat < 39.85 and -75.80 < lon < -75.40:
        return near_kept
    return True
