"""The figures a result carries: one area reads the same in its profile, a comparison, a
ranking and an explanation (v0.7.3)."""

import math
from decimal import ROUND_HALF_UP, Decimal

import polars as pl
import pytest

from lix_api.services import areas, compare, explain, ranking
from lix_api.services.scoring import figure, resolve_weights, scores_for
from lix_api.store import Store
from lix_core.config import load_indicators, load_registry
from lix_core.paths import get_project_root

# Scores and percentiles a hair under a rounding step: rounded to two decimals first,
# each went up to the next one
AWKWARD_SCORES = [54.447, 68.853, 41.949, 77.046, 30.151, 88.8467, 12.3451, 59.9499]
AWKWARD_PERCENTILES = [61.496, 24.4951, 7.4999, 90.496, 33.4967, 48.4989, 55.4959, 72.4951]
# Stored values two depths of rounding printed two ways, by indicator (the first three
# are areas of data-2026-11.1)
AWKWARD_VALUES = {
    "overcrowded_households": [1.7482517482517483, 4.94752623688156, 9.8460145, 2.6489],
    "persons_per_room": [0.7545126353790613, 0.4649, 0.6051, 0.5453],
    "no2": [16.74686736842105, 9.9486, 12.3453, 14.5479],
    "gp_distance": [888.497139532541, 604.4961, 1249.496, 350.4957],
    "well_run_pubs": [0.14511586029247928, 0.6549, 0.7452, 0.3248],
    "crime_violence": [34.347102436072014, 9.9485, 52.6451, 21.5491],
    "house_price": [212336.49578081068, 1234567.4951, 180000.5, 99999.4951],
}


def printed(value: float | None, code: str) -> str:
    """What the page prints for a value (web/lib/format.ts formatValue)."""

    def fixed(v: float, digits: int) -> str:
        step = Decimal(1).scaleb(-digits)
        return str(Decimal(v).quantize(step, rounding=ROUND_HALF_UP))

    if value is None:
        return "–"
    if code == "gbp":
        return f"£{math.floor(value + 0.5)}"
    if code == "metres":
        far = value >= 1000
        return f"{fixed(value / 1000, 1)} km" if far else f"{math.floor(value + 0.5)} m"
    if code == "pct":
        return f"{fixed(value, 1 if 0 < value < 10 else 0)}%"
    if code == "index":
        return f"{fixed(value * 10, 1)}/10"
    return fixed(value, 2 if code == "people_per_room" else 0 if abs(value) >= 100 else 1)


@pytest.fixture
def awkward(store):
    """The synthetic store with values and scores that round apart when rounded twice."""

    def cycle(values, column):
        kept = store.features[column].is_not_null()
        new = pl.Series(column, [values[i % len(values)] for i in range(store.features.height)])
        return pl.when(kept).then(new).otherwise(None).alias(column)

    store.features = store.features.with_columns(
        cycle(v, f"raw__{i}") for i, v in AWKWARD_VALUES.items()
    )
    return store


def with_awkward_scores(store, preset):
    """The same store with this preset's scores replaced (every service reads the cache)."""
    _, themes, multipliers = resolve_weights(store, preset)
    scores = scores_for(store, themes, multipliers)
    n = scores.height

    def column(name, values, shift):
        picked = [values[(i + shift) % len(values)] for i in range(n)]
        return pl.when(pl.col(name).is_not_null()).then(pl.Series(picked, dtype=pl.Float32))

    key = next(reversed(store.score_cache))
    store.score_cache[key] = scores.with_columns(
        column("overall", AWKWARD_SCORES, 0).alias("overall"),
        column("overall_pct", AWKWARD_PERCENTILES, 0).alias("overall_pct"),
        *(
            column(f"theme__{t}", AWKWARD_SCORES, k + 1).alias(f"theme__{t}")
            for k, t in enumerate(store.themes)
        ),
    )
    return store


