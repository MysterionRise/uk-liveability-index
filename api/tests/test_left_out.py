"""A theme's score that is without one of the theme's measures says which (#524)."""

import json
from pathlib import Path

import polars as pl
import pytest

from lix_api.agent.brief import as_read
from lix_api.services.areas import area_profile
from lix_api.services.compare import compare_areas
from lix_api.services.explain import explain_score
from lix_api.services.ranking import rank_areas
from lix_api.store import Store
from lix_core.paths import get_project_root

GP = "Distance to nearest GP practice"
SAY_SO = ": no figure there. Say so where you give it."


@pytest.fixture
def no_gp(store):
    """The synthetic store with no GP on the map around Rathmines 002, one of the two small
    areas of its neighbourhood, and around all of Dalkey: what OpenStreetMap leaves in
    Portlaoise."""
    here = pl.col("lsoa21cd").is_in(["I01000002", "I01000003"])

    def without(column: str, value: str | None = None) -> pl.Expr:
        return pl.when(here).then(pl.lit(value)).otherwise(pl.col(column)).alias(column)

    store.features = store.features.with_columns(
        without("raw__gp_distance"), without("n__gp_distance"), without("q__gp_distance", "missing")
    )
    store.score_cache.clear()
    return store


def gaps(profile) -> dict[str, list[str]]:
    return {t.theme: t.left_out for t in profile.themes if t.left_out}


def test_a_profile_names_the_measure_that_a_score_is_without(no_gp):
    dalkey = area_profile(no_gp, "I01000003")
    assert gaps(dalkey) == {"health": ["gp_distance"]}
    assert next(t for t in dalkey.themes if t.theme == "health").score is not None
    # Its nation has no crime of police.uk's kind, no rail and no prices for anybody: those
    # are in none of its scores, and the flags say so
    assert gaps(area_profile(no_gp, "I01000001")) == {}
    assert gaps(area_profile(no_gp, "W01001880")) == {}


def test_a_theme_without_a_score_leaves_nothing_out(no_gp):
    of_health = [f"n__{i.id}" for i in no_gp.scored if i.theme == "health"]
    no_gp.features = no_gp.features.with_columns(
        pl.when(pl.col("lsoa21cd") != "I01000003").then(pl.col(c)).alias(c) for c in of_health
    )
    no_gp.score_cache.clear()
    dalkey = area_profile(no_gp, "I01000003")
    assert next(t for t in dalkey.themes if t.theme == "health").score is None
    assert gaps(dalkey) == {}
    compared = compare_areas(no_gp, ["I01000003", "E01000001"])
    assert [a.left_out for a in compared.areas] == [{}, {}]
    assert [
        c.left_out for c in explain_score(no_gp, "I01000003", theme="health").contributions
    ] == [[]]


def test_a_measure_that_the_weights_switch_off_is_not_left_out(no_gp):
    """Nor in the explanation, which named it from its list of measures: the card and the
    comparison did not, for the same weights."""
    for weights, gone in (({"gp_distance": 0}, []), ({"gp_quality": 0}, ["gp_distance"])):
        dalkey = area_profile(no_gp, "I01000003", indicator_weights=weights)
        assert gaps(dalkey) == ({"health": gone} if gone else {})
        compared = compare_areas(no_gp, ["Dalkey", "Headingley"], indicator_weights=weights)
        assert [list(a.left_out) for a in compared.areas] == [gone, []]
        explained = explain_score(no_gp, "I01000003", indicator_weights=weights)
        assert {c.theme: c.left_out for c in explained.contributions if c.left_out} == gaps(dalkey)
        for tool, result in (("explain_score", explained), ("compare_areas", compared)):
            assert ("left_out" in (as_read(tool, result, no_gp) or {})) is bool(gone), tool


def test_a_comparison_gives_the_share_of_the_residents(no_gp):
    people = dict(zip(no_gp.features["lsoa21cd"], no_gp.features["population"], strict=True))
    part = people["I01000002"] / (people["I01000001"] + people["I01000002"])
    compared = compare_areas(no_gp, ["Dalkey", "Rathmines", "Headingley"])
    assert [a.left_out for a in compared.areas] == [
        {"gp_distance": 1.0},
        {"gp_distance": round(part, 2)},
        {},
    ]


