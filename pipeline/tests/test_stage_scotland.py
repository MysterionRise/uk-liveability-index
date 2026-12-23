"""Scotland's backbone pieces: NRS population tidy-up, the Data Zone lookup, per-nation
polygons and the language columns of places."""

import geopandas as gpd
import polars as pl
import pytest
from shapely.geometry import box

from lix_pipeline.geo.boundaries import load_boundaries, tier_polygons
from lix_pipeline.stage.population import median_age_from_counts, tidy_sape


def test_tidy_sape_counts_children_pensioners_and_median_age():
    ages = {f"Age {a}": [1, 0] for a in range(90)}
    ages["Age 90 and over"] = [1, 0]
    ages["Age 10"] = [5, 10]  # one zone young, the other all ten-year-olds
    df = pl.DataFrame(
        {
            "Data zone code": ["S01000001", "S01000002"],
            "Data zone name": ["A", "B"],
            "Sex": ["Persons", "Persons"],
            "Total population": [95, 10],
            **ages,
        }
    )
    both = pl.concat([df, df.with_columns(pl.lit("Females").alias("Sex"))])
    out = tidy_sape(both, 2024)
    assert out.height == 2 and out["pop_year"].to_list() == [2024, 2024]
    a, b = out.sort("lsoa21cd").rows(named=True)
    assert a["population"] == 95 and a["pop_children_0_15"] == 20 and a["pop_65_plus"] == 26
    assert b["population"] == 10 and b["pop_children_0_15"] == 10 and b["pop_65_plus"] == 0
    assert b["median_age"] == pytest.approx(10.5)
    assert 40 < a["median_age"] < 50


def test_median_age_interpolates_within_the_year():
    df = pl.DataFrame({"Age 0": [2.0], "Age 1": [2.0], "Age 2": [0.0]})
    assert median_age_from_counts(df, ["Age 0", "Age 1", "Age 2"]).to_list() == [1.0]


def test_tier_polygons_reads_each_nations_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    ew = tmp_path / "raw" / "lsoa_boundaries"
    sc = tmp_path / "raw" / "sg_dz22_boundaries"
    ew.mkdir(parents=True), sc.mkdir(parents=True)
    gpd.GeoDataFrame(
        {"LSOA21CD": ["E01000001", "W01000001", "S01999999"]},
        geometry=[box(0, 0, 10, 10), box(10, 0, 20, 10), box(20, 0, 30, 10)],
        crs=27700,
    ).to_file(ew / "lsoa_boundaries.gpkg", driver="GPKG")
    gpd.GeoDataFrame(
        {"dzcode": ["S01000001"], "dzname": ["Culter - 01"]},
        geometry=[box(100, 0, 110, 10)],
        crs=27700,
    ).to_file(sc / "SG_DataZone_Bdry_2022.shp")
    # The shapefile's code column is found by name, case apart
    assert load_boundaries("sg_dz22_boundaries", code_column="DZCode").index.to_list() == [
        "S01000001"
    ]
    polys = tier_polygons("low", ("E", "S"))
    assert polys.index.to_list() == ["E01000001", "S01000001"]  # W and the stray S row dropped
    assert polys.crs.to_epsg() == 27700


def test_places_language_columns():
    from lix_pipeline.stage.geo import _name_in

    df = pl.DataFrame(
        {
            "NAME1": ["Caerdydd", "Achadh na Sine", "Leeds"],
            "NAME1_LANG": ["cym", "gla", None],
            "NAME2": ["Cardiff", "Achnasheen", None],
            "NAME2_LANG": ["eng", "eng", None],
        }
    )
    out = df.select(_name_in("cym").alias("cy"), _name_in("gla").alias("gd"))
    assert out["cy"].to_list() == ["Caerdydd", None, None]
    assert out["gd"].to_list() == [None, "Achadh na Sine", None]


def test_simd_rank_becomes_a_within_scotland_score():
    from lix_pipeline.stage.deprivation import rank_to_score

    df = pl.DataFrame({"rank": [1.0, 2.0, 3.0]})
    n = pl.col("rank").count()
    scores = df.select(rank_to_score(pl.col("rank"), n).alias("s"))["s"].to_list()
    assert scores == pytest.approx([100.0, 200 / 3, 100 / 3])  # most deprived scores most


