from tools.find_runlogs import home_town
def test_home_town():
    t = lambda d, x, st="MD": home_town(d, x, st)
    assert t("hurlockvfc.org", "Hurlock Fire Company - Dorchester County, Maryland") == ("Hurlock", "Dorchester")
    assert t("eastnewmarketvfd.com", "East New Market Fire Department") == ("East New Market", "Dorchester")
    assert t("chestertownvfc.org", "Chestertown Volunteer Fire Company - Kent County") == ("Chestertown", "Kent")
    assert t("dentonvfc.com", "Live Run Log - Denton Volunteer Fire Company") == ("Denton", "Caroline")
    assert t("qahvfc.com", "Queen Anne-Hillsboro Vol. Fire Co. - Queen Anne, Maryland")[1] in ("Talbot", "Caroline")
    assert t("stmichaelsfd.org", "St. Michaels Fire Department") == ("St. Michaels", "Talbot")
    assert t("x.com", "Rehoboth Beach Vol. Fire Co.", "DE") == ("Rehoboth Beach", "Sussex")