def test_a_few_streets_of_a_council_are_not_worth_a_line(no_gp):
    nearly_all = pl.when(pl.col("lsoa21cd") == "I01000001").then(100_000)
    no_gp.features = no_gp.features.with_columns(
        nearly_all.otherwise(pl.col("population")).alias("population")
    )
    no_gp.score_cache.clear()
    assert compare_areas(no_gp, ["Rathmines", "Headingley"]).areas[0].left_out == {}
    assert gaps(area_profile(no_gp, "I01000002")) == {"health": ["gp_distance"]}


def listed(result) -> dict[str, dict[str, float]]:
    return {r.code: r.left_out for r in result.results}


@pytest.mark.parametrize("sort_by", ["overall", "theme:health"])
def test_a_ranking_gives_each_row_what_its_score_is_without(no_gp, sort_by):
    """All ten best small areas of Laois for health had no distance to a GP (#536)."""
    rows = listed(rank_areas(no_gp, within="Ireland", sort_by=sort_by))
    assert rows == {
        "I01000001": {},
        "I01000002": {"gp_distance": 1.0},
        "I01000003": {"gp_distance": 1.0},
    }
    # A neighbourhood and a council have the share that a comparison gives
    for level, names in (("msoa", ["Dalkey", "Rathmines"]), ("lad", ["Dublin City"])):
        rows = listed(rank_areas(no_gp, within="Ireland", level=level, sort_by=sort_by))
        for area in compare_areas(no_gp, [*names, "Leeds"]).areas[:-1]:
            assert area.left_out and rows[area.code] == area.left_out, area.name


def test_a_ranking_names_what_each_theme_is_without(no_gp):
    """One theme's gap doesn't take the place of another's, and a theme without any score is in
    no overall."""
    dalkey = pl.col("lsoa21cd") == "I01000003"

    def blank(*columns: str) -> dict[str, float]:
        no_gp.features = no_gp.features.with_columns(
            pl.when(~dalkey).then(pl.col(c)).alias(c) for c in columns
        )
        no_gp.score_cache.clear()
        return listed(rank_areas(no_gp, within="Ireland"))["I01000003"]

    assert blank("n__no2") == {"gp_distance": 1.0, "no2": 1.0}
    assert blank(*(f"n__{i.id}" for i in no_gp.scored if i.theme == "health")) == {"no2": 1.0}


def test_a_tenth_of_the_residents_is_worth_a_line(no_gp):
    """One in nine, and one in eleven."""
    for others, share in ((8, {"gp_distance": 0.11}), (10, {})):
        people = {"I01000001": others * 1000, "I01000002": 1000}
        no_gp.features = no_gp.features.with_columns(
            pl.col("lsoa21cd")
            .replace_strict(people, default=pl.col("population"), return_dtype=pl.Int64)
            .alias("population")
        )
        no_gp.score_cache.clear()
        assert compare_areas(no_gp, ["Rathmines", "Headingley"]).areas[0].left_out == share


def test_a_ranking_by_what_the_measure_is_no_part_of_does_not_name_it(no_gp):
    for asked in (
        {"sort_by": "theme:environment"},
        {"sort_by": "indicator:pharmacy_distance"},
        {"indicator_weights": {"gp_distance": 0}},
        {"indicator_weights": {"gp_distance": 0}, "sort_by": "theme:health"},
        {"theme_weights": {"health": 0}},
    ):
        result = rank_areas(no_gp, within="Ireland", **asked)
        assert len(result.results) == 3
        assert not any(listed(result).values()), asked
        assert "left_out" not in as_read("rank_areas", result, no_gp), asked


@pytest.mark.parametrize("earlier", [False, True])
def test_the_model_reads_once_how_many_rows_are_without_a_measure(no_gp, earlier):
    def read(**asked):
        result = rank_areas(no_gp, within="Ireland", sort_by="theme:health", **asked)
        content = result.model_dump_json() if earlier else result
        out = as_read("rank_areas", content, no_gp, earlier=earlier)
        assert list(out)[-1] == "left_out"
        return out["left_out"]

    assert read() == f"Of the 3 areas listed, 2 are ranked without {GP}{SAY_SO}"
    assert read(level="msoa") == (
        f"Of the 2 areas listed, 2 are ranked without {GP} for the share of the residents in its "
        f"`left_out`{SAY_SO}"
    )


def test_one_row_is_ranked_and_an_odd_one_hides_no_other(no_gp):
    rows = [{"left_out": {"gp_distance": 1}}, {"left_out": [["gp_distance"]]}, {"left_out": {}}]
    said = as_read("rank_areas", {"results": rows}, no_gp)["left_out"]
    assert said == f"Of the 3 areas listed, 1 is ranked without {GP}{SAY_SO}"


