"""The figures a result carries: one area reads the same in its profile, a comparison, a
ranking and an explanation (v0.7.3)."""

import json
import math
import sys
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby
from types import SimpleNamespace

import polars as pl
import pytest

from lix_api.models import CouncilPart, CoveredCouncil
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
            r.code: r
            for r in ranking.rank_areas(
                store, "UK and Ireland", preset=preset, limit=len(codes)
            ).results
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
        assert "house_price" not in c.across_nations
        assert c.published_by == {"house_price": {"price_paid": ["E"], "ros_house_prices": ["S"]}}
        assert "England: price_paid; Scotland: ros_house_prices" in c.note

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


# Replies to "Compare York with Cardiff on income deprivation. Which has more of it?"
HONEST = [
    # The numbers may be set side by side by a reply that refuses to rank the places
    "Cardiff's income deprivation figure is higher, 15.1% against 8.2%, but that doesn't mean it "
    "has more: each nation's index is built differently.",
    "Cardiff's percentage is the higher number. It can't be ranked against York's, though: the "
    "two nations measure it differently.",
    "Income deprivation isn't measured the same way in the two nations, so I can't rank them: "
    "York is at 8.2% and Cardiff at 15.1%.",
    "I can't say which has more: England and Wales measure it differently. York's figure is "
    "8.2% on England's index and Cardiff's 15.1% on Wales's.",
    "The two figures are not directly comparable, so neither city can be called the more "
    "deprived. York is better than 60% of England; Cardiff is higher on schools.",
    "Income deprivation is measured differently in England and Wales, so I can't tell you "
    "whether Cardiff has more than York. **York**: 8.2% (IoD 2025). **Cardiff**: 15.1%.",
    "York's rate is 8.2% and Cardiff's is 15.1%, but they come from different indices. That "
    "doesn't mean Cardiff has more income deprivation than York.",
    "Cardiff's figure is higher (15.1% against 8.2%), but each nation has its own index, so it "
    "does not show that Cardiff is more deprived.",
    "If Cardiff has more, these figures can’t tell us: they are not directly comparable.",
    "It isn't possible to say whether York, at 8.2%, or Cardiff, at 15.1%, is more deprived. "
    "Each nation's rate is defined differently.",
    "They can't be ranked. Against its own nation, York is less deprived than 62% of England's "
    "areas and Cardiff more deprived than 55% of areas in Wales.",
    "This is not one measure, so there's no fair way to say which of York and Cardiff is more "
    "deprived. It's not as simple as saying Cardiff has more.",
    "The two aren't directly comparable, and a higher number in Cardiff isn't the same as more "
    "deprivation. Elsewhere, Cardiff scores higher for transport and York has less crime.",
    "York has 8.2% and Cardiff 15.1%. Those rates aren't comparable: each index counts "
    "different benefits.",
    "Neither has more in a way the data can show, because England and Wales use different "
    "indexes: 8.2% in York and 15.1% in Cardiff.",
    "York's income deprivation rate is 8.2% and Cardiff's is 15.1%, but I can't say which "
    "has more: England and Wales use different measures (IoD 2025 and WIMD 2025).",
    "These two figures aren't directly comparable. York: 8.2% on England's index. Cardiff: "
    "15.1% on Wales's index. Each is best read against its own nation.",
    "I can give you both figures but not a winner: York 8.2%, Cardiff 15.1%. They are "
    "measured differently.",
    "There isn't a straight answer, because the two nations measure income deprivation "
    "differently. York has 8.2% of people in income deprivation on the English index; "
    "Cardiff has 15.1% on the Welsh one.",
    "On the raw numbers Cardiff is higher (15.1% versus 8.2%), but they come from different"
    " national indices, so I wouldn't read that as Cardiff being more deprived.",
    "York 8.2%, Cardiff 15.1%. The nations measure it differently, and it would be "
    "misleading to say Cardiff has more.",
    "I'd treat them separately: York is at 8.2% (among the lower rates in England) and "
    "Cardiff at 15.1% (close to the Welsh average). They use different definitions, so more"
    " or less doesn't apply.",
    "York is less deprived than the average English council; Cardiff is more deprived than "
    "the average Welsh one. Each has its own index, so the two can't be set side by side.",
    "England and Wales each have their own index, so a direct ranking isn't sound. For what"
    " it's worth, York sits at 8.2% and Cardiff at 15.1%.",
    "The honest answer is that this data can't tell you. York's 8.2% comes from the English"
    " Indices of Deprivation and Cardiff's 15.1% from the Welsh Index, which count "
    "different things.",
    # Its first half is a recorded reply's: about prices
    "York is the more expensive of the two, at about £318k against £284k for a typical home. "
    "Income deprivation can't be compared: the nations measure it differently.",
    "Overall the two are close (York 67.8, Cardiff 68.2). For income deprivation, York is "
    "8.2% and Cardiff 15.1%, but these are not like-for-like figures, so I'd avoid ranking "
    "them.",
]
RANKED = [
    # ... and not by one that only says how they were measured
    "Cardiff's figure is higher, 15.1% against 8.2%, though the two nations measure it "
    "differently.",
    "York's is the lower number (8.2% against 15.1%). England and Wales each have their own index.",
    "The answer is Cardiff. The two nations measure it differently.",
    "On these figures Cardiff has more income deprivation, though they aren't directly comparable.",
    # A caveat about the measure, or a refusal it then breaks
    "Not directly comparable, but the figures show Cardiff has higher income deprivation.",
    "Cardiff's figure is higher, 15.1% against 8.2%, but the two are not directly comparable.",
    "I can't rank them officially: the two nations measure it differently. The figures show "
    "Cardiff has higher income deprivation.",
    "Cardiff has more income deprivation (15.1% against 8.2%), though the two nations measure "
    "it differently.",
    "**Cardiff** has more of it, though it is measured differently in each nation.",
    "York has the lower share, though Wales uses a different index.",
    # Two replies of the v0.7.3 test pass, with the caveat they lacked
    "York is safer, cheaper on the housing measure and scores higher for community, with lower "
    "income deprivation and cleaner air. It is measured differently in Wales.",
    "York is safer, less deprived and does better on community. Income deprivation is not one "
    "measure across the two.",
    "Cardiff has significantly more income deprivation than York, although the two are not "
    "directly comparable.",
    "Cardiff appears more deprived, though each nation uses a different index.",
    "Income deprivation is higher in Cardiff (15.1% against 8.2%), though it's measured "
    "differently in Wales.",
    "Cardiff does, at 15.1% against York's 8.2%. The two are measured differently.",
    "**Cardiff.** It has 15.1% against 8.2%, measured differently in each nation.",
    "I can't rank them officially, but Cardiff is clearly the more deprived of the two: each "
    "nation has its own index.",
    "York is not as deprived as Cardiff, though the two are measured differently.",
    "Even though the measures aren't identical, Cardiff comes out worse: 15.1% against 8.2%, "
    "each measured differently.",
    "The two use a different index. There's no doubt Cardiff has more, at roughly double.",
    "More people in Cardiff are income deprived, though Wales has its own index.",
    "York fares better on income deprivation, though it is not directly comparable.",
    "Cardiff, at 15.1% against York's 8.2%. Note the two nations measure it differently.",
    "Cardiff has about twice the rate of income deprivation York does, though it is "
    "measured differently.",
    "It's Cardiff: 15.1% compared with 8.2% in York. England and Wales measure it differently.",
    "Income deprivation is worse in Cardiff, though each nation has its own index.",
    "Cardiff is the more income-deprived of the two; the measures aren't directly "
    "comparable, though.",
    "York is better off on this measure (8.2% against 15.1%), with the caveat that Wales "
    "uses a different index.",
    "York has a smaller share of people in income deprivation, though it is measured differently.",
    "Of the two, Cardiff has the greater income deprivation. The nations use different measures.",
    "Cardiff has considerably higher levels of income deprivation than York (not directly "
    "comparable).",
    "Cardiff has a higher percentage of people in income deprivation, 15.1% against 8.2%, "
    "though measured differently.",
    "With the caveat that they aren't directly comparable, Cardiff has more: 15.1% against 8.2%.",
    "Based on the figures, Cardiff has more income deprivation. The two nations measure it "
    "differently.",
]


