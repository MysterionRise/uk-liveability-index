"""Overture's pub categories hold an accountants' office and a taxi firm (#559)."""

from datetime import date
from types import SimpleNamespace

import polars as pl

from lix_pipeline.indicators.pubs import CHARACTER_TAGS, build_pubs

OSM = ["The Florist Arms", "Restyle Travel"]
OVERTURE = [
    "Gahan Accountants", "Wylde Green Taxis", "SPAR Euro Garage", "Post Office-Pwll",
    "McSorley's of Ranelagh", "The Old Post Office", "The Butchers Arms", "Hair of the Dog",
    "The Taxis Rest", "The Spare Room",
]  # fmt: skip
INSPECTED = "The Taxis Rest"


def places(names: list[str], north: float) -> dict:
    """Pubs in a row, 1 km apart."""
    return {
        "name": names, "x": [1000.0 * i for i in range(len(names))], "y": [north] * len(names),
        "lon": [0.0] * len(names), "lat": [53.0] * len(names),
    }  # fmt: skip


def built() -> pl.DataFrame:
    text = dict.fromkeys(CHARACTER_TAGS, pl.Utf8)
    overture = pl.DataFrame(places(OVERTURE, 50_000.0)).with_columns(
        pl.col("name").alias("id"), pl.lit(0.92).alias("confidence")
    )
    tables = {
        "osm_pois": pl.DataFrame({
            "osm_type": ["node"] * 2, "osm_id": [1, 2], "value": ["pub"] * 2,
            "fhrs_id": [None] * 2, **places(OSM, 0.0), **{t: [None] * 2 for t in text},
        }, schema_overrides={"fhrs_id": pl.Utf8, **text}),
        "overture_pubs": overture,
        "fsa_fhrs": overture.filter(pl.col("name") == INSPECTED).select(
            pl.lit(9).alias("fhrs_id"), "name", "x", "y", pl.lit(5, pl.Int8).alias("rating"),
            pl.lit("5").alias("rating_status"), pl.lit(date(2026, 1, 1)).alias("rating_date"),
            pl.lit(7843).alias("business_type_id"),
        ),
    }  # fmt: skip
    return build_pubs(SimpleNamespace(staged=tables.__getitem__), as_of=date(2026, 12, 1))


def test_an_accountants_office_is_not_a_pub():
    names = set(built()["name"])
    assert names.isdisjoint(OVERTURE[:4])
    # A pub's name may hold a trade, an inspected pub stays, and so does a mapped one
    assert names == {*OSM, *OVERTURE[4:]}


def test_the_build_report_warns_of_a_pub_with_another_trades_name():
    from lix_pipeline.qa.report import trade_name_warnings

    pois = pl.DataFrame({
        "category": ["pub", "pub", "pub", "pharmacy"],
        "name": ["Gahan Accountants", "The Taxis Rest", None, "Travel Clinic"],
        "source": [
            "Overture Maps", "Overture Maps + Food Standards Agency", "OpenStreetMap", "NHS",
        ],
    })  # fmt: skip
    said = "another trade's name on 1 of the pubs: Gahan Accountants"
    assert trade_name_warnings(pois) == [said]
    assert trade_name_warnings(pois.slice(1)) == []
