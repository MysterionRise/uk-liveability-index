"""Tests for indicator builders, on hand-made staged tables."""

from datetime import date

import polars as pl
import pytest

from lix_core.config import IndicatorSpec, load_indicators
from lix_core.scoring import percentile_rank
from lix_pipeline.geo.access import poi_access
from lix_pipeline.indicators import build_indicator
from lix_pipeline.indicators.common import count_within, impute_by_proxy, nearest, share
from lix_pipeline.indicators.community import claimant_rate
from lix_pipeline.indicators.environment import flood_risk, optional_column, percent
from lix_pipeline.indicators.health import nearest_gp, patients_per_gp
from lix_pipeline.indicators.housing import PRIOR_SALES, council_tax, median_price
from lix_pipeline.indicators.pubs import match_pubs, normalise_name
from lix_pipeline.indicators.safety import GREATER_MANCHESTER, crime_rate
from lix_pipeline.stage.garda import spread_to_areas


class FakeContext:
    """Stands in for indicators.Context with in-memory staged tables."""

    def __init__(self, origins: pl.DataFrame | None = None, **tables: pl.DataFrame):
        self.tables = tables
        self.origins = origins

    @property
    def geo(self) -> pl.DataFrame:
        return self.tables["geo_lsoa"]

    def staged(self, slug: str) -> pl.DataFrame:
        return self.tables[slug]

    def access(self, pois: pl.DataFrame, radius_m: float, **kwargs) -> pl.DataFrame:
        return poi_access(self.origins, pois, radius_m=radius_m, **kwargs)


GEO = pl.DataFrame({
    "lsoa21cd": ["E01000001", "E01000002", "E01000003", "E01000004"],
    "msoa21cd": ["E02000001", "E02000001", "E02000002", "E02000002"],
    "population": [1000, 2000, 1500, 1000],
    "pfa_cd": ["E23000034", "E23000034", GREATER_MANCHESTER, "E23000034"],
})  # fmt: skip


class TestCrimeRate:
    def _ctx(self):
        police = pl.DataFrame({
            "lsoa21cd": ["E01000001", "E01000002", "E01000002", "E01000003", "E01000004"],
            "crime_type": ["Burglary", "Burglary", "Burglary", "Burglary", "Drugs"],
            "force": ["Kent Police", "Kent Police", "Essex Police", "Lancashire Constabulary",
                      "Kent Police"],
            "n": [36, 12, 6, 3, 1],
            "force_months": [36, 36, 18, 36, 36],
        })  # fmt: skip
        iod = pl.DataFrame({
            "lsoa21cd": GEO["lsoa21cd"], "crime_score": [0.5, -1.0, 0.2, -1.5],
        })  # fmt: skip
        return FakeContext(geo_lsoa=GEO, police_crime=police, iod_2025=iod)

    def test_annualised_per_force_months(self):
        df = crime_rate(self._ctx(), types=["Burglary"]).sort("lsoa21cd")
        rows = {r["lsoa21cd"]: r for r in df.to_dicts()}
        # 36 crimes over 36 months = 12 a year among 1,000 people
        assert rows["E01000001"]["value"] == pytest.approx(12.0)
        # 12/36×12 + 6/18×12 = 4 + 4 = 8 a year among 2,000
        assert rows["E01000002"]["value"] == pytest.approx(4.0)
        # No crime of these types in an area with records of others is a true zero
        assert rows["E01000004"]["value"] == 0.0

    def test_an_area_with_no_record_at_all_takes_its_wider_areas_rate(self):
        """#345: 14 areas of London and Cardiff hold none of police.uk's map points, read
        no crime of any kind, "ok", and ranked among the safest."""
        geo = pl.DataFrame({
            "lsoa21cd": ["E01000001", "E01000002", "E01000003", "E01000004"],
            "msoa21cd": ["E02000001"] * 3 + ["E02000002"],
            "population": [1000, 2000, 1000, 500], "pfa_cd": ["E23000001"] * 4,
        })  # fmt: skip
        police = pl.DataFrame({
            "lsoa21cd": ["E01000001", "E01000001", "E01000002"],
            "crime_type": ["Burglary", "Drugs", "Drugs"],
            "force": ["Metropolitan Police Service"] * 3, "n": [120, 60, 30],
            "force_months": [36] * 3,
        })  # fmt: skip
        iod = pl.DataFrame({"lsoa21cd": geo["lsoa21cd"], "crime_score": [0.5, -1.0, 0.2, 0.1]})
        ctx = FakeContext(geo_lsoa=geo, police_crime=police, iod_2025=iod)
        spec = next(i for i in load_indicators().indicators if i.id == "crime_burglary")
        out = {r[1]: r[2:] for r in build_indicator(spec, ctx).iter_rows()}
        assert out["E01000001"] == (40.0, "ok")
        assert out["E01000002"] == (0.0, "ok")  # records of other types: measured, and none
        # 40 burglaries a year among the 4,000 residents the map points stand for
        assert out["E01000003"] == (10.0, "broadcast_msoa")
        assert out["E01000004"] == (None, "missing")  # nothing recorded around it either

    def test_greater_manchester_is_imputed_not_counted(self):
        df = crime_rate(self._ctx(), types=["Burglary"])
        gm = df.filter(pl.col("lsoa21cd") == "E01000003").row(0, named=True)
        assert gm["quality"] == "imputed"
        # Stray border records (3 crimes → 2 a year per 1,000) are ignored; the value
        # comes from the proxy fit, which lies within the training range
        assert 0.0 <= gm["value"] <= 12.0
        assert gm["value"] != pytest.approx(2.0)