def test_a_withheld_crime_rate_says_it_is_estimated(tmp_path, monkeypatch):
    """#346: the SIMD prints "*" for the crime rate of 501 zones; it is filled in from the
    crime rank, and read "ok"."""
    from lix_core.config import load_indicators
    from lix_pipeline.indicators import Context, build_indicator
    from lix_pipeline.stage import deprivation

    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    zones = ["S01000001", "S01000002", "S01000003"]
    ranks = {c: [1, 2, 3] for c in deprivation.SIMD_RANKS}
    sheets = {
        "SIMD 2020v2 ranks": pl.DataFrame({"Data_Zone": zones, **ranks}),
        "Data": pl.DataFrame({
            "Data_Zone": zones, "Income_rate": [0.3, 0.2, 0.1], "Employment_rate": [0.3, 0.2, 0.1],
            "crime_rate": ["400", "100", "*"],
        }),
    }  # fmt: skip
    monkeypatch.setattr(deprivation, "raw_file", lambda slug, ext: slug)
    monkeypatch.setattr(deprivation, "_sheet", lambda path, sheet, key: sheets[sheet])
    (tmp_path / "staged").mkdir()
    new = ["S01010001", "S01010002", "S01010003"]
    pl.DataFrame({
        "dz11cd": ["S01000001", "S01000002", "S01000003", "S01000002", "S01000003"],
        "dz22cd": [new[0], new[1], new[1], new[2], new[2]],
        "weight": [1.0, 0.8, 0.2, 0.1, 0.9], "dominant": [True, True, False, False, True],
    }).write_parquet(tmp_path / "staged" / "dz11_dz22.parquet")  # fmt: skip
    pl.DataFrame({
        "lsoa21cd": new, "msoa21cd": ["S02000001"] * 3, "nation": ["S"] * 3,
        "population": [900] * 3,
    }).write_parquet(tmp_path / "staged" / "geo_lsoa.parquet")  # fmt: skip
    deprivation._scotland().write_parquet(tmp_path / "staged" / "deprivation.parquet")
    spec = next(i for i in load_indicators().indicators if i.id == "recorded_crime")
    out = {r[1]: r[2:] for r in build_indicator(spec, Context()).iter_rows()}
    assert out[new[0]] == (40.0, "ok")
    assert out[new[1]] == (10.0, "ok")  # a fifth of the zone is an estimate
    assert out[new[2]] == (10.0, "imputed")


def test_scottish_census_table_maps_onto_census_2021_columns(tmp_path, monkeypatch):
    from lix_pipeline.stage.census import read_scottish_table, scotland_census_table

    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    folder = tmp_path / "raw" / "scotland_census_2022"
    folder.mkdir(parents=True)
    (folder / "Table UV405 - Car or van availability.csv").write_text(
        "Scotland's Census 2022 - National Records of Scotland\n"
        "Table UV405 - Car or van availability\n"
        "All occupied households\n"
        '"",\n'
        '"S01000001","All occupied households",491\n'
        '"S01000001","Number of cars or vans in household: No cars or vans",79\n'
        '"S01000001","Number of cars or vans in household: One car or van",-\n'
    )
    long = read_scottish_table(folder / "Table UV405 - Car or van availability.csv")
    assert long.height == 3 and long["value"].to_list() == [491.0, 79.0, 0.0]
    out = scotland_census_table("census_ts045")
    assert out.rows() == [("S01000001", 491.0, 79.0)]
    assert out.columns == ["lsoa21cd", "total", "no_cars_or_vans_in_household"]


def _scottish_csv(folder, name: str, rows: list[tuple[str, str, int]]) -> None:
    (folder / f"Table {name}.csv").write_text(
        f"Scotland's Census 2022 - National Records of Scotland\nTable {name}\n\n"
        + "".join(f'"{zone}","{category}",{count}\n' for zone, category, count in rows)
    )


