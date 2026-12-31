"""Which OpenStreetMap doctors and clinics read as GP practices (Ireland, #144)."""

import polars as pl
import pytest

from lix_pipeline.stage import health
from lix_pipeline.stage.health import is_gp_practice


def test_is_gp_practice_keeps_surgeries_and_named_gp_clinics_only():
    df = pl.DataFrame(
        {
            "name": [
                "Ranelagh Medical Centre", "The Chiropody Surgery", "Cook Street Chiropody",
                "The Well Woman Centre", "OxyGeneration", "Affidea Letterkenny",
                "Dr Murphy", None, "Glasnevin Family Practice", "Skin Laser Clinic",
            ],
            "value": [
                "clinic", "doctors", "doctors", "clinic", "clinic", "clinic",
                "doctors", "doctors", "clinic", "doctors",
            ],
            "healthcare:speciality": [
                None, None, "podiatry", None, None, None, "general", None, None, None,
            ],
        }
    )  # fmt: skip
    kept = df.filter(is_gp_practice(df))["name"].to_list()
    assert kept == ["Ranelagh Medical Centre", "Dr Murphy", None, "Glasnevin Family Practice"]


def reads_as_gp(name: str, value: str, speciality: str | None = None) -> bool:
    row = pl.DataFrame(
        {"name": [name], "value": [value], "healthcare:speciality": [speciality]},
        schema_overrides={"healthcare:speciality": pl.Utf8},
    )
    return row.select(is_gp_practice(row)).item()


@pytest.mark.parametrize("value", ["doctors", "clinic"])
@pytest.mark.parametrize(
    "name",
    [
        "Caredoc", "SouthDoc", "South Doc Youghal", "Shannon Doc", "Shannondoc Thurles",
        "Shannondoc.ie", "Westdoc", "MIDOC", "NEDOC Drogheda", "NoWDOC Derrybeg", "E Doc",
        "East Doc", "Dub Doc", "DL Doc", "D-Doc", "KDoc Naas", "Luke Doc", "TLC Doc Tallaght",
        "Limerick Doc", "Westdoc Health Centre",
    ],
)  # fmt: skip
def test_an_out_of_hours_service_is_not_a_practice(name, value):
    """Glennamaddy read 0.3 km from a GP: a Westdoc base, open when practices are closed (#517)."""
    assert not reads_as_gp(name, value)


def test_a_practice_with_doc_in_its_name_stays():
    """The first three are on the map and not on the HSE's page of out-of-hours services."""
    for name in ("Roc Doc", "Gpdoc", "HelloDoc", "East Doctors"):
        assert reads_as_gp(name, "doctors"), name
    assert reads_as_gp("Ayrfield Medical Centre & Caredoc", "clinic")


def test_a_medical_or_health_centre_stays_beside_a_dentist_or_a_day_hospital():
    """Newbridge and Ballinasloe had no practice near, with theirs on the map (#517)."""
    for name, value in (
        ("Newbridge Medical & Dental", "doctors"),
        ("Newpark Medical and Dental Clinic", "doctors"),
        ("Park Medical & Dental Centre", "clinic"),
        ("Ballinasloe Health Centre & Day Hospital", "clinic"),
        ("Ballineen/Enniskeane Primary Healthcare Centre", "clinic"),
        ("Achill Health Center", "clinic"),
        # "Laoghaire" has "hair" in it, and is no hairdresser's
        ("HSE Dún Laoghaire Health Centre", "clinic"),
        ("Dun Laoghaire Surgery", "clinic"),
    ):
        assert reads_as_gp(name, value), name
    for name in (
        "Rathcormac Dental Practice",
        "Lá Nua Psychiatric Day Hospital",
        "Ace Hair Clinic",
    ):
        assert not reads_as_gp(name, "doctors"), name
    # Rathcormac's closed in 2020 (echolive.ie/corknews/arid-41659907.html), and is on the map yet
    for name in ("Glenview Clinic", "Beaumont Private Clinic", "Rathcormac Clinic"):
        assert not reads_as_gp(name, "clinic"), name


