"""The QA report's warnings: a nation holding a tail, a constant scored indicator, an
Irish sub-district with no crime at all."""

import polars as pl
import pytest

from lix_pipeline.qa.report import constant_warnings, tail_warnings, zero_crime_warnings


def test_tail_warnings_name_the_nation_that_holds_a_tail_unless_it_compares_within():
    n = 400
    pct = [i / (n - 1) * 100 for i in range(n)]
    nation = ["I" if i >= n - 4 or i < 4 else "E" for i in range(n)]
    features = pl.DataFrame({"overall_pct_all": pct, "nation": nation})
    warnings = tail_warnings(features, {"E": "all", "I": "all"})
    assert len(warnings) == 2 and all(w.startswith("I holds 100%") for w in warnings)
    assert tail_warnings(features, {"E": "all", "I": "nation"}) == []


def test_constant_warnings_flag_a_scored_indicator_stuck_at_one_value():
    features = pl.DataFrame(
        {"raw__leisure": [0.0] * 8 + [0.2, 0.4], "raw__no2": list(range(10))}
    )  # fmt: skip
    assert constant_warnings(features, ["leisure", "no2"]) == [
        "leisure reads 0.0 for 80% of the areas that have it"
    ]


def test_zero_crime_warnings_find_a_populous_irish_district_with_no_crime():
    features = pl.DataFrame(
        {
            "nation": ["I", "I", "I", "E"],
            "msoa21cd": ["I02000001", "I02000001", "I02000002", "E02000001"],
            "population": [4000, 3000, 300, 9000],
            "raw__crime_violence": [0.0, 0.0, 0.0, 0.0],
            "raw__crime_burglary": [0.0, 0.0, 0.0, 0.0],
        }
    )
    out = zero_crime_warnings(features)
    assert len(out) == 1 and out[0].startswith("I02000001: 2 Irish areas with 7,000 people")