def test_scottish_overcrowding_is_the_one_category_scotland_publishes(tmp_path, monkeypatch):
    from lix_pipeline.stage.census import scotland_census_table

    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    folder = tmp_path / "raw" / "scotland_census_2022"
    folder.mkdir(parents=True)
    _scottish_csv(
        folder,
        "UV415 - Occupancy rating for bedrooms",
        [
            ("S01000001", "All occupied households", 491),
            ("S01000001", "\tOccupancy rating of bedrooms: +2 or more", 144),
            ("S01000001", "Occupancy rating of bedrooms: +1", 213),
            ("S01000001", "Occupancy rating of bedrooms: 0", 128),
            ("S01000001", "Occupancy rating of bedrooms: -1 or less", 6),
        ],
    )
    out = scotland_census_table("census_ts052")
    assert out.to_dicts() == [{"lsoa21cd": "S01000001", "total": 491.0, "overcrowded": 6.0}]


def test_scottish_students_are_a_share_of_residents_aged_16_and_over(tmp_path, monkeypatch):
    from lix_pipeline.stage.census import scotland_census_table

    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    folder = tmp_path / "raw" / "scotland_census_2022"
    folder.mkdir(parents=True)
    _scottish_csv(
        folder,
        "UV603 - Economic activity - Full-time students",
        [
            ("S01000001", "All full-time students aged 16 and over", 46),
            ("S01000001", "Economically inactive", 15),
        ],
    )
    _scottish_csv(
        folder,
        "UV601 - Economic activity",
        [
            ("S01000001", "All people aged 16 and over", 331),
            ("S01000001", "Economically Active (excluding full-time students) - Total", 200),
            # A zone with nobody in full-time study is still a row
            ("S01000002", "All people aged 16 and over", 80),
        ],
    )
    # The single years of age, each perturbed, add up to another total (#318)
    _scottish_csv(folder, "UV103 - Age by single year", [("S01000001", "40", 338)])
    out = scotland_census_table("census_ts066")
    assert out.columns == ["lsoa21cd", "total", "full_time_students"]
    assert out.rows() == [("S01000001", 331.0, 46.0), ("S01000002", 80.0, None)]


def test_scottish_age_bands_are_the_published_ones(tmp_path, monkeypatch):
    """#318: summed from single years, each perturbed for disclosure control, the share
    aged 65 and over was more than a point off the published one in 1,308 zones."""
    from lix_pipeline.stage.census import _AGE_BANDS, scotland_census_table

    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    folder = tmp_path / "raw" / "scotland_census_2022"
    folder.mkdir(parents=True)
    counts = {"All people": 1057, "0 - 4": 32, "15": 11, "16 - 17": 22, "18 - 19": 14,
              "20 - 24": 62, "80 - 84": 16, "85 and over": 14}  # fmt: skip
    (folder / "Table UV102b - Age (20) by sex.csv").write_text(
        "Scotland's Census 2022 - National Records of Scotland\nTable UV102b\nAll people\n"
        + "".join(
            f'"S01014871","{age}","All people",{n}\n"S01014871","{age}","Female",{n // 2}\n'
            for age, n in counts.items()
        )
    )
    _scottish_csv(folder, "UV103 - Age by single year", [
        ("S01014871", "All people", 1057), ("S01014871", "20", 80), ("S01014871", "90", 30),
    ])  # fmt: skip
    row = scotland_census_table("census_ts007a").row(0, named=True)
    assert row["total"] == 1057 and row["aged_4_years_and_under"] == 32
    assert row["aged_15_to_19_years"] == 47 and row["aged_20_to_24_years"] == 62
    assert row["aged_80_to_84_years"] == 16 and row["aged_85_years_and_over"] == 14
    assert set(row) == {"lsoa21cd", "total", *_AGE_BANDS}


