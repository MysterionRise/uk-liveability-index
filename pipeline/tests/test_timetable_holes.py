"""Buses that the timetable files lack are not counted as no buses (#540)."""

import json
from types import SimpleNamespace

import polars as pl
import pytest

from lix_pipeline.geo.access import poi_access
from lix_pipeline.indicators.amenities import service_mix
from lix_pipeline.indicators.transport import bus_frequency
from lix_pipeline.qa import report

# Three councils 100 km and more apart, one area each: Shetland's buses are in no file, Leeds
# has them, and the few stops of the Isles of Scilly say nothing about a file
AREAS = {
    "S01000001": ("S12000027", "Shetland Islands", 440_000.0, 1_140_000.0),
    "E01000001": ("E08000035", "Leeds", 430_000.0, 433_000.0),
    "E01000002": ("E06000053", "Isles of Scilly", 90_000.0, 10_000.0),
}
GEO = pl.DataFrame(
    [(code, *area) for code, area in AREAS.items()],
    schema=["lsoa21cd", "lad_cd", "lad_nm", "pwc_x", "pwc_y"],
    orient="row",
)
HOMES = GEO.select(
    "lsoa21cd",
    pl.col("pwc_x").cast(pl.Int64).alias("east1m"),
    pl.col("pwc_y").cast(pl.Int64).alias("north1m"),
)


def naptan(**stops: int) -> pl.DataFrame:
    """So many bus stops of each place, all within 200 m of its council's homes."""
    at = {"Lerwick": "S01000001", "Headingley": "E01000001", "Otley": "E01000001",
          "St Marys": "E01000002"}  # fmt: skip
    rows = [
        (f"{place}{i}", place, "bus", AREAS[at[place]][2] + i, AREAS[at[place]][3])
        for place, n in stops.items()
        for i in range(n)
    ]
    # And one of a nation that is not built, far from every area
    rows.append(("far0", "Brighton", "bus", 530_000.0, 104_000.0))
    return pl.DataFrame(rows, schema=["atco_code", "locality", "mode", "x", "y"], orient="row")


def served(stops: pl.DataFrame, *ids: str, per_hour: float = 4.0) -> pl.DataFrame:
    return stops.filter(pl.col("atco_code").is_in(ids)).select(
        pl.col("atco_code").alias("stop_id"), "x", "y", pl.lit(per_hour).alias("per_hour")
    )


@pytest.fixture
def tables() -> dict[str, pl.DataFrame]:
    stops = naptan(Lerwick=150, Headingley=150, Otley=40, **{"St Marys": 20})
    return {
        "geo_lsoa": GEO,
        "naptan": stops,
        "bods_gtfs": served(stops, *(f"Headingley{i}" for i in range(150))),
        "bus_lines": pl.DataFrame(
            [
                ("Bee Network", "36", 4, 126, "bods_gtfs"),
                ("Borders Buses", "60", 0, 26, "bods_gtfs"),
                ("Borders Buses", "60", 0, 26, "bods_gtfs_scotland"),
                ("Replacement Service", "W2", 0, 180, "bods_gtfs"),
                ("First Leeds", "1", 210, 190, "bods_gtfs"),
                ("Market Bus", "9", 0, 4, "bods_gtfs"),
            ],
            schema=["company", "line", "tuesday_trips", "saturday_trips", "feed"],
            orient="row",
        ),
    }


def context(tables) -> SimpleNamespace:
    return SimpleNamespace(
        geo=GEO,
        origins=HOMES,
        staged=tables.__getitem__,
        access=lambda pois, **k: poi_access(HOMES, pois, **k),
    )


def test_a_council_without_a_timetable_has_no_figure(tables):
    """23 of Shetland's 31 areas read 0 buses an hour, and 19 buses a day call at the
    hospital in Lerwick."""
    out = {code: (value, quality) for code, value, quality in
           bus_frequency(context(tables), radius_m=400).select(
               "lsoa21cd", "value", "quality").iter_rows()}  # fmt: skip
    assert out["S01000001"] == (None, "not_available")
    assert out["E01000001"] == (4.0, "ok")
    # No bus calls at any of the 20 stops here, and 20 stops do not show that a file lacks them
    assert out["E01000002"] == (0.0, "ok")


def test_one_stop_in_ten_with_a_bus_is_a_timetable(tables):
    ids = [f"Lerwick{i}" for i in range(15)]
    tables["bods_gtfs"] = served(tables["naptan"], *ids, per_hour=2.0)
    out = bus_frequency(context(tables), radius_m=400).filter(pl.col("lsoa21cd") == "S01000001")
    assert out.select("value", "quality").rows() == [(2.0, "ok")]


def test_services_nearby_are_measured_without_the_buses_nobody_lists(tables):
    """Shetland's homes were said to have no frequent transport; they are measured over the
    other types, as Ireland's are without its schools."""
    tables["ods_gp"] = GEO.select(pl.col("pwc_x").alias("x"), pl.col("pwc_y").alias("y"))
    services = [
        {"name": "GP", "slug": "ods_gp"},
        {
            "name": "transport",
            "timetabled": True,
            "any": [{"slug": "bods_gtfs", "column": "per_hour", "min": 2}],
        },
    ]
    # Most areas of each nation are near a frequent stop: the type is measured there
    more = pl.DataFrame({"stop_id": ["a", "b"], "x": [450_000.0, 96_000.0],
                         "y": [1_140_000.0, 10_000.0], "per_hour": [4.0, 4.0]})  # fmt: skip
    tables["bods_gtfs"] = pl.concat([tables["bods_gtfs"], more], how="diagonal")
    out = service_mix(context(tables), radius_m=1200, services=services)
    assert dict(out.iter_rows()) == {
        "S01000001": pytest.approx(100.0),
        "E01000001": pytest.approx(100.0),
        "E01000002": pytest.approx(50.0),
    }