def test_an_irish_crime_rate_says_it_is_its_garda_sub_districts():
    """The CSO counts crime by Garda station, and every area of the station's sub-district
    carries its rate: 18,000 Irish areas read "ok" (found by the rule of #343)."""
    geo = pl.DataFrame({
        "lsoa21cd": ["I01000001", "I01000002", "I01000003"], "msoa21cd": ["I02000001"] * 3,
        "population": [300, 200, 100], "pfa_cd": pl.Series([None] * 3, dtype=pl.Utf8),
    })  # fmt: skip
    garda = pl.DataFrame({
        "lsoa21cd": geo["lsoa21cd"], "crime_type": ["Burglary"] * 3,
        "force": ["An Garda Síochána"] * 3, "n": [3.0, 2.0, 0.5], "force_months": [12] * 3,
        "low_n": [False, False, True],
    })  # fmt: skip
    iod = pl.DataFrame(schema={"lsoa21cd": pl.Utf8, "crime_score": pl.Float64})
    ctx = FakeContext(geo_lsoa=geo, police_crime=garda, iod_2025=iod)
    spec = next(i for i in load_indicators().indicators if i.id == "crime_burglary")
    out = build_indicator(spec, ctx).sort("lsoa21cd")
    assert out["value"].to_list() == [10.0, 10.0, 5.0]
    # A station with too few incidents to trust still says that first
    assert out["quality"].to_list() == ["broadcast_msoa", "broadcast_msoa", "low_n"]


def test_garda_sub_district_has_one_crime_percentile():
    """Sharing a station's count by population must not break a tie in the ranks (#514)."""
    geo = pl.DataFrame({
        "lsoa21cd": ["I01000001", "I01000002", "I01000003"], "msoa21cd": ["I02000001"] * 3,
        "population": [301, 225, 171], "pfa_cd": pl.Series([None] * 3, dtype=pl.Utf8),
        "sub_code": ["A"] * 3,
    })  # fmt: skip
    counts = pl.DataFrame({"sub_code": ["A"], "crime_type": ["Burglary"], "n": [17.0]})
    iod = pl.DataFrame(schema={"lsoa21cd": pl.Utf8, "crime_score": pl.Float64})
    ctx = FakeContext(geo_lsoa=geo, police_crime=spread_to_areas(counts, geo), iod_2025=iod)
    spec = next(i for i in load_indicators().indicators if i.id == "crime_burglary")
    out = build_indicator(spec, ctx)
    assert out["value"].to_list() == pytest.approx([17 / 697 * 1000] * 3)
    assert out.select(percentile_rank(pl.col("value"))).to_series().to_list() == [50.0] * 3


def test_impute_by_proxy_is_monotone():
    df = pl.DataFrame({
        "v": [1.0, 2.0, 3.0, 4.0, 5.0, None, None],
        "proxy": [1.0, 2.0, 3.0, 4.0, 5.0, 1.5, 4.5],
        "gap": [False] * 5 + [True, True],
    })  # fmt: skip
    filled = impute_by_proxy(df, "v", "proxy", pl.col("gap"), bins=5, log=False)
    low, high = filled.to_list()[5:]
    assert 1.0 <= low < high <= 5.0


class TestMedianPrice:
    def test_shrinks_small_samples_towards_msoa(self):
        pp = pl.DataFrame({
            "lsoa21cd": ["E01000001", "E01000002", "E01000003"],
            "median_price_12m": [200_000.0, 400_000.0, None],
            "transaction_count_12m": [20, 1, 0],
            "median_price_5y": [190_000.0, 380_000.0, 250_000.0],
        })  # fmt: skip
        df = median_price(FakeContext(geo_lsoa=GEO, price_paid=pp)).sort("lsoa21cd")
        rows = {r["lsoa21cd"]: r for r in df.to_dicts()}
        msoa1 = 300_000  # median of 200k and 400k
        assert rows["E01000001"]["value"] == pytest.approx((20 * 200_000 + 5 * msoa1) / 25)
        assert rows["E01000002"]["value"] == pytest.approx((1 * 400_000 + 5 * msoa1) / 6)
        assert rows["E01000002"]["quality"] == "low_n"
        # No 12-month sales and no MSOA median: fall back to the 5-year median
        assert rows["E01000003"]["value"] == 250_000
        # An LSOA missing from Price Paid entirely stays null
        assert rows["E01000004"]["value"] is None
        assert PRIOR_SALES == 5


def test_a_price_taken_from_a_wider_area_keeps_its_flag_and_its_figure():
    """#343: 850 Northern Irish zones showed their ward's or council's price as their own,
    and Scotland's Intermediate Zone prices read "few sales"."""
    codes = ["N21000001", "N21000002", "S01013001", "S01013002", "S01013003", "E01000001"]
    geo = pl.DataFrame({"lsoa21cd": codes, "msoa21cd": ["N1", "N2", "S1", "S1", "S1", "E1"]})
    prices = pl.DataFrame({
        "lsoa21cd": codes,
        "median_price_12m": [180_000.0, 160_000.0, 150_000.0, 90_000.0, 100_000.0, 300_000.0],
        # The sales beside a ward's median are the ward's: they made it look well measured
        "transaction_count_12m": [51.0, 60.0, 0.0, 20.0, 2.0, 30.0],
        "median_price_5y": [None] * 6,
        "yoy_change_pct": [4.0, None, None, 2.0, 1.0, 3.0],
        "quality": ["broadcast_msoa", "broadcast_lad", "broadcast_msoa", "ok", "ok", None],
    })  # fmt: skip
    ctx = FakeContext(geo_lsoa=geo, price_paid=prices)
    out = {r[0]: r[1:] for r in median_price(ctx).iter_rows()}
    assert out["N21000001"] == (180_000.0, "broadcast_msoa")
    assert out["N21000002"] == (160_000.0, "broadcast_lad")
    assert out["S01013001"] == (150_000.0, "broadcast_msoa")  # not steadied a second time
    assert [out[c][1] for c in codes[3:]] == ["ok", "low_n", "ok"]
    spec = next(i for i in load_indicators().indicators if i.id == "price_change")
    change = {r[1]: r[2:] for r in build_indicator(spec, ctx).iter_rows()}
    assert change["N21000001"] == (4.0, "broadcast_msoa") and change["E01000001"] == (3.0, "ok")