def test_registers_of_scotland_series_is_pooled_per_zone():
    from lix_pipeline.stage.price_paid import _ros_summary, _ros_zone_years

    rows = [
        ("S01000001", "2011 Data Zones", "2022", "Count", "10"),
        ("S01000001", "2011 Data Zones", "2022", "Median", "100000"),
        ("S01000001", "2011 Data Zones", "2023", "Count", "20"),
        ("S01000001", "2011 Data Zones", "2023", "Median", "160000"),
        ("S01000001", "2011 Data Zones", "2023", "Mean", "170000"),
        ("S01000002", "2011 Data Zones", "2023", "Count", "3"),  # under five: no price
        ("S02000001", "2011 Intermediate Zones", "2023", "Median", "150000"),
    ]
    raw = pl.DataFrame(
        {
            "GeographyCode": [r[0] for r in rows],
            "GeographyType": [r[1] for r in rows],
            "DateCode": [r[2] for r in rows],
            "Measurement": [r[3] for r in rows],
            "Value": [r[4] for r in rows],
        }
    )
    zone_years = _ros_zone_years(raw)
    assert zone_years.columns == ["dz11cd", "year", "sales", "median"]
    assert zone_years.height == 3  # the intermediate zone and the mean are left out
    small = zone_years.filter(pl.col("dz11cd") == "S01000002").row(0, named=True)
    assert small["sales"] == 3 and small["median"] is None

    summary = _ros_summary(zone_years, 2023).sort("dz11cd")
    a = summary.row(0, named=True)
    assert a["median_price_12m"] == 160_000 and a["transaction_count_12m"] == 20
    assert a["median_prev"] == 100_000
    assert a["transaction_count_5y"] == 30
    assert a["median_price_5y"] == pytest.approx((100_000 * 10 + 160_000 * 20) / 30)
    b = summary.row(1, named=True)
    assert b["median_price_12m"] is None and b["median_price_5y"] is None
    assert b["transaction_count_12m"] == 3


def _scottish_prices(tmp_path, monkeypatch, sales, parts, zones, names=None) -> dict[str, dict]:
    """The staged prices by zone, from ``sales`` (2011 zone, year, measurement, value),
    ``parts`` (2011 zone, 2022 zone, weight) and ``zones`` (zone, Intermediate Zone,
    residents). ``names``: the file's names of its zones, S01 Data Zones and S02
    Intermediate Zones."""
    from lix_pipeline.stage import price_paid

    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    (tmp_path / "raw" / "ros_house_prices").mkdir(parents=True)
    (tmp_path / "staged").mkdir()
    columns = ["GeographyCode", "DateCode", "Measurement", "Value"]
    code = pl.col("GeographyCode")
    pl.DataFrame(sales, schema=columns, orient="row").with_columns(
        code.replace(names or {}).alias("GeographyName"),
        pl.when(code.str.starts_with("S01"))
        .then(pl.lit("2011 Data Zones"))
        .otherwise(pl.lit("2011 Intermediate Zones"))
        .alias("GeographyType"),
    ).write_csv(tmp_path / "raw" / "ros_house_prices" / price_paid.ROS_FILE)
    pl.DataFrame(parts, schema=["dz11cd", "dz22cd", "weight"], orient="row").with_columns(
        pl.lit(True).alias("dominant")
    ).write_parquet(tmp_path / "staged" / "dz11_dz22.parquet")
    pl.DataFrame(zones, schema=["lsoa21cd", "msoa21cd", "population"], orient="row").with_columns(
        pl.lit("S").alias("nation")
    ).write_parquet(tmp_path / "staged" / "geo_lsoa.parquet")
    return {r["lsoa21cd"]: r for r in price_paid._scotland().iter_rows(named=True)}


