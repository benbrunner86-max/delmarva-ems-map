"""Approximate town centers for the covered counties.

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
        "Galena": (39.342, -75.877), "Millington": (39.259, -75.838),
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
}

COUNTIES = list(TOWNS)

# Roughly the Delmarva peninsula, used to keep geocoding results local.
DELMARVA_BOUNDS = {"south": 37.85, "west": -76.50, "north": 39.85, "east": -75.00}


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
    extra = ("Route 50, Route 13, Route 301, Route 404, Route 213, Route 16, Route 331, "
             "Medic, Ambo, Engine, Squad, Rescue, Tanker, Brush, Chief, MVA, "
             "unresponsive, difficulty breathing, chest pain, fall, structure fire, "
             "under control, in service, transporting, en route, on scene")
    return f"EMS dispatch, Maryland Eastern Shore. {', '.join(names)}. {extra}."