def test_a_five_year_price_of_its_own_comes_before_a_wider_areas():
    """#347: Drumchapel North - 04 has a price over five years; its neighbours have none
    and show the one published for the whole of Drumchapel North."""
    codes = ["S01017653", "S01017654"]
    prices = pl.DataFrame({
        "lsoa21cd": codes, "median_price_12m": [91_500.0, None],
        "transaction_count_12m": [None, 1.0], "median_price_5y": [None, 98_000.0],
        "quality": ["broadcast_msoa", "ok"],
    })  # fmt: skip
    geo = pl.DataFrame({"lsoa21cd": codes, "msoa21cd": ["S02003276"] * 2})
    out = median_price(FakeContext(geo_lsoa=geo, price_paid=prices))
    assert out.rows() == [
        ("S01017653", 91_500.0, "broadcast_msoa"), ("S01017654", 98_000.0, "low_n"),
    ]  # fmt: skip


def test_a_rates_bill_is_the_areas_own():
    """The council's rate times the area's median capital value (#343)."""

    geo = pl.DataFrame({"lsoa21cd": ["N21000001", "N21000002"], "lad_cd": ["N09000003"] * 2})
    ctx = FakeContext(
        geo_lsoa=geo,
        council_tax=pl.DataFrame({"lad_cd": ["N09000003"], "rate_poundage": [0.009]}),
        voa_ctsop=geo.select("lsoa21cd", pl.Series("capital_value_median", [100_000.0, 300_000.0])),
    )
    spec = IndicatorSpec(id="domestic_rates", theme="housing", label="R", description="",
                         unit="£ a year", direction="lower_better", sources=[],
                         builder="housing:domestic_rates")  # fmt: skip
    out = build_indicator(spec, ctx).sort("lsoa21cd")
    assert out["value"].to_list() == [900.0, 2700.0]
    assert out["quality"].to_list() == ["ok", "ok"]


def test_figures_published_by_division_say_so_in_ireland():
    """Ireland's division-wide figures came through with no flag (#343). Area 3 is the whole
    of its division: the figure is its own."""
    table = pl.DataFrame({
        "lsoa21cd": ["I01000001", "I01000002", "I01000003", "E01000001"],
        "msoa21cd": ["I02000001", "I02000001", "I02000002", "E02000001"],
        "gigabit_pct": [40.0, 40.0, 70.0, 90.0], "imd_score": [3.0, 3.0, 4.0, 20.0],
        "employment_score": [0.1, 0.1, 0.3, 0.2], "pobal_index": [-3.0, -3.0, 5.0, None],
    })  # fmt: skip
    geo = table.select("lsoa21cd", "msoa21cd")
    ctx = FakeContext(geo_lsoa=geo, ofcom_broadband=table, deprivation=table)
    specs = {i.id: i for i in load_indicators().indicators}
    for iid in ("gigabit_broadband", "imd", "employment_deprivation", "pobal_deprivation"):
        out = build_indicator(specs[iid], ctx)
        flags = dict(out.select("lsoa21cd", "quality").iter_rows())
        assert flags["I01000001"] == flags["I01000002"] == "broadcast_msoa", iid
        assert flags["I01000003"] == "ok", iid
        assert flags["E01000001"] == ("missing" if iid == "pobal_deprivation" else "ok"), iid


def test_every_irish_crime_rate_says_it_is_a_wider_areas():
    """Garda counts are spread over a sub-district: all four scored crime rates say so, and
    their caveat says what the wider area is (#343)."""
    geo = pl.DataFrame({
        "lsoa21cd": ["I01000001", "I01000002"], "msoa21cd": ["I02000001", "I02000002"],
        "population": [300, 300], "pfa_cd": [None, None],
    }, schema_overrides={"pfa_cd": pl.Utf8})  # fmt: skip
    specs = [i for i in load_indicators().indicators if i.builder == "safety:crime_rate"]
    irish = [i for i in specs if "I" in i.coverage]
    iod = pl.DataFrame(schema={"lsoa21cd": pl.Utf8, "crime_score": pl.Float64})
    assert {i.id for i in irish} == {"crime_violence", "crime_burglary", "crime_asb", "crime_theft"}
    for spec in irish:
        police = pl.DataFrame({
            "lsoa21cd": geo["lsoa21cd"], "crime_type": [spec.params["types"][0]] * 2,
            "n": [3, 3], "force_months": [12, 12], "low_n": [False, False],
        })  # fmt: skip
        out = build_indicator(spec, FakeContext(geo_lsoa=geo, police_crime=police, iod_2025=iod))
        assert out["quality"].to_list() == ["broadcast_msoa"] * 2, spec.id
        assert "Garda sub-district" in spec.caveats, spec.id


class TestPatientsPerGp:
    def test_weights_practices_by_where_patients_live(self):
        reg = pl.DataFrame({
            "practice_code": ["P1", "P1", "P2", "P3"],
            "lsoa21cd": ["E01000001", "E01000002", "E01000001", "E01000002"],
            "patients": [1000, 1000, 3000, 500],
        })  # fmt: skip
        wf = pl.DataFrame({
            "practice_code": ["P1", "P2", "P3"],
            "qualified_gp_fte": [1.0, 2.0, 0.2],  # P3 is below the 1 FTE minimum
        })  # fmt: skip
        df = patients_per_gp(FakeContext(gp_registrations=reg, gp_workforce=wf))
        rows = {r["lsoa21cd"]: r["value"] for r in df.to_dicts()}
        # P1: 2,000 patients / 1 FTE; P2: 3,000 / 2 FTE = 1,500
        assert rows["E01000001"] == pytest.approx((1000 * 2000 + 3000 * 1500) / 4000)
        # E01000002: P1 (1,000 patients) usable, P3 (500) not → 67% coverage, use P1 only
        assert rows["E01000002"] == pytest.approx(2000)


