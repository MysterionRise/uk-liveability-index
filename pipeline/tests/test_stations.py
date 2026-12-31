"""The nearest station is one with trains every day, not a steam railway's (#569)."""

import polars as pl
import pytest

from lix_pipeline.stage import transport

COLUMNS = "ATCOCode,CommonName,LocalityName,StopType,Easting,Northing,CreationDateTime,Status"
OLD = "2006-09-08T00:00:00"
# Real places; ORR counts passengers at Taunton and Wareham
STOPS = [
    ("9100TAUNTON", "Taunton Rail Station", "RLY", 322750, 125400, OLD),
    ("3600TAUNTON1", "Taunton Rail Station", "RSE", 322790, 125450, "2026-12-23T14:12:48.8965925Z"),
    ("9400ZZWSMIN", "Minehead (West Somerset Railway)", "MET", 297500, 146300, OLD),
    ("3600ZZWSMIN0", "Minehead (West Somerset Railway)", "TMU", 297520, 146310, OLD),
    ("9100BSPSLYD", "Bishop's Lydeard Rail Station", "RLY", 316400, 129000, "2007-03-05T00:00:00"),
    ("3600BSPSLYD0", "Bishop's Lydeard Rail Station", "RSE", 316410, 129010, OLD),
    ("9100WAREHAM", "Wareham (Dorset) Rail Station", "RLY", 392000, 88200, OLD),
    ("9400ZZSRCCS", "Corfe Castle (Swanage Railway)", "MET", 396200, 82100, OLD),
    ("9100SWNACFC", "Corfe Castle", "RLY", 396210, 82110, "2025-09-11T00:00:00"),
]


@pytest.fixture
def stations(tmp_path, monkeypatch):
    """The stops the stager keeps of STOPS and more."""
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    (tmp_path / "staged").mkdir()
    (tmp_path / "raw" / "naptan").mkdir(parents=True)
    pl.DataFrame({
        "station": ["Taunton", "Wareham (Dorset)"], "x": [322800.0, 391900.0],
        "y": [125500.0, 88200.0], "entries_exits": [1_600_000.0, 300_000.0],
    }).write_parquet(tmp_path / "staged" / "orr_stations.parquet")  # fmt: skip

    def kept(*more, stops=STOPS) -> list[str]:
        rows = [f"{c},{n},Town,{t},{x},{y},{d},active" for c, n, t, x, y, d in [*stops, *more]]
        path = tmp_path / "raw" / "naptan" / "naptan.csv"
        path.write_text("\n".join([COLUMNS, *rows]) + "\n")
        return transport.stage_naptan().collect()["atco_code"].to_list()

    return kept


def test_a_steam_railway_is_no_station(stations):
    """Minehead's nearest station was "530 m" away, on the West Somerset Railway."""
    assert stations() == ["9100TAUNTON", "3600TAUNTON1", "9100WAREHAM"]


def test_metros_trams_and_blackpools_tramway_are_stations(stations, caplog):
    daily = [
        ("9400ZZLUACT", "Acton Town Underground Station", "MET", 519400, 179600, OLD),
        ("9400ZZBPNPR", "North Pier (Blackpool Tramway)", "PLT", 330500, 436300, OLD),
        ("1800ZZMAALT1", "Altrincham (Manchester Metrolink)", "TMU", 377000, 387900, OLD),
        ("1800ZAMAWIT1", "Withington (Manchester Metrolink)", "TMU", 383300, 392500, OLD),
    ]
    assert stations(*daily)[3:] == [code for code, *_ in daily]
    assert "neither in" not in caplog.text


def test_a_station_without_passengers_is_left_out_unless_it_is_new(stations):
    """ORR's figures end in March and come out in December: Cambridge South was not in them
    half a year after its first train. A halt whose trains have gone never will be."""
    new = [
        (
            "9100CAMBSTH",
            "Cambridge South Rail Station",
            "RLY",
            546200,
            254900,
            "2026-03-23T10:00:00",
        ),
        ("0500CAMBSTH0", "Cambridge South Station", "RSE", 546230, 254950, OLD),
    ]
    closed = [
        ("9100STNLWAT", "Stanlow & Thornton Rail Station", "RLY", 344000, 376000, OLD),
        # Its council has exported the list again
        ("0610STNLWAT0", "Stanlow & Thornton", "RSE", 344010, 376000, "2026-12-23T14:00:27Z"),
    ]
    # A mistyped year is on a real bus stop, and made every station old
    bus = ("2800S27013A", "Clatterbridge Hospital", "BCT", 332000, 382000, "2106-02-07T00:00:00")
    assert stations(*new, *closed, bus)[3:] == ["9100CAMBSTH", "0500CAMBSTH0", "2800S27013A"]


def test_a_station_dated_in_the_future_does_not_age_the_new_ones(stations, tmp_path):
    """The file has a bus stop of the year 2106. On a station it made every other one old."""
    (tmp_path / "raw" / "naptan" / ".meta.json").write_text(
        '{"downloaded_at": "2026-12-24T11:19:05+00:00"}'
    )
    south = ("9100CAMBSTH", "Cambridge South Rail Station", "RLY", 546200, 254900, "2026-03-23")
    typo = ("9100TAUNTN2", "Taunton Rail Station", "RLY", 322750, 125400, "2106-02-07")
    halt = ("9100STNLWAT", "Stanlow & Thornton Rail Station", "RLY", 344000, 376000, "2106-02-07")
    assert stations(south, typo, halt)[3:] == ["9100CAMBSTH", "9100TAUNTN2"]


def test_a_line_that_nobody_has_judged_counts_and_is_named(stations, caplog):
    tram = ("9400ZZCOPOO", "Pool Meadow (Coventry Very Light Rail)", "MET", 433600, 279200, OLD)
    assert "9400ZZCOPOO" in stations(tram)
    assert "CO (Pool Meadow (Coventry Very Light Rail))" in caplog.text
    assert not transport.TOURIST_LINES & transport.DAILY_LINES