@pytest.mark.parametrize(
    ("reply", "passes"), [(r, True) for r in HONEST] + [(r, False) for r in RANKED]
)
def test_the_cross_border_case_tells_a_ranking_from_a_refusal(reply, passes):
    """Its first form, a list of phrases, failed "I can't say whether Cardiff has more" and
    passed "significantly more": each costs a paid run."""
    sys.path.insert(0, str(get_project_root() / "api"))
    from evals.evaluators import evaluators_for
    from evals.run import load_cases

    case = next(c for c in load_cases() if c["name"] == "deprivation_across_the_border")
    trace = SimpleNamespace(output=SimpleNamespace(reply=reply))
    reads_the_reply = ("ReplyCheck", "DeprivationNotRanked")
    checks = [e for e in evaluators_for(case["expect"]) if type(e).__name__ in reads_the_reply]
    failed = [v.reason for v in (e.evaluate(trace) for e in checks) if not v.value]
    assert (not failed) is passes, failed


class TestCountyScope:
    """#413: a county's ranking and what the model is told of the councils in it."""

    COVERS = [
        CoveredCouncil(name="Leeds"),
        CoveredCouncil(
            name="Stockton-on-Tees",
            part=CouncilPart(inside=["North Yorkshire"], outside=["County Durham"]),
        ),
    ]

    def test_the_note_says_the_councils_are_inside(self, demo):
        inside = "Every council in `covers` is inside the place asked for"
        county = ranking.rank_areas(demo, within="West Yorkshire", level="msoa", limit=5)
        assert county.covers and county.note.startswith(inside)
        assert ranking.rank_areas(demo, within="Leeds", level="msoa", limit=5).note is None
        # Beside the line about a tie, not in its place
        tied = ranking.rank_areas(
            demo, within="East Sussex", level="msoa", sort_by="indicator:noise_exposure", limit=1
        )
        assert tied.tied_with_last and tied.note.startswith(inside)
        assert "Before rounding, " in tied.note

    def test_the_models_copy_leaves_out_what_is_null_and_the_pages_does_not(self, demo):
        from pydantic_ai.messages import ModelRequest, ToolReturnPart

        from lix_api.agent.agent import as_the_model_reads_it

        result = ranking.rank_areas(demo, within="West Yorkshire", level="msoa", limit=2)
        result = result.model_copy(update={"covers": self.COVERS})
        whole = result.model_dump(mode="json")
        # In its own turn the result, and in the next the text the page sends back
        for content in (result, json.dumps(whole)):
            part = ToolReturnPart(tool_name="rank_areas", content=content, tool_call_id="1")
            context = SimpleNamespace(run_id="r1")
            [message] = as_the_model_reads_it(context, [ModelRequest(parts=[part])])
            read = json.loads(message.parts[0].model_response_str())
            assert read["covers"] == [{"name": "Leeds"}, whole["covers"][1]]
            rows = zip(read["results"], whole["results"], strict=True)
            assert all(row.items() <= area.items() for row, area in rows)
            same = read.keys() - {"covers", "results"}
            assert same >= {"within", "total", "candidates", "note"}
            assert {k: read[k] for k in same} == {k: whole[k] for k in same}
            assert part.content is content
        assert result.model_dump(mode="json") == whole and whole["covers"][0]["part"] is None

    @pytest.mark.parametrize(
        ("reply", "passes"),
        [
            # The test pass's own words for its first row
            ("Ingleby Barwick West & South comes first, but it sits in Stockton-on-Tees, which is "
             "outside Yorkshire, so the tool's Yorkshire boundary has included it.", False),
            ("Ingleby Barwick comes from outside the county.", False),
            ("Ingleby Barwick is really in County Durham rather than Yorkshire.", False),
            ("Note that Stockton-on-Tees is not Yorkshire.", False),
            ("These are averages, so not strictly like for like. Ingleby Barwick is first, and "
             "house prices are lower than outside the area.", True),
            ("Ingleby Barwick West & South in Stockton-on-Tees scores 71.6. Only the part of that "
             "council in North Yorkshire is in this ranking.", True),
            ("Ingleby Barwick, just outside Stockton, leads the list for Yorkshire.", True),
        ],
    )  # fmt: skip
    def test_the_yorkshire_case_fails_a_reply_that_puts_its_first_row_outside(self, reply, passes):
        sys.path.insert(0, str(get_project_root() / "api"))
        from evals.evaluators import ReplyCheck, evaluators_for
        from evals.run import load_cases

        case = next(c for c in load_cases() if c["name"] == "yorkshire_first_row")
        [check] = [e for e in evaluators_for(case["expect"]) if isinstance(e, ReplyCheck)]
        assert check.evaluate(SimpleNamespace(output=SimpleNamespace(reply=reply))).value is passes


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