def test_an_irish_gp_distance_is_blank_where_the_map_misses_the_practice():
    """Portlaoise read 12 km from a GP: OpenStreetMap has its pharmacies and none of its
    practices. The same distances stand in England, whose practices are an official list."""
    areas = ["E01000001", "I01000001", "I01000002", "I01000003", "I01000004"]
    homes = pl.DataFrame({
        "postcode": areas,
        "lsoa21cd": areas,
        "east1m": [500_000, 100_000, 200_000, 300_000, 400_000],
        "north1m": [200_000] * 5,
    })  # fmt: skip

    def points(east: list[float], **columns) -> pl.DataFrame:
        return pl.DataFrame({"x": east, "y": [200_000.0] * 5, "lsoa21cd": areas, **columns})

    # 12 km in both nations with a pharmacy at 1 km; then 2.9 and 3.1 km farther than the
    # pharmacy, either side of the limit; and 12 km with no pharmacy much nearer
    practices = points(
        [512_000.0, 112_000.0, 203_900.0, 304_100.0, 412_000.0],
        source=["NHS England ODS"] + ["OpenStreetMap"] * 4,
    )
    pharmacies = points([501_000.0, 101_000.0, 201_000.0, 301_000.0, 410_000.0])
    ctx = FakeContext(origins=homes, ods_gp=practices, pharmacies=pharmacies)
    out = nearest_gp(ctx).sort("lsoa21cd")
    assert out["value"].to_list() == [12_000.0, None, 3_900.0, None, 12_000.0]
    # A Northern Irish pharmacy 1 km over the border says nothing about the map in Ireland
    abroad = pl.DataFrame({"x": [401_000.0], "y": [200_000.0], "lsoa21cd": ["N20000001"]})
    border = FakeContext(
        origins=homes, ods_gp=practices, pharmacies=pl.concat([pharmacies, abroad])
    )
    assert nearest_gp(border).sort("lsoa21cd")["value"].to_list() == out["value"].to_list()
    # Without a practice from the map there is nothing to compare
    official = FakeContext(origins=homes, ods_gp=practices.head(1))
    assert nearest_gp(official)["value"].null_count() == 0


class TestPubMatching:
    def test_normalise_name(self):
        out = pl.DataFrame({"n": ["The Fox & Hounds", "Ye Olde Cheshire Cheese Inn"]}).select(
            normalise_name(pl.col("n"))
        )
        # "&" and "and" both vanish, so "Fox & Hounds" equals "Fox and Hounds"
        assert out["n"].to_list() == ["fox hounds", "cheshire cheese"]

    def test_fhrs_id_then_spatial_name_match(self):
        osm = pl.DataFrame({
            "osm_id": [1, 2, 3, 4],
            "name": ["The Red Lion", "Fox and Hounds", "The Crown", "Kings Head"],
            "x": [0.0, 1000.0, 2000.0, 3000.0],
            "y": [0.0, 0.0, 0.0, 0.0],
            "fhrs_id": ["111", None, None, None],
        })  # fmt: skip
        fsa = pl.DataFrame({
            "fhrs_id": [111, 222, 333, 444],
            "name": ["Red Lion (registered as restaurant)", "FOX & HOUNDS PH", "The Crown",
                     "Totally Different Ltd"],
            "x": [5000.0, 1030.0, 2500.0, 3010.0],  # The Crown is 500m away: too far
            "y": [0.0, 0.0, 0.0, 0.0],
            "rating": [5, 4, 5, 5],
            "rating_date": [date(2025, 1, 1)] * 4,
            "rating_status": ["5", "4", "Pass", "3"],
        })  # fmt: skip
        out = match_pubs(osm, fsa).sort("osm_id")
        assert out["match"].to_list() == ["fhrs_id", "spatial", None, None]
        assert out["fsa_id"].to_list() == [111, 222, None, None]


def test_build_indicator_fills_every_lsoa_and_flags_missing():
    spec = IndicatorSpec(
        id="x", theme="housing", label="X", description="d", unit="u",
        direction="higher_better", sources=["price_paid"], builder="common:column",
        params={"slug": "t", "column": "c"},
    )  # fmt: skip
    table = pl.DataFrame({"lsoa21cd": ["E01000001", "E01000002"], "c": [1.0, float("nan")]})
    ctx = FakeContext(geo_lsoa=GEO, t=table)
    out = build_indicator(spec, ctx).sort("lsoa21cd")
    assert out.height == GEO.height
    assert out["value"].to_list() == [1.0, None, None, None]
    assert out["quality"].to_list() == ["ok", "missing", "missing", "missing"]


# Two homes in E01000001 and one in E01000002, 10km apart
ORIGINS = pl.DataFrame({
    "postcode": ["A", "B", "C"],
    "lsoa21cd": ["E01000001", "E01000001", "E01000002"],
    "east1m": [500_000, 500_200, 510_000],
    "north1m": [200_000, 200_000, 200_000],
})  # fmt: skip


class TestPointBuilders:
    def _ctx(self):
        collisions = pl.DataFrame({
            "severity": ["fatal", "serious", "slight", "serious"],
            "x": [500_100.0, 500_100.0, 500_100.0, 510_000.0],
            "y": [200_000.0, 200_000.0, 200_000.0, 205_000.0],
        })  # fmt: skip
        return FakeContext(origins=ORIGINS, stats19=collisions)

    def test_count_within_filters_and_annualises(self):
        df = count_within(
            self._ctx(), "stats19", radius_m=500, column="severity",
            values=["fatal", "serious"], per_years=5,
        ).sort("lsoa21cd")  # fmt: skip
        # Both homes in E01000001 have 2 serious-or-fatal collisions within 500m over 5 years
        assert df["value"].to_list() == pytest.approx([0.4, 0.0])

    def test_nearest_of_filtered_points(self):
        df = nearest(self._ctx(), "stats19", column="severity", values=["serious"]).sort("lsoa21cd")
        assert df["value"].to_list() == pytest.approx([100.0, 5000.0])


def test_share_of_staged_columns():
    stock = pl.DataFrame(
        {"lsoa21cd": ["E01000001"], "band_a": [30], "band_b": [20], "dwellings": [200]}
    )
    ctx = FakeContext(voa_ctsop=stock)
    df = share(ctx, "voa_ctsop", numerator=["band_a", "band_b"], denominator="dwellings")
    assert df["value"].to_list() == [25.0]


