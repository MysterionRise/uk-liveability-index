"""CQC's list of locations, and the rows of it without coordinates."""

from types import SimpleNamespace

import polars as pl
import pytest

from lix_pipeline.indicators.health import care_homes
from lix_pipeline.stage import health

# A care home with coordinates, one with a postcode only, one with neither known, a practice
ROWS = {
    "Location ID": ["1-1", "1-2", "1-3", "1-4"],
    "Location Name": ["The Limes", "Bowburn Manor", "New Build", "High Street Surgery"],
    "Location ODS Code": [None, None, None, "A81001"],
    "Location Primary Inspection Category": ["Residential social care"] * 3 + ["GP Practices"],
    "Care home?": ["Y"] * 3 + ["N"],
    "Care homes beds": ["40", "73", "20", None],
    "Location Latest Overall Rating": ["Good"] * 4,
    "Publication Date": ["2026-05-01"] * 4,
    "Location Postal Code": ["SW1A 1AA", "ec1a1bb", "ZZ1 1ZZ", "SW1A 1AA"],
    "Location Latitude": ["51.501", None, None, "51.501"],
    "Location Longitude": ["-0.141", None, None, "-0.141"],
    "Dormant (Y/N)": ["N"] * 4,
}


@pytest.fixture
def cqc(tmp_path, monkeypatch) -> pl.DataFrame:
    import fastexcel

    sheet = SimpleNamespace(to_polars=lambda: pl.DataFrame(ROWS))
    book = SimpleNamespace(load_sheet_by_name=lambda *a, **k: sheet)
    monkeypatch.setattr(fastexcel, "read_excel", lambda path: book)
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    (tmp_path / "staged").mkdir()
    pl.DataFrame({
        "postcode_norm": ["SW1A1AA", "EC1A1BB"],
        "east1m": [529090, 532000],
        "north1m": [179645, 181500],
        "lsoa21cd": ["E01000001", "E01000002"],
        "live": [True, True],
    }).write_parquet(tmp_path / "staged" / "nspl.parquet")  # fmt: skip
    return health.stage_cqc_locations().collect()


def test_a_location_without_coordinates_is_placed_by_its_postcode(cqc):
    """Such a row stood at infinity (Bowburn Manor, 73 beds, on 24 December 2026)."""
    assert cqc["location_id"].to_list() == ["1-1", "1-2", "1-3", "1-4"]
    assert cqc["x"].to_list()[1:3] == [532000, None]
    assert cqc["y"].to_list()[1:3] == [181500, None]
    # CQC's own coordinates are kept where it gives them
    assert cqc["x"][0] == pytest.approx(529090, abs=100) and cqc["x"][0] != 529090


def test_a_good_care_home_without_coordinates_does_not_stop_the_build(cqc):
    from lix_pipeline.geo.access import poi_access

    origins = pl.DataFrame({"lsoa21cd": ["E01000002"], "east1m": [532000], "north1m": [181500]})
    ctx = SimpleNamespace(
        staged=lambda slug: cqc, access=lambda pois, **k: poi_access(origins, pois, **k)
    )
    out = care_homes(ctx, radius_m=2000, cap=1)
    assert out["value"].to_list() == [pytest.approx(1.0)]