def test_a_practice_with_a_second_speciality_stays():
    """Rathmines Clinic is a GP surgery with a physiotherapist, and was left out (#517)."""
    for name, value, speciality in (
        ("Rathmines Clinic", "doctors", "general;physiotherapy"),
        ("The Ashe Street Clinic", "doctors", "general;dermatology"),
        ("Kilmoganny Health Centre", "clinic", "general;physiotherapy;occupational;dietician"),
        ("Tallow Family and Women’s Clinic", "clinic", "general;vaccination;gynaecology"),
    ):
        assert reads_as_gp(name, value, speciality), name
    # The HSE lists nine services at this one, and no GP
    assert not reads_as_gp("Portmarnock Primary Care Centre", "clinic", "general;physiotherapy")
    assert not reads_as_gp("Cork Skin Rooms", "doctors", "dermatology")


def test_other_specialists_mapped_as_doctors_are_not_practices():
    """An orthodontist, a cardiologist and a resort's first aid post were each somebody's
    nearest GP (#517)."""
    for name, value, speciality in (
        ("Castle Orthodontics", "doctors", None),
        ("The Heart Clinic", "doctors", "cardiology"),
        ("First Aid Centre", "doctors", None),
        ("Affidea", "doctors", None),
        ("Mná Women's Health Clinic", "doctors", "gynaecology"),
        ("Community Mental Health Centre (CMHC)", "clinic", None),
        ("GP Afterhours", "doctors", None),
    ):
        assert not reads_as_gp(name, value, speciality), name
    assert reads_as_gp("Crescent Court Medical Practice", "doctors", "paediatrics;gynaecology")


def test_a_dialysis_unit_and_a_foot_clinic_are_not_practices():
    """The dialysis unit in Drogheda's retail park is on the map twice, and was the nearest
    GP of 14 small areas (#543)."""
    for name, speciality in (
        ("Beacon Renal Dialysis", "nephrology"),
        ("Excellent Urgent Care", None),
        ("Foot Clinic", None),
        ("Happy Feet", "paediatrics"),
        ("Kieran O’Malley Consultant", None),
        ("Nowrot Orthosurgery", None),
        ("Occupational Health", None),
        ("Sports Injury Surgery", "surgery"),
        ("Women's Health West", None),
        ("Womens Health Clinic", None),
    ):
        assert not reads_as_gp(name, "doctors", speciality), name
    for name in (
        "Leopardstown Women's Medical Clinic", "Newbridge Medical & Dental",
        "Ballinamore Community Nursing Unit & Primary Care Centre",
        "Ballyfermot & Palmerstown Primary Care and Mental Health Centre", "Footbridge Surgery",
    ):  # fmt: skip
        assert reads_as_gp(name, "doctors"), name


def test_a_walk_in_service_and_a_consultant_are_not_practices():
    """Doctor 365, a walk-in and online service, was the nearest GP of 176 areas, 101 of them
    around Clonmel. Dooctor.ie says "you dont have to register with us to be seen", and the
    universities' services see their students only (#543)."""
    for name, speciality in (
        ("Doctor 365", "general"),
        ("Doctor 365.ie", None),
        ("Doctor365 Waterford", None),
        ("Dooctor.Ie", "general"),
        ("Walk In GP", "general"),
        ("Waterford Walk-In Clinic", None),
        ("Student Medical Centre", None),
        ("College Health Centre", None),
        ("Dr. Niamh Lynch", "paediatrics"),
        ("Dr John McCormack", None),
        ("Honan & Associates", None),
    ):
        assert not reads_as_gp(name, "doctors", speciality), name
    for name in (
        "Walkinstown Medical Centre", "Doctor Brennan", "Roc Doc", "Dr. Bernie Lynch",
        "Walk-in Medical Centre",
    ):  # fmt: skip
        assert reads_as_gp(name, "doctors"), name


def test_a_practice_that_has_closed_goes_by_its_id_on_the_map(monkeypatch):
    """Newmarket-on-Fergus's surgery has no name, and was 173 m from people whose GP is in
    another village now (#517)."""
    points = pl.DataFrame({
        "osm_type": ["n", "n", "w"], "osm_id": [287457624, 287457625, 287457624],
        "name": [None, None, None], "value": ["doctors"] * 3,
        "healthcare:speciality": [None, None, None], "lsoa21cd": ["I01000953"] * 3,
        "x": [0.0] * 3, "y": [0.0] * 3,
    }, schema_overrides={"name": pl.Utf8, "healthcare:speciality": pl.Utf8})  # fmt: skip
    monkeypatch.setattr(health, "_osm_points", lambda *_: points)
    kept = health._osm_gp_practices(("I",))
    assert kept["practice_code"].to_list() == ["osm:n287457625", "osm:w287457624"]