def test_flood_risk_share_of_homes():
    stock = pl.DataFrame(
        {"lsoa21cd": ["E01000001", "E01000002", "E01000003"], "dwellings": [100, 50, 10]}
    )
    at_risk = pl.DataFrame({
        "lsoa21cd": ["E01000001", "E01000003"],
        "res_high": [5, 20], "res_medium": [15, 0], "res_low": [30, 0],
    })  # fmt: skip
    ctx = FakeContext(voa_ctsop=stock, flood=at_risk)
    df = flood_risk(ctx, bands=["high", "medium"]).sort("lsoa21cd")
    # 20 of 100; none listed → 0; more at risk than dwellings counted → capped at 100
    assert df["value"].to_list() == [20.0, 0.0, 100.0]
    assert df["quality"].to_list() == ["ok", "ok", "ok"]


def test_flood_risk_any_source_and_estimates_are_flagged():
    stock = pl.DataFrame({"lsoa21cd": ["E01000001", "W01000001"], "dwellings": [100, 50]})
    flood = pl.DataFrame({
        "lsoa21cd": ["E01000001", "W01000001"],
        "res_high": [5, 0], "res_medium": [5, 0],
        "any_high": [10, 20], "any_medium": [20, 5],
        "estimated": [False, True],
    })  # fmt: skip
    ctx = FakeContext(voa_ctsop=stock, flood=flood)
    rivers = flood_risk(ctx, bands=["high", "medium"], prefix="res").sort("lsoa21cd")
    any_ = flood_risk(ctx, bands=["high", "medium"], prefix="any").sort("lsoa21cd")
    assert rivers["value"].to_list() == [10.0, 0.0]
    assert any_["value"].to_list() == [30.0, 50.0]
    assert any_["quality"].to_list() == ["ok", "imputed"]


def test_census_share_has_no_value_where_the_numerator_is_not_published():
    from lix_pipeline.indicators.community import census_share

    table = pl.DataFrame({
        "lsoa21cd": ["E01000001", "S01000001", "I01000001"],
        "total": [1000.0, 500.0, 90.0],
        "overcrowded": [50.0, 0.0, None],
    })  # fmt: skip
    out = census_share(FakeContext(census_ts052=table), "census_ts052", ["overcrowded"])
    # Scotland's zero is a real 0%; Ireland's census has no such count
    assert out["value"].to_list() == [5.0, 0.0, None]


def test_claimant_rate_per_working_age_resident():
    ages = pl.DataFrame({
        "lsoa21cd": ["E01000001"], "aged_15_to_19_years": [100], "aged_20_to_24_years": [400],
        "aged_60_to_64_years": [420], "aged_65_to_69_years": [500],
    })  # fmt: skip
    claims = pl.DataFrame({"lsoa21cd": ["E01000001"], "claimants": [45]})
    ctx = FakeContext(census_ts007a=ages, claimant_count=claims)
    # 16–64 ≈ 0.8 × 100 + 400 + 420 = 900
    assert claimant_rate(ctx)["value"].to_list() == pytest.approx([5.0])


def test_rent_is_the_councils_and_its_share_of_income_the_wider_areas():
    from lix_pipeline.indicators.housing import private_rent, rent_to_income

    geo = pl.DataFrame({
        "lsoa21cd": ["E01000001", "E01000002", "E01000003"],
        "msoa21cd": ["E02000001", "E02000002", "E02000003"],
        "lad_cd": ["E08000035", "E08000035", "E09000001"],
    })  # fmt: skip
    rents = pl.DataFrame({"lad_cd": ["E08000035"], "rent": [1000.0]})
    income = pl.DataFrame({
        "msoa21cd": ["E02000001", "E02000002", "E02000003"],
        "income_net": [40_000.0, 30_000.0, 60_000.0],
    })  # fmt: skip
    ctx = FakeContext(geo_lsoa=geo, ons_private_rents=rents, msoa_income=income)
    rent = private_rent(ctx).sort("lsoa21cd")
    assert rent["value"].to_list() == [1000.0, 1000.0, None]  # no rent is published for the City
    assert set(rent["quality"]) == {"broadcast_lad"}
    share = rent_to_income(ctx).sort("lsoa21cd")
    assert share["value"].to_list() == pytest.approx([30.0, 40.0, None])
    # One rent for the council, a share for each neighbourhood
    assert set(share["quality"]) == {"broadcast_msoa"}


def test_people_per_room_is_flagged_where_few_households_are_behind_it():
    from lix_pipeline.indicators.community import persons_per_room

    rooms = pl.DataFrame({
        "lsoa21cd": ["I01000001", "I01000002", "I01000003", "I01000004", "E01000001"],
        "total": [90.0, 5.0, 55.0, 0.0, 400.0],
        "households": [94.0, 6.0, 206.0, 3.0, None],
        "persons_per_room": [0.47, 0.5, 1.05, None, None],
    })  # fmt: skip
    out = persons_per_room(FakeContext(census_ts052=rooms)).sort("lsoa21cd")
    # Five households; 55 of 206 stating their rooms; an area with none has no row
    assert out.rows() == [
        ("I01000001", 0.47, "ok"),
        ("I01000002", 0.5, "low_n"),
        ("I01000003", 1.05, "low_n"),
    ]


def test_council_tax_broadcast_from_billing_authority():
    geo = pl.DataFrame(
        {"lsoa21cd": ["E01000001", "E01000002"], "lad_cd": ["E06000001", "E06000002"]}
    )
    tax = pl.DataFrame({"lad_cd": ["E06000001"], "band_d": [2100.0]})
    df = council_tax(FakeContext(geo_lsoa=geo, council_tax=tax)).sort("lsoa21cd")
    assert df["value"].to_list() == [2100.0, None]
    assert set(df["quality"]) == {"broadcast_lad"}


def test_overture_adds_only_pubs_osm_lacks():
    from lix_pipeline.indicators.pubs import overture_additions

    osm = pl.DataFrame({"name": ["The Red Lion"], "x": [500_000.0], "y": [200_000.0]})
    overture = pl.DataFrame({
        "id": ["a", "b", "c", "d"],
        "name": ["Red Lion", "Kings Head", "Kings Head", "Swan"],
        "x": [500_030.0, 500_010.0, 500_200.0, 500_300.0],
        "y": [200_000.0] * 4,
        "confidence": [0.95, 0.95, 0.95, 0.5],
    })  # fmt: skip
    # a: same name 30m away; b: 10m away (same building, other name); d: low confidence
    assert overture_additions(osm, overture)["id"].to_list() == ["c"]