@pytest.fixture
def staged(tables, tmp_path, monkeypatch):
    for name, table in tables.items():
        table.write_parquet(tmp_path / f"{name}.parquet")
    monkeypatch.setattr(report, "data_dir", lambda name: tmp_path)
    return tmp_path


def test_the_report_names_the_councils_places_and_lines(staged):
    section, problems = report.timetable_holes()
    assert "| Shetland Islands | 150 | 0.0 |" in section
    assert "| Otley | Leeds | 40 | 0.0 |" in section
    assert "| Bee Network 36 | 4 | 126 | bods_gtfs |" in section
    # Trains' replacement buses run at weekends, and a line of two files is one line
    assert "W2" not in section and section.count("Borders Buses 60") == 1
    assert "First Leeds" not in section and "Market Bus" not in section
    assert problems == [
        "no buses in the timetable files for Shetland Islands: left blank",
        "hardly a stop has a bus in Otley: is an operator missing from the timetable file?",
        "next to no weekday trips but many on Saturday for Bee Network 36, Borders Buses 60: "
        "a hole in the file?",
    ]


def test_a_report_without_the_table_of_lines_says_that_it_did_not_look(staged):
    (staged / "bus_lines.parquet").unlink()
    section, problems = report.timetable_holes()
    assert "Not checked: bus_lines not staged." in section and problems == []


def test_the_build_report_holds_the_holes(staged, monkeypatch):
    bus = SimpleNamespace(id="bus_frequency", role="scored", theme="transport", builder="")
    catalogue = SimpleNamespace(indicators=[bus], themes={}, scored=lambda: [bus])
    monkeypatch.setattr(report, "load_indicators", lambda: catalogue)
    (staged / "manifest.json").write_text(json.dumps({}))
    n = 100
    pl.DataFrame({
        "lsoa21cd": [f"E{i:08}" for i in range(n)], "nation": ["E"] * n,
        "raw__bus_frequency": [float(i) for i in range(n)],
        "n__bus_frequency": [float(i) for i in range(n)], "q__bus_frequency": ["ok"] * n,
        **dict.fromkeys(["lsoa21nm", "msoa_name", "rgn_nm", "ruc21nm"], "a"),
        **dict.fromkeys(["overall", "overall_pct"], 50.0),
    }).write_parquet(staged / "lsoa_features.parquet")  # fmt: skip
    text, problems = report.build_report()
    assert "\n## Holes in the bus timetables\n" in text and "\n## Stale sources\n" in text
    assert "no buses in the timetable files for Shetland Islands: left blank" in problems


def test_a_lines_trips_are_counted_on_a_tuesday_and_a_saturday(tmp_path, monkeypatch):
    from lix_pipeline.stage.transport import stage_bus_lines

    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    root = tmp_path / "raw" / "bods_gtfs"
    root.mkdir(parents=True)
    days = "monday,tuesday,wednesday,thursday,friday,saturday,sunday"
    for name, rows in {
        "agency.txt": ["agency_id,agency_name", "A1,Bee Network", "A2,Mudeford Ferry"],
        "calendar.txt": [
            f"service_id,{days},start_date,end_date",
            "tue,1,1,1,0,0,0,0,20261112,20270812",
            "sat,0,0,0,0,0,1,0,20261112,20270812",
            "off,0,0,0,0,0,1,0,20261112,20270812",
        ],
        # The Saturday after the reference Tuesday (1 December) is the 5th
        "calendar_dates.txt": ["service_id,date,exception_type", "off,20261205,2"],
        "routes.txt": [
            "route_id,agency_id,route_short_name,route_long_name,route_type",
            "r1,A1,36,,3",
            "r2,A2,,Mudeford Ferry,4",
        ],
        "trips.txt": [
            "route_id,service_id,trip_id",
            "r1,tue,t1",
            *[f"r1,sat,s{i}" for i in range(3)],
            "r1,off,o1",
            "r2,sat,f1",
        ],
        "stops.txt": ["stop_id,stop_name,stop_lat,stop_lon"],
    }.items():
        (root / name).write_text("\n".join(rows) + "\n")
    assert stage_bus_lines().collect().rows() == [("Bee Network", "36", 1, 3, "bods_gtfs")]


def test_the_catalogue_leaves_out_the_buses_of_such_a_council():
    from lix_core.config import load_indicators

    specs = {i.id: i for i in load_indicators().indicators}
    assert specs["bus_frequency"].builder == "transport:bus_frequency"
    assert "naptan" in specs["bus_frequency"].sources
    services = specs["everyday_services"].params["services"]
    from_timetables = [s["name"] for s in services if "bods_gtfs" in str(s)]
    assert from_timetables == [s["name"] for s in services if s.get("timetabled")]
    assert from_timetables == ["frequent public transport"]
