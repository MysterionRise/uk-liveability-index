"""A pub without a recent hygiene result is unknown, not badly run (#570)."""

from datetime import date
from types import SimpleNamespace

import polars as pl
import pytest

from lix_pipeline.geo.access import poi_access
from lix_pipeline.indicators import pubs as pubs_mod
from lix_pipeline.qa.validate import indicator_coverage_problems

TODAY = date(2026, 12, 24)
RECENT, OLD = date(2023, 7, 17), date(2018, 2, 9)
# Town → its pubs' hygiene results (None: no record), each town 100 km from the next
TOWNS = {
    "Lerwick": [("Exempt", RECENT), ("Awaiting Inspection", None), None],
    "Stranraer": [("Pass", OLD), ("Pass", OLD), ("Improvement Required", date(2026, 5, 13)), None],
    "Failed": [("Improvement Required", date(2026, 5, 13))],
    "Unlisted": [None, None],
    "Mixed": [("Pass", RECENT), ("Pass", OLD)],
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


def test_an_exempt_pub_has_passed_and_an_old_pass_says_nothing(ctx):
    """Food Standards Scotland: inspected, and "met the pass criteria"."""
    pubs = pubs_mod.build_pubs(ctx)
    said = {t: pubs.filter(pl.col("name").str.starts_with(t))["well_run"].to_list() for t in TOWNS}
    assert said["Lerwick"] == [True, None, None]
    assert said["Stranraer"] == [None, None, False, None]
    # The other nations' Exempt is a business that is not rated, and has no date
    assert said["England"] == [None, None]


def test_a_town_whose_pubs_have_no_recent_result_is_blank(ctx):
    """Stranraer had 14 pubs within a walk and 0 for well-run pubs, a "weaker spot"."""
    found = dict(pubs_mod.well_run_pub_access(ctx, radius_m=1200, cap=3).iter_rows())
    assert found["Lerwick"] > 0.2 and found["Mixed"] > 0.2
    assert found["Stranraer"] is None and found["England"] is None
    # A pub that has failed, one that no scheme lists, and no pub at all are a 0
    assert found["Failed"] == found["Unlisted"] == found["Dry"] == 0


@pytest.mark.parametrize(
    ("nation", "blank", "accepted"),
    [("S", 8, True), ("S", 15, False), ("N", 11, True), ("E", 4, True), ("E", 8, False)],
)
def test_the_validator_knows_how_many_blanks_to_expect(nation, blank, accepted):
    """Scotland has 8% of them, and Belfast, all of Northern Ireland in the demo, 11%."""
    features = pl.DataFrame({
        "nation": [nation] * 100, "n__well_run_pubs": [None] * blank + [50.0] * (100 - blank),
        "q__well_run_pubs": ["missing"] * blank + ["ok"] * (100 - blank),
    })  # fmt: skip
    problems = indicator_coverage_problems(
        features, ["well_run_pubs"], {"well_run_pubs": [nation]}, [nation]
    )
    assert (problems == []) is accepted