def test_one_pub_per_hygiene_record():
    from lix_pipeline.indicators.pubs import one_pub_per_record

    pubs = pl.DataFrame({
        "_key": [0, 1, 2, 3, 4, 5],
        "source": ["overture", "osm", "osm", "osm", "osm", "overture"],
        "x": [500_040.0, 500_000.0, 600_000.0, 600_020.0, 602_000.0, 700_000.0],
        "y": [200_000.0] * 6,
        "fsa_id": [1, 1, 2, 2, 2, None],
        "rating": [5, 5, 4, 4, 4, None],
        "rating_status": [None] * 6,
        "rating_date": [None] * 6,
        "match": ["spatial", "spatial", "fhrs_id", "spatial", "fhrs_id", None],
    }, schema_overrides={"rating_status": pl.Utf8, "rating_date": pl.Date})  # fmt: skip
    out = one_pub_per_record(pubs)
    # 0: Overture "Skyrack" 40 m from OSM's "The Skyrack" on the same record, dropped;
    # 3: the same pub mapped twice in OSM, dropped (2 has the explicit link);
    # 4: 2 km away with a copied tag, kept without the borrowed rating; 5: unrated, kept
    assert out["_key"].to_list() == [1, 2, 4, 5]
    assert out["fsa_id"].to_list() == [1, 2, None, None]
    assert out["rating"].to_list() == [5, 4, None, None]


def test_gp_quality_weights_ratings_by_where_patients_live():
    from lix_pipeline.indicators.health import gp_quality

    reg = pl.DataFrame({
        "lsoa21cd": ["E01000001", "E01000001", "E01000002", "E01000002"],
        "practice_code": ["A1", "B2", "B2", "C3"],
        "patients": [300, 100, 100, 300],
    })  # fmt: skip
    cqc = pl.DataFrame({
        "ods_code": ["A1", "B2", "C3"],
        "category": ["GP Practices"] * 3,
        "rating_score": [1.0, 0.4, None],  # C3 isn't rated yet
    })  # fmt: skip
    df = gp_quality(FakeContext(gp_registrations=reg, cqc_locations=cqc)).sort("lsoa21cd")
    first, second = df["value"].to_list()
    assert first == pytest.approx((300 * 1.0 + 100 * 0.4) / 400)
    assert second is None  # only a quarter of its patients are at a rated practice


def test_percent_scales_a_share():
    ctx = FakeContext(noise=pl.DataFrame({"lsoa21cd": ["E01000001"], "share_any_55": [0.375]}))
    assert percent(ctx, "noise", "share_any_55")["value"].to_list() == [37.5]


def test_optional_column_is_empty_without_the_staged_table(tmp_path, monkeypatch):
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    ctx = FakeContext(night_lights=pl.DataFrame({"lsoa21cd": ["E01000001"], "radiance": [3.5]}))
    assert optional_column(ctx, "night_lights", "radiance").height == 0
    (tmp_path / "staged").mkdir()
    ctx.tables["night_lights"].write_parquet(tmp_path / "staged" / "night_lights.parquet")
    assert optional_column(ctx, "night_lights", "radiance")["value"].to_list() == [3.5]


def test_a_share_never_exceeds_100():
    """Parts and totals from different tables can disagree by rounding (#151)."""
    from lix_pipeline.indicators.common import share

    table = pl.DataFrame(
        {"lsoa21cd": ["a", "b"], "built_2000_on": [104.0, 20.0], "dwellings": [100.0, 100.0]}
    )
    ctx = FakeContext(voa_ctsop=table)
    out = share(ctx, "voa_ctsop", ["built_2000_on"], "dwellings")
    assert out["value"].to_list() == [100.0, 20.0]


def test_nearest_beyond_the_cap_can_count_as_the_cap():
    from lix_pipeline.indicators.common import nearest

    origins = pl.DataFrame(
        {"lsoa21cd": ["E01000001", "E01000002"], "east1m": [0.0, 300_000.0], "north1m": [0.0, 0.0]}
    )
    sites = pl.DataFrame({"type": ["type1"], "x": [1000.0], "y": [0.0]})
    ctx = FakeContext(origins=origins, ae_sites=sites)
    plain = nearest(ctx, "ae_sites", "type", ["type1"]).sort("lsoa21cd")
    # A home with nothing within the search cap reads the cap (#148), so an area whose
    # homes have nothing in reach reads 50 km with or without beyond_cap
    assert plain["value"].to_list() == pytest.approx([1000.0, 50_000.0])
    capped = nearest(ctx, "ae_sites", "type", ["type1"], beyond_cap=50_000).sort("lsoa21cd")
    assert capped["value"].to_list() == pytest.approx([1000.0, 50_000.0])
    # No site at all: nothing measurable, and beyond_cap stands in
    none = FakeContext(origins=origins, ae_sites=sites.filter(pl.col("type") == "none"))
    assert nearest(none, "ae_sites", "type", ["type1"])["value"].to_list() == [None, None]
    assert nearest(none, "ae_sites", "type", ["type1"], beyond_cap=50_000)["value"].to_list() == [
        50_000.0, 50_000.0,
    ]  # fmt: skip
    # An area whose homes mostly have nothing within the search is flagged (#213)
    assert plain["quality"].to_list() == ["ok", "capped"]