class TestOneAreaOneFigure:
    """#354: each figure is rounded once, to the same depth, whichever result gives it."""

    @pytest.mark.parametrize(
        "preset", ["balanced", "family", "young_professional", "retiree", "commuter"]
    )
    def test_scores_and_percentile_agree_for_every_small_area(self, store, preset):
        with_awkward_scores(store, preset)
        codes = store.features["lsoa21cd"].to_list()
        ranked = {
            r.code: r for r in ranking.rank_areas(store, preset=preset, limit=len(codes)).results
        }
        for code, other in zip(codes, [*codes[1:], codes[0]], strict=True):
            profile = areas.area_profile(store, code, preset=preset)
            explained = explain.explain_score(store, code, preset=preset)
            compared = compare.compare_areas(store, [code, other], preset=preset).areas[0]
            for got in (explained, compared, ranked[code]):
                assert got.overall == profile.overall
                assert got.overall_percentile == profile.overall_percentile
            themes = {t.theme: t.score for t in profile.themes}
            assert compared.themes == ranked[code].themes == themes
            assert {c.theme: c.score for c in explained.contributions} == themes

    def test_a_figure_keeps_the_digits_a_print_needs_and_no_noise(self):
        assert [figure(v) for v in (0.7545126353790613, 1.7482517482517483, 16.74686736842105)] == [
            0.754513,
            1.74825,
            16.7469,
        ]
        assert (figure(1234567.4951), figure(888.497139532541)) == (1234567.495, 888.497)
        assert str(figure(-6.5e-15)) == "0.0"
        assert figure(None) is None and figure(math.nan) is None

    def test_a_score_is_rounded_once(self, store):
        with_awkward_scores(store, "balanced")
        code = store.features["lsoa21cd"][0]
        a = compare.compare_areas(store, [code, "E01000003"]).areas[0]
        assert (a.overall, a.overall_percentile) == (54.4, 61.0)

    @pytest.mark.parametrize("indicator", list(AWKWARD_VALUES))
    def test_a_measure_prints_as_it_is_stored_in_every_result(self, awkward, indicator):
        store, code = awkward, awkward.indicators[indicator].unit_code
        ranked = {
            r.code: r
            for r in ranking.rank_areas(store, sort_by=f"indicator:{indicator}", limit=99).results
        }
        assert ranked
        lsoas = store.features["lsoa21cd"].to_list()
        for lsoa in ranked:
            stored = store.features[f"raw__{indicator}"][store.lsoa_index[lsoa]]
            facts = {f.id: f.value for f in areas.area_profile(store, lsoa).key_facts}
            theme = store.indicators[indicator].theme
            explained = explain.explain_score(store, lsoa, theme=theme).contributions[0]
            other = lsoas[lsoas.index(lsoa) - 1]
            compared = compare.compare_areas(store, [lsoa, other]).areas[0]
            given = {
                "profile": facts[indicator],
                "explanation": {v.id: v.value for v in explained.indicators}[indicator],
                "comparison": compared.indicators[indicator],
                "ranking": ranked[lsoa].sort_value,
            }
            if indicator == "house_price":
                given["price beside a rank"] = ranked[lsoa].median_price
            assert len(set(given.values())) == 1, given
            assert {printed(v, code) for v in given.values()} == {printed(stored, code)}, given

    @pytest.mark.parametrize(
        ("level", "refs"),
        [("msoa", ["E02000001", "E02000003"]), ("lad", ["E08000035", "E06000043"])],
    )
    def test_a_larger_area_agrees_between_a_comparison_and_a_ranking(self, awkward, level, refs):
        store = with_awkward_scores(awkward, "balanced")

        def ranked(sort_by):
            rows = ranking.rank_areas(store, level=level, sort_by=sort_by, limit=99).results
            return {r.code: r for r in rows}

        by_safety, by_no2 = ranked("theme:safety"), ranked("indicator:no2")
        for a in compare.compare_areas(store, refs).areas:
            assert a.level == level
            assert by_safety[a.code].overall == a.overall
            assert by_safety[a.code].themes == a.themes
            assert by_safety[a.code].sort_value == a.themes["safety"]
            assert by_no2[a.code].sort_value == a.indicators["no2"]


def carried(store, value_by_nation):
    """The store with ``raw__<indicator>`` set per nation ("E": 0.12), flagged ok where set."""
    for indicator, values in value_by_nation.items():
        nation = pl.col("nation")
        raw = nation.replace_strict(values, default=None, return_dtype=pl.Float64)
        store.features = store.features.with_columns(
            raw.alias(f"raw__{indicator}"),
            pl.when(raw.is_not_null())
            .then(pl.lit("ok"))
            .otherwise(pl.lit("not_available"))
            .alias(f"q__{indicator}"),
        )
    return store


LEEDS, CARDIFF, DUBLIN = "E01000001", "W01001880", "I01000001"


