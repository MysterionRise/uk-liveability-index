"""Tests for the flood concept table: the English join and the Welsh estimate from NRW areas."""

from pathlib import Path

import geopandas as gpd
import polars as pl
import pytest
from shapely.geometry import box

from lix_pipeline.stage.environment import stage_flood


@pytest.fixture
def data(tmp_path: Path, monkeypatch) -> Path:
    """England and Wales active; a staged NSPL, VOA stock and English flood tables."""
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIX_NATIONS", "E,W")
    staged = tmp_path / "staged"
    staged.mkdir()
    # Two Welsh postcodes in W01000001: one inside a surface-water area, one outside
    pl.DataFrame(
        {
            "postcode": ["AB1 2CD", "CF10 1AA", "CF10 1AB"],
            "postcode_norm": ["AB12CD", "CF101AA", "CF101AB"],
            "east1m": [530000, 318000, 318500],
            "north1m": [180000, 176000, 176500],
            "lsoa21cd": ["E01000001", "W01000001", "W01000001"],
            "ctry_cd": ["E92000001", "W92000004", "W92000004"],
            "usrtypind": ["0", "0", "0"],
            "live": [True, True, True],
        }
    ).write_parquet(staged / "nspl.parquet")
    pl.DataFrame({"lsoa21cd": ["E01000001", "W01000001"], "dwellings": [100, 40]}).write_parquet(
        staged / "voa_ctsop.parquet"
    )
    # Two Welsh property points: one inside the surface-water area below, one outside
    pl.DataFrame(
        {
            "uprn": [1, 2, 3],
            "x": [530000, 318000, 318500],
            "y": [180000, 176000, 176500],
            "lsoa21cd": ["E01000001", "W01000001", "W01000001"],
        }
    ).write_parquet(staged / "os_open_uprn.parquet")
    pl.DataFrame(
        {
            # The English file also lists a Welsh LSOA through a postcode straddling the border
            "lsoa21cd": ["E01000001", "W01000001"],
            "res_high": [5, 1],
            "res_medium": [3, 0],
            "res_low": [2, 0],
            "res_verylow": [0, 0],
        }
    ).write_parquet(staged / "ea_flood_postcodes.parquet")
    pl.DataFrame(
        {
            "lsoa21cd": ["E01000001"],
            "any_high": [12],
            "any_medium": [8],
            "any_low": [4],
            "share_groundwater": [0.0],
        }
    ).write_parquet(staged / "ea_flood_all_postcodes.parquet")
    # NRW layers: rivers and sea cover nothing; surface water covers CF10 1AA at high risk
    far_away = ("Low", box(0, 0, 1, 1))
    for slug, (risk, poly) in {
        "nrw_fraw_rivers": far_away,
        "nrw_fraw_sea": far_away,
        "nrw_fraw_surface_water": ("High", box(317900, 175900, 318100, 176100)),
    }.items():
        gdf = gpd.GeoDataFrame({"risk": [risk]}, geometry=[poly], crs=27700)
        out = tmp_path / "raw" / slug / f"{slug}.gpkg"
        out.parent.mkdir(parents=True)
        gdf.to_file(out, driver="GPKG")
    return tmp_path


def test_homes_at_risk_from_rivers_are_among_those_at_risk_from_any_source():
    """East Lindsey 005D: 100% from rivers and the sea alone, 9.8% from any source (#316)."""
    from lix_pipeline.stage.environment import _part_of_any_source

    df = pl.DataFrame({
        "lsoa21cd": ["park", "town", "hill", "half"],
        "res_high": [900, 5, None, 9], "res_medium": [182, 3, None, 0],
        "any_high": [60, 12, 2, 4], "any_medium": [38, 8, 1, 8],
    })  # fmt: skip
    out = _part_of_any_source(df)
    assert out["res_high"].to_list() == [60, 5, 0, 4]
    assert out["res_medium"].to_list() == [38, 3, 0, 5]


def test_a_rounded_estimate_keeps_the_part_within_the_whole(monkeypatch):
    """Counted in bands, an area of Wales had 295 homes at risk from rivers and the sea and
    294 from any source."""
    from lix_core import codes
    from lix_pipeline.stage import environment

    wales = {"res_high": 35, "res_medium": 260, "any_high": 57, "any_medium": 237}
    rest = dict.fromkeys(set(environment.COUNT_COLUMNS) - set(wales), 0)
    frame = pl.DataFrame([{"lsoa21cd": "W01000654", **wales, **rest, "estimated": True}])
    monkeypatch.setattr(codes, "active_nations", lambda: ("W",))
    monkeypatch.setattr(environment, "_nrw_homes_at_risk", lambda: frame)
    row = stage_flood().collect().row(0, named=True)
    assert (row["res_high"], row["res_medium"]) == (35, 259)


def test_flood_unions_england_counts_and_estimates_wales(data):
    df = stage_flood().collect().sort("lsoa21cd")
    assert df["lsoa21cd"].to_list() == ["E01000001", "W01000001"]  # one row per LSOA
    england = df.row(0, named=True)
    assert england["lsoa21cd"] == "E01000001"
    assert (
        england["res_high"],
        england["res_medium"],
        england["any_high"],
        england["any_medium"],
    ) == (5, 3, 12, 8)
    assert england["estimated"] is False
    wales = df.row(1, named=True)
    # Half the LSOA's property points sit in the high surface-water area: 20 of 40 homes
    assert wales["lsoa21cd"] == "W01000001"
    assert (wales["res_high"], wales["res_medium"], wales["any_high"], wales["any_medium"]) == (
        0,
        0,
        20,
        0,
    )
    assert wales["estimated"] is True