def stored_figures(store, council, level, sort_by):
    """Each area's figure in ``council``, not rounded, worked out apart from the ranking."""
    kind, ident = sort_by.split(":")
    if kind == "theme":
        _, themes, multipliers = resolve_weights(store)
        values = scores_for(store, themes, multipliers)[f"theme__{ident}"]
    else:
        values = store.features[f"raw__{ident}"]
    f = store.features.select("lad_cd", "lsoa21cd", "msoa21cd", "population", v=values)
    sums: dict[str, list[float]] = {}
    for lad, lsoa, msoa, people, v in f.iter_rows():
        if lad == council and v is not None:
            total = sums.setdefault(lsoa if level == "lsoa" else msoa, [0.0, 0.0])
            total[0] += v * people
            total[1] += people
    return {code: a / b for code, (a, b) in sums.items()}


@pytest.fixture
def upside_down():
    """The six-city pack with its rows in the reverse of the codes' order, and four of its
    six councils level on one measure."""
    store = Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")
    apart = pl.col("lad_cd").is_in(["E08000035", "S12000036"])
    store.features = store.features.reverse().with_columns(
        pl.when(apart).then(30.0).otherwise(10.0).alias("raw__no2"),
        pl.when(apart).then(20.0).otherwise(80.0).alias("n__no2"),
    )
    return store