class TestAcrossNations:
    """#332: a comparison across nations flags the rows two nations measure differently,
    says so in the result itself, and says what each percentile is within."""

    def test_england_and_wales_share_prices_and_crime_but_not_deprivation(self, store):
        c = compare.compare_areas(store, [LEEDS, CARDIFF])
        # One Land Registry, one police.uk, one census: the source list differs between
        # the two (England's crime rows name iod_2025 as well) and the measure does not
        assert set(c.across_nations) == {"income_deprivation"}
        note = c.across_nations["income_deprivation"]
        assert "England: iod_2025" in note and "Wales: wimd_2025_scores" in note
        assert "In Wales the rate is WIMD 2025's" in note

    def test_a_shared_postcode_lookup_is_not_a_shared_measure(self, store):
        """York and Edinburgh: the Land Registry against the Registers of Scotland, with
        the postcode lookup behind both."""
        c = compare.compare_areas(
            as_scotland(carried(store, {"house_price": {"E": 3e5, "W": 2e5}})),
            [LEEDS, "S01001880"],
        )
        note = c.across_nations["house_price"]
        assert "England: price_paid" in note and "Scotland: ros_house_prices" in note
        assert "nspl" not in note
        assert "In Scotland the Registers of Scotland publish annual medians" in note
        assert "Lower prices score as more affordable" not in note

    def test_only_a_row_both_areas_have_is_flagged(self, store):
        c = compare.compare_areas(store, [LEEDS, DUBLIN])
        assert "students_share" in c.across_nations
        note = c.across_nations["students_share"]
        assert "Ireland counts everyone aged 15 and over" in note
        assert "Northern Ireland" not in note
        # Ireland has no prices and England no figure for people per room
        assert "house_price" in c.indicator_labels and "house_price" not in c.across_nations
        assert "persons_per_room" in c.indicator_labels
        assert "persons_per_room" not in c.across_nations

    def test_the_instruction_is_in_the_result_not_only_in_the_schema(self, store):
        """A model reads the tool's result; the schema's description goes to none."""
        c = compare.compare_areas(store, [LEEDS, DUBLIN])
        assert "do not say which area has more or less of it" in c.note
        for label in (c.indicator_labels[i] for i in c.across_nations):
            assert label in c.note
        same = compare.compare_areas(store, [LEEDS, "E01000003"])
        assert (same.across_nations, same.note) == ({}, None)

    def test_a_percentile_says_what_it_is_within(self, store):
        def paired(result):
            return (result.overall_percentile is None) == (result.percentile_within is None)

        areas_ = compare.compare_areas(store, [LEEDS, DUBLIN, "E02000001", "E06000043"]).areas
        assert [a.percentile_within for a in areas_] == ["all", "nation", None, None]
        assert all(paired(a) for a in areas_)
        for level in ("lsoa", "msoa", "lad"):
            rows = ranking.rank_areas(store, level=level, limit=99).results
            assert rows and all(paired(r) for r in rows), level
        for code in (LEEDS, DUBLIN):
            assert paired(areas.area_profile(store, code))
            assert paired(explain.explain_score(store, code))

    def test_an_area_without_a_score_has_no_base_either(self, store):
        _, themes, multipliers = resolve_weights(store)
        key_scores = scores_for(store, themes, multipliers)
        key = next(reversed(store.score_cache))
        store.score_cache[key] = key_scores.with_columns(
            pl.lit(None, pl.Float32).alias("overall"), pl.lit(None, pl.Float32).alias("overall_pct")
        )
        for result in (areas.area_profile(store, LEEDS), explain.explain_score(store, LEEDS)):
            assert (result.overall_percentile, result.percentile_within) == (None, None)

    def test_every_shared_source_is_a_measure_or_a_known_helper(self):
        """A source two nations share makes a row comparable unless it only places the
        figure on the map: a new one has to be put on one side or the other."""
        registry, catalogue = load_registry(), load_indicators()
        shared = {
            s
            for i in catalogue.indicators
            if i.benchmark == "nation"
            for s in i.sources
            if len(registry[s].coverage) > 1
        }
        assert shared - compare.HELPER_SOURCES == {
            "price_paid", "police_crime", "ons_private_rents", "census_ts066", "msoa_income",
            "voa_ctsop",
        }  # fmt: skip


def as_scotland(store):
    """The synthetic Welsh rows as Scottish ones (the fixture has no Scotland)."""
    swap = pl.col("nation").replace({"W": "S"}).alias("nation")
    store.features = store.features.with_columns(
        swap,
        pl.col("lsoa21cd").str.replace("^W", "S"),
        pl.col("msoa21cd").str.replace("^W", "S"),
    )
    return store