def test_beyond_cap_is_the_search_and_never_below_it():
    """library_distance said beyond_cap 20 km while the search ran to 50 km, so a home
    with nothing within 50 km read 50 km and one with a library 30 km away read 30 km
    (#213): beyond_cap now sets the search, and a lower one than the search is refused."""
    from lix_pipeline.indicators.common import nearest

    origins = pl.DataFrame({
        "lsoa21cd": ["E01000001", "E01000002", "E01000002"],
        "east1m": [0.0, 30_000.0, 31_000.0], "north1m": [0.0, 0.0, 0.0],
    })  # fmt: skip
    libraries = pl.DataFrame({"x": [1000.0], "y": [0.0]})
    ctx = FakeContext(origins=origins, libs=libraries)
    df = nearest(ctx, "libs", beyond_cap=20_000).sort("lsoa21cd")
    assert df["value"].to_list() == pytest.approx([1000.0, 20_000.0])
    assert df["quality"].to_list() == ["ok", "capped"]
    with pytest.raises(ValueError, match="below the search cap"):
        nearest(ctx, "libs", beyond_cap=20_000, max_nearest_m=50_000)


def test_nearest_attr_takes_the_nearest_within_reach():
    from lix_pipeline.indicators.common import nearest_attr

    origins = pl.DataFrame({
        "lsoa21cd": ["E01000001", "E01000001", "E01000002", "E01000002", "E01000002"],
        "east1m": [0.0, 100.0, 50_000.0, 50_100.0, 90_000.0], "north1m": [0.0] * 5,
    })  # fmt: skip
    waters = pl.DataFrame({
        "x": [2_000.0, 6_000.0, 52_000.0], "y": [0.0, 0.0, 0.0], "cls": [4.0, 1.0, 2.0],
    })  # fmt: skip
    ctx = FakeContext(origins=origins, bw=waters)
    df = nearest_attr(ctx, "bw", "cls", max_m=10_000).sort("lsoa21cd")
    # The first area's homes are nearest the class-4 water; in the second, two of three
    # homes have one within 10 km (class 2) and the third none, which is no value, not 0
    assert df["value"].to_list() == pytest.approx([4.0, 2.0])
    strict = nearest_attr(ctx, "bw", "cls", max_m=10_000, min_share=0.9).sort("lsoa21cd")
    assert strict["value"].to_list() == [4.0, None]
    # An unclassified water nearer than a classified one leaves the home without a class
    unclassified = waters.vstack(
        pl.DataFrame({"x": [500.0], "y": [0.0], "cls": [None]}, schema=waters.schema)
    )
    ctx2 = FakeContext(origins=origins, bw=unclassified)
    df2 = nearest_attr(ctx2, "bw", "cls", max_m=10_000).sort("lsoa21cd")
    assert df2["value"].to_list() == [None, 2.0]


def test_sum_within_counts_and_weights_without_a_pair_matrix():
    from lix_pipeline.geo.access import sum_within

    origins = pl.DataFrame({
        "lsoa21cd": ["E01000001", "E01000001", "E01000002"],
        "east1m": [0.0, 0.0, 10_000.0], "north1m": [0.0, 0.0, 0.0],
    })  # fmt: skip
    pts = pl.DataFrame({"x": [500.0, 900.0, 1_500.0], "y": [0.0] * 3, "hours": [10.0, 5.0, 99.0]})
    counted = sum_within(origins, pts, 1_000).sort("lsoa21cd")
    assert counted["value"].to_list() == pytest.approx([2.0, 0.0])
    weighted = sum_within(origins, pts, 1_000, weight="hours", chunk=1).sort("lsoa21cd")
    assert weighted["value"].to_list() == pytest.approx([15.0, 0.0])
    dense = sum_within(origins, pts, 1_000, per_km2=True).sort("lsoa21cd")
    assert dense["value"][0] == pytest.approx(2 / 3.14159265, rel=1e-6)


def test_well_run_counts_a_recent_scottish_pass_like_a_high_rating():
    from lix_pipeline.indicators.pubs import build_pubs

    osm = pl.DataFrame(
        {
            "osm_type": ["node"] * 3,
            "osm_id": [1, 2, 3],
            "name": ["The Crown", "The Thistle", "The Anchor"],
            "x": [0.0, 1000.0, 2000.0],
            "y": [0.0, 0.0, 0.0],
            "lon": [0.0, 0.0, 0.0],
            "lat": [50.0, 50.0, 50.0],
            "fhrs_id": ["1", "2", "3"],
            "value": ["pub"] * 3,
            "real_ale": [None] * 3,
            "food": [None] * 3,
            "outdoor_seating": [None] * 3,
            "beer_garden": [None] * 3,
            "microbrewery": [None] * 3,
        }
    )
    fsa = pl.DataFrame(
        {
            "fhrs_id": [1, 2, 3],
            "name": ["The Crown", "The Thistle", "The Anchor"],
            "x": [0.0, 1000.0, 2000.0],
            "y": [0.0, 0.0, 0.0],
            "rating": [5, None, None],
            "rating_status": ["5", "Pass", "Improvement Required"],
            "rating_date": [date(2025, 6, 1)] * 3,
            "business_type_id": [7843] * 3,
        }
    )
    overture = pl.DataFrame(
        {"id": [], "name": [], "x": [], "y": [], "lon": [], "lat": [], "confidence": []},
        schema={
            "id": pl.Utf8,
            "name": pl.Utf8,
            "x": pl.Float64,
            "y": pl.Float64,
            "lon": pl.Float64,
            "lat": pl.Float64,
            "confidence": pl.Float64,
        },
    )
    pubs = build_pubs(
        FakeContext(osm_pois=osm, fsa_fhrs=fsa, overture_pubs=overture), as_of=date(2026, 1, 1)
    )
    assert dict(zip(pubs["name"].to_list(), pubs["well_run"].to_list())) == {
        "The Crown": True,
        "The Thistle": True,
        "The Anchor": False,
    }


def test_build_indicator_skips_a_builder_no_active_nation_needs(monkeypatch):
    """A Northern Ireland-only build has no GP registrations table: an indicator built
    for England alone is not_available everywhere without running its builder."""
    monkeypatch.setenv("LIX_NATIONS", "N")
    spec = IndicatorSpec(
        id="x", theme="health", label="X", description="d", unit="u",
        direction="higher_better", sources=["gp_registrations"], builder="common:column",
        params={"slug": "missing", "column": "c"},
    )  # fmt: skip
    geo = GEO.with_columns(pl.lit("N").alias("nation"))
    out = build_indicator(spec, FakeContext(geo_lsoa=geo), coverage=["E"]).sort("lsoa21cd")
    assert out.height == GEO.height
    assert out["quality"].unique().to_list() == ["not_available"]
    assert out["value"].null_count() == GEO.height


