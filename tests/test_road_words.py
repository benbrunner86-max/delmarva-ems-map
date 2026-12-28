from scanmap.conditions import road_words as w


def test_places():
    assert w("DE-9 (TAYLORS BRIDGE RD) IS CLOSED FOR ROAD WORK BETWEEN UNION CHURCH RD AND CEDAR SWAMP RD UNTIL JULY 3, 2026.") == \
        "DE-9 (Taylors Bridge Rd) is closed for road work between Union Church Rd and Cedar Swamp Rd until July 3, 2026."
    assert w("POWELL FARM RD CLOSED BETWEEN BURBAGE RD AND DAISY RD DUE TO ROAD WORK") == "Powell Farm Rd closed between Burbage Rd and Daisy Rd due to road work"
    assert w("S DUPONT BLVD (US-13) NORTHBOUND AT BIG OAK RD") == "S Dupont Blvd (US-13) Northbound at Big Oak Rd"
    assert w("US 301 NORTH/SOUTH BETWEEN GALENA RD AND RIVER RD") == "US 301 North/south between Galena Rd and River Rd".replace("North/south", "North/South")


def test_route_without_a_space():
    assert w("US 301 SOUTH AT MD290") == "US 301 South at MD 290"


def test_sentences():
    assert w("SEEK ALTERNATE ROUTE. UNTIL FRI, JAN 8, 2027.", True) == "Seek alternate route. Until Fri, Jan 8, 2027."
    assert w("LEFT TURN LANE CLOSED ON US-13 UNTIL MAY 4", True) == "Left turn lane closed on US-13 until May 4"