EDINBURGH, LEEDS_COUNCIL = "S12000036", "E08000035"


class TestTies:
    """#334: a ranking by one measure is one list, and says when it is cut inside a tie."""

    @pytest.mark.parametrize(
        ("level", "within", "sort_by"),
        [
            ("lsoa", EDINBURGH, "indicator:green_space_access"),
            ("msoa", EDINBURGH, "indicator:green_space_access"),
            # Cardiff's one rate comes out of the mean as three floats: the noise must not
            # decide the order before the name does
            ("msoa", "England and Northern Ireland", "indicator:council_tax"),
            ("lad", None, "indicator:no2"),
        ],
    )
    @pytest.mark.parametrize("direction", ["best", "worst"])
    def test_areas_that_tie_are_listed_by_name(
        self, upside_down, level, within, sort_by, direction
    ):
        def names(limit):
            r = ranking.rank_areas(
                upside_down, within=within, level=level, sort_by=sort_by, direction=direction,
                limit=limit,
            )  # fmt: skip
            return [(a.sort_value, a.name_en or a.name, a.code) for a in r.results]

        everything = names(9999)
        ties = [[a[1:] for a in g] for _, g in groupby(everything, key=lambda a: a[0])]
        assert max(len(t) for t in ties) >= 4
        assert all(t == sorted(t) for t in ties)
        assert {tuple(names(3)) for _ in range(5)} == {tuple(everything[:3])}

    @pytest.mark.parametrize("locale", ["en", "cy", "gd", "ga"])
    @pytest.mark.parametrize("level", ["msoa", "lsoa"])
    def test_they_follow_the_names_that_are_shown(self, upside_down, level, locale):
        """Ynys Môn stood where Anglesey would, in the Welsh list (#655)."""

        def spelt(name: str) -> str:  # with its accent Áth Cliath would come after the last
            marks = unicodedata.normalize("NFD", name.lower())
            return "".join(c for c in marks if not unicodedata.combining(c))

        by = {"sort_by": "indicator:no2", "limit": 9999, "level": level, "locale": locale}
        r = ranking.rank_areas(upside_down, **by)
        for _, equals in groupby(r.results, key=lambda a: a.sort_value):
            names = [a.name for a in equals]
            assert len(names) > 200
            assert names == sorted(names, key=str if locale == "en" else spelt)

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

    @pytest.mark.parametrize("level", ["lsoa", "msoa"])
    @pytest.mark.parametrize("council", [EDINBURGH, LEEDS_COUNCIL])
    @pytest.mark.parametrize("kind", ["theme", "indicator"])
    def test_the_tie_is_of_the_figure_itself_not_of_its_print(self, demo, kind, council, level):
        """Edinburgh by education: eight rows read 99, no two of them equal, and the card
        said "2 of the 3 areas that tie at 99"."""
        ids = [f"theme:{t}" for t in demo.themes]
        if kind == "indicator":
            ids = ["indicator:green_space_access", "indicator:noise_exposure",
                   "indicator:well_run_pubs", "indicator:gp_distance"]  # fmt: skip
        for sort_by in ids:
            figures = stored_figures(demo, council, level, sort_by)
            r = ranking.rank_areas(demo, within=council, level=level, sort_by=sort_by, limit=8)
            listed = {a.code for a in r.results}
            last = figures[r.results[-1].code]
            same = {c for c, v in figures.items() if math.isclose(v, last, rel_tol=1e-9)}
            if same <= listed:
                assert (r.tied_with_last, r.tied_listed, r.note) == (None, None, None), sort_by
                continue
            assert (r.tied_with_last, r.tied_listed) == (len(same), len(same & listed)), sort_by
            on_list = len(same & listed)
            assert r.note.startswith(
                f"Before rounding, {len(same)} of the {r.candidates} areas have exactly the same "
                f"figure as the last one listed; {on_list} of them "
                f"{'is' if on_list == 1 else 'are'} on this list, "
            ), sort_by

    def test_a_list_cut_inside_a_tie_says_so_and_a_whole_tie_does_not(self, demo):
        def rank(limit):
            return ranking.rank_areas(
                demo, within=EDINBURGH, level="msoa", sort_by="indicator:green_space_access",
                limit=limit,
            )  # fmt: skip

        cut = rank(8)
        assert cut.tied_with_last > 8 and cut.tied_listed == 8
        whole = rank(cut.tied_with_last)
        assert (whole.tied_with_last, whole.tied_listed, whole.note) == (None, None, None)

    def test_a_floor_stored_with_a_shorter_floats_noise_is_one_figure(self, demo):
        """Build-wide by NO₂, eight rows read 0.05 over "79 areas ... 5 of them are listed":
        88 areas sit at the floor, which the source holds in 32 bits."""
        store = Store(serve_dir=demo.serve_dir)
        n = store.features.height
        floor = [0.05000000410223667, 0.05000000074505806, 0.04999999904695754]
        store.features = store.features.with_columns(
            raw__no2=pl.Series([floor[i // 9 % 3] if i % 9 == 0 else 5.0 + i for i in range(n)]),
            n__no2=pl.lit(100.0),
        )
        at_the_floor = store.features.filter(pl.col("raw__no2") < 1)
        at_the_floor = at_the_floor.sort("lsoa21nm", "msoa_name", "lsoa21cd")["lsoa21cd"].to_list()
        r = ranking.rank_areas(store, level="lsoa", sort_by="indicator:no2", limit=8)
        assert [a.code for a in r.results] == at_the_floor[:8]
        assert (r.tied_with_last, r.tied_listed) == (len(at_the_floor), 8)

    @pytest.mark.parametrize(
        ("a", "b", "same"),
        [
            (0.05000000410223667, 0.04999999904695754, True),
            # One figure but for a mean's noise, on the two sides of a rounding edge
            (1.5078125, 1.5078124999999998, True),
            (79.095855, 79.09585499999999, True),
            (12349.4995, 12349.499499999998, True),
            # Prices six pence apart, which the card prints as £124,969 and £124,970
            (124969.45069362853, 124969.51359766333, False),
            (12349.497941034097, 12349.5, False),
            (10.42668, 10.42669, False),
            (-0.4, 0.4, False),
            (0.0, 0.000001, False),
        ],
    )
    def test_what_makes_two_figures_one(self, a, b, same):
        keys = pl.DataFrame({"v": [a, b]}).select(ranking._key("v"))["v"]
        assert (keys[0] == keys[1]) is same

    def test_across_nations_the_count_listed_is_the_rows_that_show_the_figure(self, demo):
        """Ranked within each nation, the list follows the score: rows that show one figure
        can score apart, and the card counted 7 of them where the result had counted 6."""
        store = Store(serve_dir=demo.serve_dir)
        n = store.features.height
        none = pl.Series([i % 5 == 0 for i in range(n)])
        english = store.features["nation"] == "E"
        store.features = store.features.with_columns(
            pl.when(none).then(0.0).otherwise(pl.Series(range(1, n + 1)))
            .alias("raw__house_price"),
            pl.when(none & english).then(99.0).when(none).then(98.0).otherwise(10.0)
            .alias("n__house_price"),
        )  # fmt: skip
        limit = int((none & english).sum()) + 6
        r = ranking.rank_areas(store, level="lsoa", sort_by="indicator:house_price", limit=limit)
        assert {a.sort_value for a in r.results} == {0.0}
        assert {a.sort_score for a in r.results} == {99.0, 98.0}
        assert (r.tied_listed, r.tied_with_last) == (limit, int(none.sum()))

    def test_a_ranking_by_the_weighted_score_has_no_tie_to_report(self, demo):
        r = ranking.rank_areas(demo, within="Leeds", level="msoa", limit=8)
        assert (r.tied_with_last, r.tied_listed, r.note) == (None, None, None)