def test_ofsted_quality_is_empty_without_the_table():
    from lix_pipeline.indicators.education import ofsted_quality

    class WithoutOfsted(FakeContext):
        def staged(self, slug: str) -> pl.DataFrame:
            if slug == "ofsted_schools":
                raise FileNotFoundError(slug)
            return super().staged(slug)

    ctx = WithoutOfsted(schools=pl.DataFrame({"urn": [1, 2]}, schema={"urn": pl.Int64}))
    out = ofsted_quality(ctx)
    assert out.is_empty() and out.schema["urn"] == pl.Int64 and "quality" in out.columns


def test_impute_by_proxy_leaves_rows_where_the_predicate_is_null():
    """A predicate on a column some nations lack is null there: those rows are neither
    training nor imputed (Ireland has no police force area)."""
    df = pl.DataFrame(
        {
            "v": [1.0, 2.0, 3.0, None, 5.0],
            "proxy": [1.0, 2.0, 3.0, 2.5, None],
            "pfa": ["A", "A", "A", "GMP", None],
        }
    )
    filled = impute_by_proxy(df, "v", "proxy", pl.col("pfa") == "GMP", bins=3, log=False)
    assert filled.to_list()[:3] == [1.0, 2.0, 3.0]
    assert 2.0 <= filled[3] <= 3.0  # imputed between its neighbours
    assert filled[4] == 5.0  # the row with a null predicate keeps its value


class TestServiceMix:
    """Everyday services within reach (#75): the share of service types the typical home
    has within the radius, over the types the nation stages."""

    def _ctx(self):
        origins = pl.DataFrame({
            "postcode": ["A", "B", "C", "D"],
            "lsoa21cd": ["E01000001", "E01000001", "E01000002", "I01000001"],
            "east1m": [500_000, 500_200, 510_000, 100_000],
            "north1m": [200_000, 200_000, 200_000, 300_000],
        })  # fmt: skip
        gp = pl.DataFrame({"x": [500_100.0, 100_050.0], "y": [200_000.0, 300_000.0]})
        osm = pl.DataFrame({
            "key": ["shop", "amenity", "shop"],
            "value": ["supermarket", "post_office", "supermarket"],
            "x": [500_900.0, 500_050.0, 100_000.0],
            "y": [200_000.0, 200_000.0, 300_000.0],
        })  # fmt: skip
        schools = pl.DataFrame(
            {
                "phase": ["Primary", "Secondary"],
                "x": [500_000.0, 500_000.0],
                "y": [200_500.0, 200_500.0],
            }
        )
        stops = pl.DataFrame(
            {  # the Irish stop is 3 km off: staged for Ireland, out of reach
                "per_hour": [4.0, 0.5, 4.0],
                "x": [510_100.0, 500_100.0, 103_000.0],
                "y": [200_000.0, 200_000.0, 300_000.0],
            }
        )
        return FakeContext(
            origins=origins, ods_gp=gp, osm_pois=osm, schools=schools, bods_gtfs=stops
        )

    def test_shares_sum_over_the_types_a_nation_stages(self):
        from lix_pipeline.indicators.amenities import service_mix

        services = [
            {"name": "GP", "slug": "ods_gp"},
            {"name": "supermarket", "slug": "osm_pois", "key": "shop", "values": ["supermarket"]},
            {"name": "school", "slug": "schools", "column": "phase", "values": ["Primary"]},
            {"name": "transport", "any": [{"slug": "bods_gtfs", "column": "per_hour", "min": 2}]},
        ]
        out = service_mix(self._ctx(), radius_m=1000, services=services).sort("lsoa21cd")
        # E01000001: both homes have the GP (100 m / 300 m), the supermarket (900 m /
        # 700 m) and the school (500 m); the frequent stop is 10 km away: 3 of 4 types.
        # E01000002: only the stop. Ireland stages no school (none within 50 km): its
        # home has the GP and the supermarket but not the stop 3 km off, of the three
        # types staged there
        assert out["lsoa21cd"].to_list() == ["E01000001", "E01000002", "I01000001"]
        assert out["value"].to_list() == pytest.approx([75.0, 25.0, 200 / 3])

    def test_a_type_reached_across_the_border_is_not_staged_for_the_nation(self):
        """Irish homes near the border have a Northern Irish school within 50 km; that
        makes no school list for Ireland, so its areas are still measured over the
        other types (the v0.6.3 release pass found every Irish area capped at 6 of 7)."""
        from lix_pipeline.indicators.amenities import service_mix

        ctx = self._ctx()
        # Two more Irish areas, 20 and 40 km from the first one's GP, shop and stop
        ctx.origins = pl.concat([
            ctx.origins,
            pl.DataFrame({
                "postcode": ["E", "F"], "lsoa21cd": ["I01000002", "I01000003"],
                "east1m": [120_000, 100_000], "north1m": [300_000, 340_000],
            }),
        ])  # fmt: skip
        # A school across the border: 40 km from the first Irish home, further from the rest
        ctx.tables["schools"] = pl.concat([
            ctx.tables["schools"],
            pl.DataFrame({"phase": ["Primary"], "x": [60_000.0], "y": [300_000.0]}),
        ])  # fmt: skip
        services = [
            {"name": "GP", "slug": "ods_gp"},
            {"name": "supermarket", "slug": "osm_pois", "key": "shop", "values": ["supermarket"]},
            {"name": "school", "slug": "schools", "column": "phase", "values": ["Primary"]},
            {"name": "transport", "any": [{"slug": "bods_gtfs", "column": "per_hour", "min": 2}]},
        ]
        out = service_mix(ctx, radius_m=1000, services=services).sort("lsoa21cd")
        irish = out.filter(pl.col("lsoa21cd").str.starts_with("I"))["value"].to_list()
        # One Irish area in three reaches a school: not staged there, three types count
        assert irish == pytest.approx([200 / 3, 0.0, 0.0])