def test_a_flag_must_be_true_of_its_areas():
    """A wider area's figure is not "ok", and one that varies within a council is not
    council-wide (#343)."""
    from lix_pipeline.qa.validate import flag_problems

    codes = [f"N21000{i:03}" for i in range(200)]
    geo = pl.DataFrame({
        "lsoa21cd": codes, "lad_cd": [f"N0900000{i // 100}" for i in range(200)],
        "nation": ["N"] * 200,
    })  # fmt: skip

    def rows(iid: str, value, quality: str) -> pl.DataFrame:
        return pl.DataFrame({
            "indicator_id": [iid] * 200, "lsoa21cd": codes,
            "value": [float(value(i)) for i in range(200)], "quality": [quality] * 200,
        })  # fmt: skip

    by_ward = lambda i: 100 + i // 4  # noqa: E731
    long = pl.concat([
        rows("ward_price", by_ward, "ok"),
        rows("ward_price_said", by_ward, "broadcast_msoa"),
        rows("own", lambda i: i, "ok"),
        rows("river_class", by_ward, "ok"),
        rows("near_airport", lambda i: i if i < 20 else 0, "ok"),
        rows("bill", lambda i: i, "broadcast_lad"),
        rows("council_tax", lambda i: i // 100, "broadcast_lad"),
    ])  # fmt: skip
    problems = flag_problems(long, geo, classes=["river_class"])
    assert [p.split(" is flagged ")[0] for p in problems] == ["ward_price", "bill"]
    assert "Northern Ireland and 100% of them" in problems[0]
    assert "varies within 2 councils" in problems[1]


def test_an_area_without_any_crime_is_unmeasured():
    from lix_pipeline.qa.validate import unmeasured_crime_problems

    long = pl.DataFrame({
        "indicator_id": ["crime_asb", "crime_theft"] * 3,
        "lsoa21cd": ["E01000001"] * 2 + ["E01000002"] * 2 + ["I01000001"] * 2,
        "value": [0.0, 0.0, 0.0, 3.0, 0.0, 0.0],
        "quality": ["ok"] * 4 + ["low_n"] * 2,
    })  # fmt: skip
    assert unmeasured_crime_problems(long) == [
        "1 areas read no crime of any kind, flagged ok, e.g. ['E01000001']"
    ]


def test_a_large_council_far_from_every_ae_points_at_a_missing_hospital():
    """Worcester read 32 km from an A&E because its own was not on the list (#342)."""
    from lix_pipeline.qa.validate import ae_reach_problems

    geo = pl.DataFrame({
        "lsoa21cd": ["E1", "E2", "E3", "E4", "W1"],
        "lad_cd": ["a", "a", "b", "c", "W06000023"],
        "lad_nm": ["Worcester", "Worcester", "Rutland", "Leeds", "Powys"],
        "population": [60_000, 50_000, 41_000, 800_000, 135_000],
    })  # fmt: skip
    long = pl.DataFrame({
        "indicator_id": ["hospital_ae_distance"] * 5 + ["gp_distance"],
        "lsoa21cd": ["E1", "E2", "E3", "E4", "W1", "E1"],
        "value": [32_010.0, 34_000.0, 25_000.0, 900.0, 15_000.0, 300.0],
    })  # fmt: skip
    assert ae_reach_problems(long, geo) == [
        "Worcester (110,000 residents) has no area within 14 km of an A&E (nearest 32.0 km): "
        "is one missing from ae_sites.csv?"
    ]


def test_an_ae_placed_elsewhere_than_its_row_says_is_named():
    """A position of 0,0 dropped a hospital from the staged table without a word (#342)."""
    from lix_pipeline.qa.validate import ae_position_problems

    names = ["Right", "Lost", "Abroad", "Away", "No own place"]
    listed = pl.DataFrame({"name": names, "source": ["s"] * 5})
    staged = pl.DataFrame({
        "name": [n for n in names if n != "Lost"],
        "source": ["s"] * 4,
        "nation": ["E", "W", "E", "I"],
        "lsoa21cd": ["E01000001", "E01000002", "E01000003", "I01000001"],
        "x": [1_000.0, 0.0, 0.0, 0.0],
        "y": [0.0, 0.0, 0.0, 0.0],
    })  # fmt: skip
    own = pl.DataFrame({
        "name": ["Right", "Away", "Away"],
        "source": ["s"] * 3,
        "x": [0.0, 30_000.0, 40_000.0],
        "y": [0.0, 0.0, 0.0],
    })  # fmt: skip
    assert ae_position_problems(listed, staged, own) == [
        "Lost is on the list but not in the staged table: its position is in no small area, "
        "or the list has changed since",
        "Abroad is placed in E01000002, outside its nation (W)",
        "Away is placed 30.0 km from its own postcode or map object",
    ]


def test_a_hospital_far_from_the_stops_of_its_name_is_named():
    """Ninewells was placed by a bulk-mail postcode, 3 km from the hospital (#692). Its own
    postcode is where the directory says, so only another source can tell."""
    from lix_pipeline.qa.validate import ae_stop_problems

    sites = pl.DataFrame(
        [
            ("Ninewells Hospital", "S", "type1", 339_005.0, 730_390.0),
            ("King's College Hospital", "E", "type1", 532_600.0, 176_100.0),
            ("UTC - King’s College Hospital", "E", "other", 532_600.0, 179_000.0),
            ("St Mary's Hospital", "E", "type1", 526_700.0, 181_400.0),
            ("New Victoria Hospital", "S", "other", 257_900.0, 661_500.0),  # a known one
            ("Uist & Barra Hospital", "S", "other", 78_112.0, 855_076.0),
            ("Bryn Beryl Hospital, Pwllheli", "W", "other", 550.0, 0.0),  # near enough
            ("Skelmersdale WIC", "E", "other", 0.0, 0.0),  # no hospital by its name
            ("Shut Hospital", "E", "none", 0.0, 0.0),
            ("Mater Hospital", "N", "type1", 0.0, 0.0),  # no stops of Northern Ireland
        ],
        schema=["name", "nation", "type", "x", "y"],
        orient="row",
    )
    stops = pl.DataFrame(
        [
            ("Ninewells Hospital", "Ninewells", 336_009.0, 730_788.0),
            ("Ninewells Mains Farm", "Chirnsidebridge", 339_005.0, 730_390.0),
            ("Kings College Hosp / A&E", "Camberwell", 532_500.0, 176_000.0),
            ("St Marys Hospital", "Newport", 449_500.0, 90_400.0),
            ("Saint Mary's Hosp.", "Paddington", 526_600.0, 181_400.0),
            ("New Victoria Hospital", "Coombe", 520_800.0, 170_300.0),
            ("Uist and Barra Hospital", "Balivanich", 77_250.0, 855_399.0),
            ("Ysbyty Bryn Beryl", "Y Ffor", 0.0, 0.0),
            ("Skelmersdale Hospital", "Skelmersdale", 9_000.0, 0.0),
            ("Shut Hospital", "Shut", 9_000.0, 0.0),
            ("Mater Hospital", "Mater", 9_000.0, 0.0),
            (None, "Nowhere", 0.0, 0.0),
        ],
        schema=["name", "locality", "x", "y"],
        orient="row",
    )
    asks = (
        "correct its position in config/data/ae_sites.csv or, if the stop belongs to another "
        "place, add the hospital to AE_NAMESAKES in qa/validate.py with the reason"
    )
    assert ae_stop_problems(sites, stops) == [
        "Ninewells Hospital is 3.0 km from the nearest stop named after it "
        f"(Ninewells Hospital, Ninewells): {asks}",
        "UTC - King’s College Hospital is 3.0 km from the nearest stop named after it "
        f"(Kings College Hosp / A&E, Camberwell): {asks}",
        "Uist & Barra Hospital is 0.9 km from the nearest stop named after it "
        f"(Uist and Barra Hospital, Balivanich): {asks}",
    ]


def test_a_second_stop_of_the_name_further_off_does_not_matter():
    """A park and ride named after the hospital is no reason to stop a build."""
    from lix_pipeline.qa.validate import ae_stop_problems

    sites = pl.DataFrame(
        {"name": ["Royal Berkshire Hospital"], "nation": ["E"], "type": ["type1"]}
    ).with_columns(x=pl.lit(0.0), y=pl.lit(0.0))
    stops = pl.DataFrame({
        "name": ["Royal Berkshire Hospital Park & Ride", "Royal Berkshire Hospital"],
        "locality": ["Mereoak", "Reading"],
        "x": [6_000.0, 100.0],
        "y": [0.0, 0.0],
    })  # fmt: skip
    assert ae_stop_problems(sites, stops) == []
    assert ae_stop_problems(sites, stops.reverse()) == []
    (problem,) = ae_stop_problems(sites, stops.head(1))
    assert "6.0 km" in problem and "AE_NAMESAKES" in problem


@pytest.mark.parametrize("postcode", ["DD1 9SY", "DD19SY"])
def test_a_bulk_mail_postcode_does_not_say_where_a_hospital_is(tmp_path, monkeypatch, postcode):
    """Ninewells at its hospital is 3 km from its postcode, which the check of a row against
    its own postcode would refuse."""
    from lix_pipeline.qa import validate
    from lix_pipeline.stage import health

    (tmp_path / "staged").mkdir()
    pl.DataFrame({"osm_type": ["w"], "osm_id": [26794119], "x": [336_137.0], "y": [730_645.0]})\
        .write_parquet(tmp_path / "staged" / "osm_pois.parquet")  # fmt: skip
    monkeypatch.setattr(validate, "data_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(
        health, "geocode_postcodes", lambda df: df.with_columns(x=pl.lit(339_005.0), y=pl.lit(0.0))
    )
    sites = pl.DataFrame({
        "name": ["Ninewells Hospital", "Perth Road Clinic"],
        "source": ["PHS (T101H); position: OpenStreetMap way 26794119", "PHS (T102H)"],
        "postcode": [postcode, "DD1 4HN"],
    })  # fmt: skip
    own = validate._ae_own_places(sites)
    assert own.select("name", "x").rows() == [
        ("Perth Road Clinic", 339_005.0), ("Ninewells Hospital", 336_137.0)
    ]  # fmt: skip


def test_a_sliver_of_a_council_in_a_second_county_fails():
    """#467: a street of North Somerset in the county of Bristol."""
    from lix_pipeline.qa.validate import county_sliver_problems

    areas = pl.DataFrame(
        {
            "lad_cd": ["a", "a", "b", "b", "c"],
            "lad_nm": ["North Somerset", "North Somerset", "Highland", "Highland", "Mid Ulster"],
            "county": ["Bristol", "Somerset", "Nairnshire", "Inverness-shire", None],
            "population": [1_000, 99_000, 5_000, 95_000, 150_000],
        }
    )
    assert county_sliver_problems(areas) == [
        "North Somerset has 1.0% of its residents in the county Bristol, the rest in Somerset"
    ]


def test_the_report_allows_irelands_blank_gp_distances_and_no_more(tmp_path, monkeypatch):
    """The build report holds each scored indicator to the coverage of its nations: 85% for
    Ireland's GP distance (#344), the usual 99% without it."""
    from types import SimpleNamespace

    from lix_pipeline.qa import report

    gp = SimpleNamespace(id="gp_distance", role="scored", theme="health", builder="")
    catalogue = SimpleNamespace(indicators=[gp], themes={}, scored=lambda: [gp])
    monkeypatch.setattr(report, "load_indicators", lambda: catalogue)
    monkeypatch.setattr(report, "data_dir", lambda name: tmp_path)
    (tmp_path / "manifest.json").write_text("{}")

    def problems(nation: str, blank: int) -> list[str]:
        values = [None] * blank + [float(v) for v in range(100 - blank)]
        pl.DataFrame({
            "lsoa21cd": [f"{nation}{i:08}" for i in range(100)],
            "nation": [nation] * 100,
            "raw__gp_distance": values,
            "n__gp_distance": values,
            "q__gp_distance": ["missing"] * blank + ["ok"] * (100 - blank),
            **dict.fromkeys(["lsoa21nm", "msoa_name", "rgn_nm", "ruc21nm"], "a"),
            **dict.fromkeys(["overall", "overall_pct"], 50.0),
        }).write_parquet(tmp_path / "lsoa_features.parquet")  # fmt: skip
        return report.build_report()[1]

    assert problems("I", 11) == []
    assert problems("I", 20) == ["gp_distance covers only 80.0% of LSOAs in I"]
    assert problems("E", 11) == ["gp_distance covers only 89.0% of LSOAs in E"]


def test_a_nation_that_lost_its_practices_or_pharmacies_is_named():
    """With every Irish practice gone, each area read the distance to one in Northern
    Ireland, and the build passed (#517)."""
    from lix_pipeline.qa.validate import MIN_LISTED, short_list_problems

    def listed(what: str, **missing: int) -> pl.DataFrame:
        codes = [
            f"{nation}01000001"
            for nation, fewest in MIN_LISTED[what].items()
            for _ in range(fewest - missing.get(nation, 0))
        ]
        return pl.DataFrame({"lsoa21cd": codes, "x": [1.0] * len(codes)})

    whole = {what: listed(what) for what in MIN_LISTED}
    assert short_list_problems(whole, "EWSNI") == []
    gone = MIN_LISTED["GP practices"]["I"]
    lost = {
        "GP practices": listed("GP practices", I=gone, S=1),
        "pharmacies": listed("pharmacies", E=1),
    }
    problems = [
        "Scotland has 699 GP practices on its list, fewer than 700: has the source lost some?",
        "Ireland has 0 GP practices on its list, fewer than 690: has the source lost some?",
        "England has 8,299 pharmacies on its list, fewer than 8,300: has the source lost some?",
    ]
    assert short_list_problems(lost, "EWSNI") == problems
    # A build without Ireland has no Irish list to be short
    assert short_list_problems(lost, "EWSN") == [p for p in problems if "Ireland" not in p]
    # A row without a place is nowhere near anybody
    nowhere = {"pharmacies": listed("pharmacies").with_columns(pl.lit(None, pl.Float64).alias("x"))}
    assert len(short_list_problems(nowhere, "EWSNI")) == 5


def test_a_build_is_held_to_every_rule_of_the_indicator_table(tmp_path, monkeypatch):
    """A rule that nothing calls finds nothing."""
    from lix_pipeline.qa import validate
    from lix_pipeline.serve import scores

    tables = {
        "indicators/long": ["indicator_id", "lsoa21cd", "value", "quality"],
        "staged/geo_lsoa": ["lsoa21cd", "lad_cd", "lad_nm", "nation", "population"],
        "staged/ae_sites": ["name", "source", "postcode"],
        "staged/naptan": ["name", "locality", "x", "y"],
        "staged/ods_gp": ["lsoa21cd", "x"],
        "staged/pharmacies": ["lsoa21cd", "x"],
    }
    for table, columns in tables.items():
        (tmp_path / table).parent.mkdir(exist_ok=True)
        pl.DataFrame(schema=dict.fromkeys(columns, pl.Utf8)).write_parquet(
            tmp_path / f"{table}.parquet"
        )
    rules = {
        "flag_problems", "unmeasured_crime_problems", "ae_reach_problems",
        "ae_position_problems", "ae_stop_problems", "short_list_problems",
        "county_sliver_problems",
    }  # fmt: skip
    monkeypatch.setattr(validate, "data_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(validate, "_ae_own_places", lambda sites: None)
    monkeypatch.setattr(
        scores, "small_area_counties", lambda geo: geo.select("lsoa21cd", county="lad_nm")
    )
    for rule in rules:
        monkeypatch.setattr(validate, rule, lambda *args, _name=rule: [_name])
    assert set(validate.validate_indicators()) == rules


def test_every_indicator_source_feeds_a_nation_it_covers():
    """The shipped catalogue names no source for a nation an indicator excludes (#152)."""
    from lix_core.config import load_indicators, load_registry
    from lix_pipeline.qa.validate import orphan_source_problems

    assert orphan_source_problems(load_indicators(), load_registry()) == []


def test_docs_check_ignores_the_data_for_column_only():
    from lix_pipeline.docs import _without_period

    a = "| `x` | [T](u) | what | England | timetable for 3 November 2026 | daily | OGL-3.0 |"
    b = "| `x` | [T](u) | what | England | downloaded 20 October 2026 | daily | OGL-3.0 |"
    c = "| `x` | [T](u) | what | Wales | downloaded 20 October 2026 | daily | OGL-3.0 |"
    assert _without_period(a) == _without_period(b)
    assert _without_period(a) != _without_period(c)
    assert _without_period("## Heading\ntext") == "## Heading\ntext"
