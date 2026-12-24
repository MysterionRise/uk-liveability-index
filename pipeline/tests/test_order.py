"""One set of raw files gives one table: where one row of several is taken, the choice never
hangs on the order the rows happen to come in (#507)."""

from datetime import date

import polars as pl
import pytest

SEEDS = range(6)


def shuffled(df: pl.DataFrame, seed: int) -> pl.DataFrame:
    return df.sample(fraction=1.0, shuffle=True, seed=seed)


def test_points_of_interest_keep_the_order_of_their_extracts(monkeypatch):
    """Two builds on the same extracts gave the same 807,664 rows in another order, and 748
    charging sites and 27 pubs read from them were other ones."""
    from lix_pipeline.stage import osm

    def pois(pbf):
        first, extract = (0, "a") if "osm_a" in str(pbf) else (1_500, "b")
        ids = list(range(first, first + 2_000))  # 500 objects lie in both extracts
        return pl.DataFrame({
            "osm_type": ["n"] * len(ids), "osm_id": ids, "key": ["amenity"] * len(ids),
            "name": [f"{i} in {extract}" for i in ids],
            "lon": [-0.1] * len(ids), "lat": [51.5] * len(ids),
        })  # fmt: skip

    monkeypatch.setattr(osm, "osm_extracts", lambda: ["osm_a", "osm_b"])
    monkeypatch.setattr(osm, "extract_pois", pois)
    out = osm.stage_osm().collect()
    assert out["osm_id"].to_list() == list(range(3_500))
    assert out["name"][1_999] == "1999 in a" and out["name"][2_000] == "2000 in b"


def test_openstreetmap_places_keep_the_order_of_their_extracts(monkeypatch):
    from lix_pipeline.stage import places_osm

    def places(pbf):
        ids = list(range(0, 2_000) if pbf == "a" else range(1_500, 3_500))
        n = len(ids)
        return pl.DataFrame({
            "osm_id": ids, "name": [f"{i} in {pbf}" for i in ids], "name_alt": [""] * n,
            "name_ga": [""] * n, "place_type": ["Village"] * n,
            "lon": [0.0] * n, "lat": [0.0] * n,
        })  # fmt: skip

    def one_council(df, *_):
        return df.select(
            pl.repeat("Fermanagh and Omagh", pl.len()).alias("local_authority"),
            pl.repeat(False, pl.len()).alias("abroad"),
        )

    monkeypatch.setattr(places_osm, "extracts_for", lambda n: ["a", "b"] if n == "N" else [])
    monkeypatch.setattr(places_osm, "places_from_pbf", places)
    monkeypatch.setattr(places_osm, "council_of", one_council)
    out = places_osm.osm_places("N")
    assert out["place_id"].to_list() == [f"osm:{i}" for i in range(3_500)]
    assert out["name"][1_999] == "1999 in a"


@pytest.mark.parametrize("seed", SEEDS)
def test_one_charging_site_is_the_same_one_in_any_order(seed):
    """OpenStreetMap says of no charger how many points it has, so all the rows of a car
    park tied, and the row that stood for them was the table's first."""
    from lix_pipeline.stage.chargers import dedup_within

    # Twenty car parks 1 km apart, five bays 40 m apart in each: a chain is one site
    bays = pl.DataFrame({
        "charger_id": [f"osm:n{park}{bay}" for park in range(10, 30) for bay in range(5)],
        "points": pl.Series([None] * 100, dtype=pl.Float64),
        "x": [park * 1_000.0 + bay * 40 for park in range(20) for bay in range(5)],
        "y": [0.0] * 100,
    })  # fmt: skip
    sites = dedup_within(shuffled(bays, seed))["charger_id"].sort().to_list()
    assert sites == [f"osm:n{park}0" for park in range(10, 30)]
    # A count of points still goes before the id
    counted = bays.with_columns(
        pl.when(pl.col("charger_id") == "osm:n103").then(4.0).alias("points")
    )
    assert "osm:n103" in dedup_within(shuffled(counted, seed))["charger_id"].to_list()


@pytest.mark.parametrize("seed", SEEDS)
def test_the_lowest_number_stands_for_a_site(seed):
    """As text "n14000000000" comes before "n9": a bay mapped tomorrow would have taken the
    place of the one that stands at 4,381 of 7,199 sites. By number it does at 1,094, where
    only a way or a relation stands: a point goes first."""
    from lix_pipeline.stage.chargers import dedup_within

    def site(*ids):
        n = len(ids)
        return dedup_within(shuffled(pl.DataFrame({
            "charger_id": ids, "points": pl.Series([None] * n, dtype=pl.Float64),
            "x": [float(i) for i in range(n)], "y": [0.0] * n,
        }), seed))["charger_id"].to_list()  # fmt: skip

    assert site("osm:w5", "osm:n14000000000", "osm:n987654321", "osm:n9") == ["osm:n9"]
    assert site("osm:w14000000000", "osm:r2", "osm:w987654321") == ["osm:r2"]
    assert site("ocm:1000", "ocm:999") == ["ocm:999"]