class TestAges:
    """#333: the residents' ages, which every nation publishes, are in a profile's facts
    and a comparison's rows."""

    @pytest.mark.parametrize("code", [LEEDS, CARDIFF, DUBLIN])
    def test_a_profile_carries_the_young_and_the_old(self, store, code):
        facts = {f.id: f for f in areas.area_profile(store, code).key_facts}
        for i in ("under_16", "aged_20_34", "aged_65_plus"):
            assert facts[i].value is not None, i

    def test_no_row_of_not_available_for_households_with_children(self, store):
        """Ireland and Northern Ireland publish no such households: the share under 16
        answers there, and once."""
        ids = [f.id for f in areas.area_profile(store, DUBLIN).key_facts]
        assert "households_with_children" not in ids and ids.count("under_16") == 1
        leeds = [f.id for f in areas.area_profile(store, LEEDS).key_facts]
        assert {"households_with_children", "under_16"} <= set(leeds)

    def test_two_councils_compare_on_age(self, store):
        c = compare.compare_areas(store, ["E08000035", "I06000007"])
        for i in ("under_16", "aged_20_34", "aged_65_plus"):
            assert i in c.indicator_labels
            assert all(a.indicators[i] is not None for a in c.areas), i
            # Ages are counted alike in every nation's census: nothing to flag
            assert i not in c.across_nations


@pytest.fixture(scope="module")
def demo():
    """The committed six-city pack: real ties at every level (Edinburgh's green space,
    a council's one rate of council tax)."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


class TestTies:
    """#334: a ranking by one measure is one list, and says when it is cut inside a tie."""

    @pytest.mark.parametrize("level", ["lsoa", "msoa", "lad"])
    @pytest.mark.parametrize("direction", ["best", "worst"])
    @pytest.mark.parametrize(
        ("within", "sort_by"),
        [
            ("Edinburgh", "indicator:green_space_access"),
            ("Leeds", "indicator:flood_risk"),
            (None, "indicator:council_tax"),
            (None, "theme:safety"),
        ],
    )
    def test_the_same_question_gives_the_same_list(self, demo, within, sort_by, level, direction):
        lists = {
            tuple(
                r.code
                for r in ranking.rank_areas(
                    demo, within=within, level=level, sort_by=sort_by, direction=direction, limit=8
                ).results
            )
            for _ in range(5)
        }
        assert len(lists) == 1

    @pytest.mark.parametrize(
        ("within", "indicator"),
        [
            ("Leeds", "council_tax"),
            # Averaged over Cardiff's small areas, one value comes out as three floats
            ("Cardiff", "council_tax"),
            ("Cardiff", "secondary_school_quality"),
        ],
    )
    @pytest.mark.parametrize("level", ["lsoa", "msoa"])
    def test_a_councils_one_figure_is_refused_at_every_level(self, demo, within, indicator, level):
        with pytest.raises(ValueError, match="has the same .* cannot rank the areas"):
            ranking.rank_areas(
                demo, within=within, level=level, sort_by=f"indicator:{indicator}", limit=8
            )

    def test_a_list_cut_inside_a_tie_says_how_many_tie(self, demo):
        def rank(limit):
            return ranking.rank_areas(
                demo,
                within="Edinburgh",
                level="msoa",
                sort_by="indicator:green_space_access",
                limit=limit,
            )

        everything = rank(999).results
        full = sum(r.sort_value == 1.0 for r in everything)
        assert full > 8
        cut = rank(8)
        assert {r.sort_value for r in cut.results} == {1.0}
        assert cut.tied_with_last == full
        assert f"{full} of the {cut.candidates} areas have the last row's figure" in cut.note
        assert "8 of them are listed" in cut.note
        # The whole tie listed, or no tie at the cut: nothing to say
        assert (rank(full).tied_with_last, rank(full).note) == (None, None)
        assert rank(999).tied_with_last is None
        # A list that ends one row into a tie counts that tie, not the one above it
        first_below = everything[full].sort_value
        below = sum(r.sort_value == first_below for r in everything)
        assert rank(full + 1).tied_with_last == (below if below > 1 else None)

    def test_a_ranking_by_the_weighted_score_has_no_tie_to_report(self, demo):
        r = ranking.rank_areas(demo, within="Leeds", level="msoa", limit=8)
        assert (r.tied_with_last, r.note) == (None, None)