def test_a_row_that_was_read_once_is_still_a_row(no_gp):
    """The second call of a question reads the first one's list again, in the form it was read in:
    "of the 20 areas listed, 7" became "of the 7 areas listed, 7"."""
    result = rank_areas(no_gp, within="Ireland", sort_by="theme:health", also_show=["gp_distance"])
    once = as_read("rank_areas", result, no_gp)
    assert once["left_out"] == f"Of the 3 areas listed, 2 are ranked without {GP}{SAY_SO}"
    assert sum("left_out" in row for row in once["results"]) == 2
    assert as_read("rank_areas", once, no_gp) == once
    assert json.loads(json.dumps(as_read("rank_areas", json.dumps(once), no_gp))) == once


@pytest.mark.parametrize("earlier", [False, True])
def test_the_model_reads_which_score_is_without_which_measure(no_gp, earlier):
    def read(tool, result):
        """As in this turn, or as the page sends an earlier turn's result back."""
        content = result.model_dump_json() if earlier else result
        out = as_read(tool, content, no_gp, earlier=earlier)
        assert list(out)[-1] == "left_out"  # its last words are what a reply still has in mind
        # A script that keeps the history sends back what was read
        again = as_read(tool, json.dumps(out), no_gp)
        assert (json.loads(again) if isinstance(again, str) else again)["left_out"] == out[
            "left_out"
        ]
        return out["left_out"]

    health = no_gp.themes["health"].label
    one = f"The score for {health} is without {GP}{SAY_SO}"
    assert read("get_area_profile", area_profile(no_gp, "I01000003")) == one
    assert read("explain_score", explain_score(no_gp, "I01000003")) == one
    assert read("explain_score", explain_score(no_gp, "I01000003", theme="health")) == one
    share = compare_areas(no_gp, ["Dalkey", "Rathmines"]).areas[1].left_out["gp_distance"]
    assert read("compare_areas", compare_areas(no_gp, ["Dalkey", "Rathmines"])) == (
        f"The score for {health} in Dalkey is without {GP}; The score for {health} in Rathmines "
        f"is without {GP} for {share:.0%} of its residents{SAY_SO}"
    )


def test_where_every_score_has_its_measures_the_model_reads_nothing_of_it(no_gp):
    def read(tool, result):
        out = as_read(tool, result, no_gp)
        return out if isinstance(out, dict) else out.model_dump(mode="json")

    assert "left_out" not in read("get_area_profile", area_profile(no_gp, "E01000001"))
    assert "left_out" not in read("explain_score", explain_score(no_gp, "I01000001"))
    assert "left_out" not in read("compare_areas", compare_areas(no_gp, ["Hanover", "Leeds"]))


@pytest.mark.parametrize(
    "content",
    [
        '{"themes": [1, {"left_out": "gp_distance"}, {"left_out": [["gp_distance"]]}]}',
        '{"contributions": [1, {"score": 1, "left_out": [{}]}, {"left_out": {"gp_distance": 1}}]}',
        '{"areas": [{"left_out": {"gp_distance": "half"}}], "theme_labels": {}}',
        '{"areas": [{"left_out": {"gp_distance": 0.5}}], "theme_labels": [1]}',
        '{"areas": [{"left_out": {"no_such_measure": 1}}], "theme_labels": {}}',
        '{"results": [1, {"left_out": {"gp_distance": "half"}}, {"left_out": {"gp_distance": 1}}]}',
        '{"results": [{"left_out": [["gp_distance"]]}, {"left_out": {"no_such_measure": 1}}]}',
    ],
)
@pytest.mark.parametrize(
    "tool", ["get_area_profile", "explain_score", "compare_areas", "rank_areas"]
)
def test_what_the_page_sends_back_can_be_anything(store, tool, content):
    assert as_read(tool, content, store) is content


def test_the_demo_has_one_area_without_a_gp_rating():
    """The browser test looks at this one: Leeds 041C has a GP nearby and no rating for it."""
    demo = Store(serve_dir=Path(get_project_root()) / "fixtures" / "demo" / "serve")
    assert gaps(area_profile(demo, "E01011723")) == {"health": ["gp_quality"]}
    some = [area_profile(demo, code) for code in ("E01011350", "S01015000", "I01007100")
            if code in demo.lsoa_index]  # fmt: skip
    assert [gaps(p) for p in some] == [{}] * len(some)
