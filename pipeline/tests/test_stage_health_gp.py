"""Which OpenStreetMap doctors and clinics read as GP practices (Ireland, #144)."""

import polars as pl
import pytest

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


def reads_as_gp(name: str, value: str) -> bool:
    row = pl.DataFrame({"name": [name], "value": [value]})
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
    for name in ("Roc Doc", "Gpdoc", "HelloDoc", "East Doctors", "Doctor 365"):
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
        ("Rathcormac Clinic", "clinic"),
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
    for name in ("Glenview Clinic", "Beaumont Private Clinic"):
        assert not reads_as_gp(name, "clinic"), name
