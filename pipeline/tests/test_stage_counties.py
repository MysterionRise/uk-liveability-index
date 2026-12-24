"""Each British small area's ceremonial county (#233): the county its centre lies in,
under the name people say."""

import geopandas as gpd
import polars as pl
from shapely.geometry import box

from lix_pipeline.stage.counties import area_counties, settle_slivers


def _counties() -> gpd.GeoDataFrame:
    # Three counties in a row, the borders at x = 100 and x = 200
    return gpd.GeoDataFrame(
        {"Name": ["Durham", "North Yorkshire", "Tyne & Wear"]},
        geometry=[box(0, 0, 100, 100), box(100, 0, 200, 100), box(200, 0, 300, 100)],
        crs=27700,
    )


def _areas(rows: list[tuple[str, float, float]]) -> pl.DataFrame:
    return pl.DataFrame(rows, schema=["lsoa21cd", "x", "y"], orient="row")


def test_a_small_area_takes_the_county_its_centre_lies_in():
    # One council the border divides, as the Tees divides Stockton-on-Tees: its areas go
    # each to their own county (a first version gave the whole council the county of two
    # thirds of its residents, and Yarm was in County Durham)
    out = area_counties(
        _areas([("E01000001", 40.0, 50.0), ("E01000002", 60.0, 50.0), ("E01000003", 150.0, 50.0)]),
        _counties(),
    )
    assert out.rows() == [
        ("E01000001", "County Durham"),
        ("E01000002", "County Durham"),
        ("E01000003", "North Yorkshire"),
    ]


def test_the_layers_names_become_the_ones_people_say():
    counties = gpd.GeoDataFrame(
        {"Name": ["City and County of the City of London", "Tyne & Wear", "Clackmannan"]},
        geometry=[box(0, 0, 10, 10), box(10, 0, 20, 10), box(20, 0, 30, 10)],
        crs=27700,
    )
    out = area_counties(
        _areas([("E01000001", 5.0, 5.0), ("E01000002", 15.0, 5.0), ("S01000001", 25.0, 5.0)]),
        counties,
    )
    assert out["county"].to_list() == ["Greater London", "Tyne and Wear", "Clackmannanshire"]


def test_a_centre_just_offshore_takes_the_nearest_county():
    out = area_counties(
        _areas([("E01000001", -5.0, 50.0), ("E01000002", 305.0, 50.0)]), _counties()
    )
    assert out["county"].to_list() == ["County Durham", "Tyne and Wear"]


def test_a_centre_on_a_border_gets_one_county():
    out = area_counties(_areas([("E01000001", 100.0, 50.0)]), _counties())
    assert out.height == 1


def test_a_sliver_of_a_council_takes_the_county_of_the_rest():
    """One small area of North Somerset lay in Bristol and made the council the best one
    "in Bristol"; the part of Highland that is Nairnshire is a real one (#467)."""
    counties = pl.DataFrame(
        {
            "lsoa21cd": ["E01000001", "E01000002", "E01000003", "S01000001", "S01000002"],
            "county": ["Bristol", "Somerset", "Bristol", "Nairnshire", "Inverness-shire"],
        }
    )
    geo = counties.select("lsoa21cd").with_columns(
        lad_cd=pl.Series(["E06000024", "E06000024", "E06000023", "S12000017", "S12000017"]),
        population=pl.Series([1_000, 99_000, 1_500, 5_000, 95_000]),
    )
    assert settle_slivers(counties, geo)["county"].to_list() == [
        "Somerset", "Somerset", "Bristol", "Nairnshire", "Inverness-shire",
    ]  # fmt: skip


def test_the_staged_table_holds_no_sliver(tmp_path, monkeypatch):
    """The stage itself settles them, 1 of 100 homes east of the border at x = 100 (#467)."""
    import pyogrio

    from lix_pipeline.stage import counties as stage

    (tmp_path / "staged").mkdir()
    pl.DataFrame({
        "lsoa21cd": ["E01000001", "E01000002"],
        "lad_cd": ["E06000024"] * 2, "lad_nm": ["North Somerset"] * 2,
        "population": [99_000, 1_000], "pwc_x": [50.0, 101.0], "pwc_y": [50.0, 50.0],
    }).write_parquet(tmp_path / "staged" / "geo_lsoa.parquet")  # fmt: skip
    monkeypatch.setattr(stage, "data_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(stage, "active_nations", lambda: ("E",))
    monkeypatch.setattr(pyogrio, "read_dataframe", lambda *a, **kw: _counties())
    out = stage.stage_area_counties().collect()
    assert out["county"].to_list() == ["County Durham", "County Durham"]