@pytest.mark.parametrize("seed", SEEDS)
def test_zones_of_one_value_stay_equal_when_it_is_brought_onto_them(seed):
    """The parts of a zone were added in another order in each build. The last digit split
    zones that all have one rate, and their percentiles moved by up to 3.2 points."""
    from lix_core.scoring import percentile_rank
    from lix_pipeline.geo.crosswalk import crosswalk

    # 300 zones of three parts, each part 7% and 5 sales
    parts = [(0.1 + i / 1_000, 0.2 + i / 1_700) for i in range(300)]
    weights = pl.DataFrame({
        "dz22cd": [f"S{i:03d}" for i in range(300) for _ in range(3)],
        "dz11cd": [f"old{i:03d}{part}" for i in range(300) for part in "abc"],
        "weight": [w for a, b in parts for w in (a, b, 1 - a - b)],
    })  # fmt: skip
    values = weights.select("dz11cd", rate=pl.lit(0.07), sales=pl.lit(5.0))
    mixed = shuffled(weights, seed)
    rates = crosswalk(shuffled(values, seed), mixed, ["rate"], how="mean")
    assert rates["rate"].unique().to_list() == [0.07]
    assert rates.select(percentile_rank(pl.col("rate"))).to_series().unique().to_list() == [50.0]
    # Under five sales a price is flagged as resting on few
    sales = crosswalk(shuffled(values, seed), mixed, ["sales"], how="sum")
    assert sales["sales"].unique().to_list() == [5.0]


@pytest.mark.parametrize("seed", SEEDS)
def test_an_area_split_evenly_takes_the_lowest_code(monkeypatch, tmp_path, seed):
    """As many postcodes in one council, or police force, as in the other."""
    from lix_pipeline.stage import geo_ew

    monkeypatch.setenv("LIX_NATIONS", "E")
    names = tmp_path / "PFA names and codes.csv"
    names.write_text("PFA23CD,PFA23NM\nE23000001,Metropolitan Police\nE23000002,Merseyside\n")
    monkeypatch.setattr(geo_ew, "nspl_document", lambda pattern: names)
    areas = [f"E0100{i:04d}" for i in range(200)]
    postcodes = pl.DataFrame({
        "lsoa21cd": areas * 2,
        "lad_cd": ["E06000002"] * 200 + ["E06000001"] * 200,
        "rgn_cd": ["E12000001"] * 400,
        "pfa_cd": ["E23000002"] * 200 + ["E23000001"] * 200,
    })  # fmt: skip
    nspl = shuffled(postcodes, seed).lazy()
    lad = geo_ew._lsoa_lad_from_nspl(nspl, ("E",))
    assert lad.height == 200 and lad["lad_cd"].unique().to_list() == ["E06000001"]
    pfa = geo_ew._lsoa_pfa_from_nspl(nspl, ("E",))
    assert pfa.height == 200 and pfa["pfa_nm"].unique().to_list() == ["Metropolitan Police"]


@pytest.mark.parametrize("seed", SEEDS)
def test_a_stop_as_busy_in_two_feeds_is_the_first_feeds(monkeypatch, seed):
    """England's feed holds 60,956 stops of Scotland's and Wales's: one name and one place in
    each, but every feed is counted on its own reference day."""
    from lix_pipeline.stage import transport

    def departures(root):
        stops = pl.DataFrame({"stop_id": [f"s{i:04d}" for i in range(1_000)]})
        return shuffled(stops, seed).with_columns(
            pl.lit(root.name).alias("reference_day"), pl.lit(24).alias("departures")
        )

    monkeypatch.setattr(transport, "gtfs_feeds", lambda: ["bods_gtfs", "bods_gtfs_wales"])
    monkeypatch.setattr(transport, "txc_feeds", lambda: [])
    monkeypatch.setattr(transport, "_gtfs_departures", departures)
    out = transport.stage_bods_gtfs().collect()
    assert out.height == 1_000 and out["reference_day"].unique().to_list() == ["bods_gtfs"]


@pytest.mark.parametrize("seed", SEEDS)
def test_an_irish_name_is_the_same_one_in_any_order(seed):
    """Two Logainm records of one English name at one point."""
    from lix_pipeline.stage.logainm import with_irish_names

    logainm = pl.DataFrame({
        "key": ["newtown"] * 3, "name_ga": ["An Baile Nua", "Baile Nua", "An Baile Úr"],
        "x": [100.0] * 3, "y": [100.0] * 3,
    })  # fmt: skip
    places = pl.DataFrame({"name": ["Newtown"], "x": [0.0], "y": [0.0]})
    assert with_irish_names(places, shuffled(logainm, seed))["name_ga"].to_list() == [
        "An Baile Nua"
    ]


