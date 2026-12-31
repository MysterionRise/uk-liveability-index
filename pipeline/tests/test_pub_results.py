"""A pub counts by its last hygiene result, however old, and an area says where its figure rests
on old ones (#570)."""

from datetime import date
from types import SimpleNamespace

import polars as pl
import pytest

from lix_pipeline.geo.access import poi_access
from lix_pipeline.indicators import pubs as pubs_mod

TODAY = date(2026, 12, 24)
RECENT, OLD = date(2023, 7, 17), date(2018, 2, 9)
# Town → its pubs' hygiene results (None: no record), each town 100 km from the next
TOWNS = {
    "Lerwick": [("Exempt", RECENT), ("Awaiting Inspection", None), None],
    "Stranraer": [("Pass", OLD), ("Pass", OLD), ("Improvement Required", date(2026, 5, 13)), None],
    "Failed": [("Improvement Required", date(2026, 5, 13))],
    "Unlisted": [None, None],
    "Mixed": [("Pass", RECENT), ("Pass", OLD)],
    "Mostly old": [("Pass", OLD), ("Pass", OLD), ("Pass", OLD), ("Pass", RECENT)],
    "Waiting": [("Awaiting Inspection", None), None],
    "Dry": [],
    "England": [("Exempt", None), ("AwaitingInspection", None)],
}


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    records = [
        (i + 1, town, f"{town} {n} Arms", 100_000.0 * t + 100 * n, result)
        for i, (t, town, n, result) in enumerate(
            (t, town, n, r) for t, (town, rs) in enumerate(TOWNS.items()) for n, r in enumerate(rs)
        )
    ]
    ids, _, names, xs, results = zip(*records)
    osm = pl.DataFrame({
        "osm_type": "node", "osm_id": ids, "name": names, "x": xs, "y": 0.0, "lon": 0.0,
        "lat": 55.0, "value": "pub",
        "fhrs_id": [str(i) if r else None for i, r in zip(ids, results)],
        **dict.fromkeys(pubs_mod.CHARACTER_TAGS, None),
    }, schema_overrides=dict.fromkeys(pubs_mod.CHARACTER_TAGS, pl.Utf8))  # fmt: skip
    fsa = pl.DataFrame([
        {"fhrs_id": i, "name": n, "x": x, "y": 0.0, "rating": None, "rating_status": r[0],
         "rating_date": r[1], "business_type_id": 7843}
        for i, n, x, r in zip(ids, names, xs, results) if r
    ], schema_overrides={"rating": pl.Int8, "rating_date": pl.Date})  # fmt: skip
    overture = pl.DataFrame(schema={
        "id": pl.Utf8, "name": pl.Utf8, "x": pl.Float64, "y": pl.Float64, "lon": pl.Float64,
        "lat": pl.Float64, "confidence": pl.Float64,
    })  # fmt: skip
    homes = pl.DataFrame({
        "lsoa21cd": list(TOWNS), "east1m": [100_000.0 * t for t in range(len(TOWNS))],
        "north1m": 100.0,
    })  # fmt: skip
    tables = {"osm_pois": osm, "fsa_fhrs": fsa, "overture_pubs": overture}
    build = pubs_mod.build_pubs
    monkeypatch.setattr(pubs_mod, "build_pubs", lambda ctx: build(ctx, as_of=TODAY))
    return SimpleNamespace(
        staged=tables.__getitem__, access=lambda pois, **k: poi_access(homes, pois, **k)
    )


def test_a_pub_counts_by_its_last_result(ctx):
    """Food Standards Scotland on "Exempt": inspected, and "met the pass criteria"."""
    pubs = pubs_mod.build_pubs(ctx)
    said = {t: pubs.filter(pl.col("name").str.starts_with(f"{t} "))["well_run"].to_list()
            for t in TOWNS}  # fmt: skip
    assert said["Lerwick"] == [True, None, None]
    assert said["Stranraer"] == [True, True, False, None]
    # The other nations' Exempt is a business that is not rated, and has no date
    assert said["England"] == [None, None]


def test_every_area_has_a_figure_by_the_same_rule(ctx):
    """Stranraer had 14 pubs within a walk and 0 for well-run pubs, a "weaker spot". A blank
    there made its theme better than any pub could have."""
    rows = pubs_mod.well_run_pub_access(ctx, radius_m=1200, cap=3).iter_rows()
    found = {town: (value, quality) for town, value, quality in rows}
    value = {town: v for town, (v, _) in found.items()}
    assert value["Lerwick"] > 0.2 and None not in value.values()
    # An old pass weighs what a new one does
    assert value["Stranraer"] == pytest.approx(value["Mixed"], rel=0.05)
    # A pub that failed, one that waits for its first result or that no scheme lists: none counts
    assert {value[t] for t in ("Failed", "Waiting", "Unlisted", "Dry", "England")} == {0}
    # An estimate where more than half of the figure rests on old results
    estimates = {town for town, (_, quality) in found.items() if quality == "imputed"}
    assert estimates == {"Stranraer", "Mostly old"}