def test_a_scottish_price_rests_on_half_of_the_zone_or_is_the_intermediate_zones(
    tmp_path, monkeypatch
):
    """#347, on the shape of Paisley Ferguslie: zone 06 is 96% a 2011 zone with four sales
    and no median, and 4% one whose median is £280,000."""
    sales = [
        ("S01000001", "2023", "Count", "4"),
        ("S01000002", "2023", "Count", "100"), ("S01000002", "2023", "Median", "280000"),
        ("S01000003", "2023", "Count", "12"), ("S01000003", "2023", "Median", "150000"),
        ("S01000004", "2021", "Count", "6"), ("S01000004", "2021", "Median", "98000"),
        ("S01000005", "2023", "Count", "2"),
        # The medians published for whole Intermediate Zones, and two that share a name
        ("S02000001", "2022", "Median", "84000"), ("S02000001", "2023", "Median", "91500"),
        ("S02000002", "2023", "Median", "250000"), ("S02000003", "2023", "Median", "400000"),
    ]  # fmt: skip
    # The file has no row for 2011 zone 6, which never had a sale
    names = {
        "S01000001": "Ferguslie - 01", "S01000002": "Ralston - 01", "S01000003": "Ferguslie - 02",
        "S01000004": "Drumchapel North - 01", "S01000005": "Drumchapel North - 02",
        "S02000001": "Drumchapel North", "S02000002": "Ferguslie", "S02000003": "Ferguslie",
    }  # fmt: skip
    parts = [
        ("S01000001", "S01019376", 0.963), ("S01000002", "S01019376", 0.037),
        ("S01000003", "S01019371", 1.0), ("S01000004", "S01017654", 1.0),
        ("S01000005", "S01017651", 1.0), ("S01000006", "S01017653", 1.0),
    ]  # fmt: skip
    zones = [
        ("S01019371", "S02003587", 900), ("S01019376", "S02003587", 800),
        ("S01017654", "S02003276", 700), ("S01017651", "S02003276", 700),
        ("S01017653", "S02003276", 600),
    ]  # fmt: skip
    out = _scottish_prices(tmp_path, monkeypatch, sales, parts, zones, names)
    assert out["S01019376"]["median_price_12m"] == 150_000
    assert out["S01019376"]["quality"] == "broadcast_msoa"
    assert out["S01019371"]["quality"] == "ok"
    # No zone of Drumchapel North has a price for the year: those without a five-year one
    # of their own take the median published for the whole of it, and say so; the last
    # through its neighbours, as its 2011 zone is not in the file
    for zone in ("S01017651", "S01017653"):
        assert out[zone]["median_price_12m"] == 91_500
        assert out[zone]["quality"] == "broadcast_msoa"
    assert out["S01017654"]["median_price_12m"] is None  # its own, over five years
    assert (out["S01017654"]["median_price_5y"], out["S01017654"]["quality"]) == (98_000, "ok")


def test_a_scottish_price_change_compares_the_same_parts_of_the_zone(tmp_path, monkeypatch):
    """Dechmont read +55%: one part of it had a price in one of the two years only (#488)."""
    sales = [
        ("S01000001", "2022", "Median", "200000"), ("S01000001", "2023", "Median", "220000"),
        ("S01000002", "2023", "Median", "400000"), ("S01000003", "2023", "Median", "300000"),
        ("S01000003", "2022", "Median", "240000"),
    ]  # fmt: skip
    parts = [
        ("S01000001", "S01020857", 0.6), ("S01000002", "S01020857", 0.4),
        # The part with both years holds less than half of this one
        ("S01000001", "S01020858", 0.4), ("S01000002", "S01020858", 0.6),
        ("S01000001", "S01020859", 0.5), ("S01000003", "S01020859", 0.5),
    ]  # fmt: skip
    zones = [(z, "S02003900", 800) for z in ("S01020857", "S01020858", "S01020859")]
    out = _scottish_prices(tmp_path, monkeypatch, sales, parts, zones)
    assert out["S01020857"]["yoy_change_pct"] == pytest.approx(10)
    assert out["S01020857"]["median_price_12m"] == pytest.approx(292_000)
    assert out["S01020858"]["yoy_change_pct"] is None
    assert out["S01020859"]["yoy_change_pct"] == pytest.approx(100 * (260 / 220 - 1))


def test_names_read_through_windows_1252_and_are_trimmed(tmp_path):
    """The Data Zone lookup has single cp1252 bytes (a non-breaking space after a name),
    which a lossy UTF-8 read turned into U+FFFD (#212)."""
    import polars as pl

    from lix_pipeline.stage.geo_scotland import clean_name, read_text_csv

    path = tmp_path / "lookup.csv"
    path.write_bytes(
        b"DZ22_Code,DZ22_Name\n"
        b"S01020747,Whitburn Glenisla Court\xa0\n"
        b"S01020618,Fauldhouse  Centre \n"
    )
    df = read_text_csv(path).select("DZ22_Code", clean_name("DZ22_Name"))
    assert df["DZ22_Name"].to_list() == ["Whitburn Glenisla Court", "Fauldhouse Centre"]
    assert not df["DZ22_Name"].str.contains("�").any()
    assert pl.read_csv(path, encoding="utf8-lossy")["DZ22_Name"][0].endswith("�")  # the bug