@pytest.mark.parametrize("seed", SEEDS)
def test_a_pub_with_two_records_of_one_day_takes_the_same_rating(seed):
    """Five pubs carry two hygiene records inspected on one day, with different ratings."""
    from lix_pipeline.indicators.pubs import match_pubs

    osm = pl.DataFrame({
        "osm_id": [1], "name": ["The Red Lion"], "x": [0.0], "y": [0.0], "fhrs_id": ["333;111;222"],
    })  # fmt: skip
    fsa = pl.DataFrame({
        "fhrs_id": [111, 222, 333], "name": ["The Red Lion"] * 3, "x": [0.0] * 3, "y": [0.0] * 3,
        "rating": [5, 3, 1], "rating_status": ["5", "3", "1"],
        "rating_date": [date(2026, 5, 1)] * 3,
    })  # fmt: skip
    out = match_pubs(osm, shuffled(fsa, seed))
    assert out.select("fsa_id", "rating").rows() == [(111, 5)]


@pytest.mark.parametrize("seed", SEEDS)
def test_a_pub_matched_by_name_takes_the_newest_record_that_fits(seed):
    """Near a pub can stand several records of one name: which one it took hung on the order
    of the hygiene file, and with it "well run" for 42 pubs."""
    from lix_pipeline.indicators.pubs import match_pubs

    osm = pl.DataFrame({
        "osm_id": [1], "name": ["The Kings Head"], "x": [0.0], "y": [0.0],
        "fhrs_id": pl.Series([None], dtype=pl.Utf8),
    })  # fmt: skip
    fsa = pl.DataFrame({
        "fhrs_id": [111, 222, 333, 444, 555],
        "name": ["Kings Head", "The Kings Head", "Kings Head", "Kings Head", "Kings Headd"],
        "x": [10.0, 0.0, 30.0, 5.0, 0.0], "y": [0.0] * 5, "rating": [1, 5, 4, None, 2],
        "rating_status": ["1", "5", "4", "AwaitingInspection", "2"],
        # The last is newer, and not quite the name
        "rating_date": [date(2021, 5, 1), date(2025, 5, 1), date(2025, 5, 1), None,
                        date(2026, 5, 1)],
    })  # fmt: skip
    out = match_pubs(osm, shuffled(fsa, seed))
    assert out.select("match", "fsa_id", "rating").rows() == [("spatial", 222, 5)]


@pytest.mark.parametrize("seed", SEEDS)
def test_a_pub_takes_its_own_record_before_a_newer_one_of_a_guest_kitchen(seed):
    """Any name that holds the pub's fits it in full, so the newest of them won."""
    from lix_pipeline.indicators.pubs import match_pubs

    osm = pl.DataFrame({
        "osm_id": [1], "name": ["The Cavern Pub"], "x": [0.0], "y": [0.0],
        "fhrs_id": pl.Series([None], dtype=pl.Utf8),
    })  # fmt: skip
    fsa = pl.DataFrame({
        "fhrs_id": [111, 222, 333],
        "name": ["Cavern Pub", "The Cavern Restaurant", "Pizza at The Cavern"],
        "x": [10.0, 0.0, 0.0], "y": [0.0] * 3, "rating": [5, 2, 3],
        "rating_status": ["5", "2", "3"],
        "rating_date": [date(2023, 5, 1), date(2026, 5, 1), date(2026, 6, 1)],
    })  # fmt: skip
    out = match_pubs(osm, shuffled(fsa, seed))
    assert out.select("match", "fsa_id", "rating").rows() == [("spatial", 111, 5)]


@pytest.mark.parametrize("seed", SEEDS)
def test_a_practice_rated_at_two_addresses_has_one_rating_in_any_order(seed):
    """The mean of its locations' ratings, not any one of them."""
    from lix_pipeline.indicators.health import gp_quality

    class Staged:
        tables = {
            "gp_registrations": pl.DataFrame(
                {"lsoa21cd": ["E01000001"], "practice_code": ["A1"], "patients": [100]}
            ),
            "cqc_locations": shuffled(pl.DataFrame({
                "ods_code": ["A1", "A1"], "category": ["GP Practices"] * 2,
                "rating_score": [1.0, 0.5],
            }), seed),
        }  # fmt: skip

        def staged(self, slug):
            return self.tables[slug]

    assert gp_quality(Staged())["value"].to_list() == [0.75]
