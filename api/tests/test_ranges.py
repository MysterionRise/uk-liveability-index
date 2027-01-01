"""A range that a ranking is held to, and whose its two ends are (#616)."""

import polars as pl
import pytest

from lix_api.agent.brief import brief_ranking
from lix_api.models import RankFilter
from lix_api.services import conditions as conds
from lix_api.services import ranking
from lix_api.store import Store
from lix_core.paths import get_project_root

HILLS = [{"measure": "hills"}, {"measure": "hilliness", "at_most": 15}]


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


def rank(store, *conditions, **how):
    asked = [{"measure": c} if isinstance(c, str) else c for c in conditions]
    how = {"within": "City of Edinburgh", "level": "msoa", "limit": 5} | how
    return ranking.rank_areas(store, conditions=asked, **how)


class TestWhoseAnEndIs:
    @pytest.mark.parametrize("asked", [HILLS, HILLS[::-1]])
    def test_hills_but_at_most_15(self, cities, asked):
        """The card said "8% – 15% · our choice", and 15% was the visitor's own."""
        r = rank(cities, *asked)
        [f] = r.filters
        assert (f.at_least, f.at_most, f.by_default, f.default_end) == (8, 15, False, "at_least")
        read = brief_ranking(r, cities)
        assert (
            "at least 8% slope (your own choice) and at most 15% slope;"
            in read["measures"]["hilliness"]
        )
        ours = "Nobody gave one for Hilliness around homes (at least 8% slope): it is your own"
        assert ours in read["note"]
        assert '"I took it to mean at least 8% slope"' in read["note"]

    @pytest.mark.parametrize(
        ("asked", "expected"),
        [
            (
                [{"measure": "hilliness", "at_least": 2}, "flat"],
                ("at_most", "at least 2% slope and "),
            ),
            (["hills", "flat"], (None, "")),  # both are ours
            (["hills"], (None, "")),
            ([{"measure": "hilliness", "at_least": 2, "at_most": 4}], (None, "")),
        ],
    )
    def test_any_other(self, cities, asked, expected):
        [f] = rank(cities, *asked).filters
        assert (f.default_end, f.by_default) == (expected[0], "hills" in asked)
        said = conds.limit_in_words(f, whose=True)
        assert said.startswith(expected[1])
        assert ("(your own choice)" in said) is (f.default_end is not None)
        assert said.endswith(", your own choice") is f.by_default

    def test_a_budget_and_our_own_choice(self, cities):
        r = rank(cities, "expensive", budget=[{"measure": "house_price", "at_most": 900_000}])
        [f] = r.filters
        assert (f.from_profile, f.default_end) == (True, "at_least")
        assert conds.limit_in_words(f, whose=True) == (
            "at least £300,000 (your own choice) and at most £900,000 (the user's budget)"
        )

    def test_the_words_of_one_limit_are_as_they_were(self, cities):
        facts = {"measure": "x", "label": "X", "unit": "%", "missing": 0, "at_most": 5}
        for more, words in (
            ({}, "at most 5%"),
            ({"by_default": True}, "at most 5%, your own choice"),
            ({"from_profile": True}, "at most 5%, the user's budget"),
        ):
            assert conds.limit_in_words(RankFilter(**facts, **more), whose=True) == words
            assert conds.limit_in_words(RankFilter(**facts, **more)) == "at most 5%"


class TestLimitsThatContradictEachOther:
    """ "Flat" and "hilly" was "the hardest to meet is Hilliness", with closest misses (#614)."""

    @pytest.mark.parametrize(
        ("asked", "said"),
        [
            (
                ["flat", "hilly"],
                "at least 8% slope and at most 5% slope, your own choice",
            ),
            (
                [
                    {"measure": "gp_distance", "at_most": 500},
                    {"measure": "gp_distance", "at_least": 800},
                ],
                "at least 800 metres and at most 500 metres",
            ),
            ([{"measure": "gp_distance", "at_most": 500, "at_least": 800}], "at least 800 metres"),
            (["hills", {"measure": "hilliness", "at_most": 3}], "at least 8% slope (your own choi"),
        ],
    )
    def test_both_are_named_and_nothing_is_near(self, cities, asked, said):
        r = rank(cities, "nursery_access", *asked)
        [_, f] = r.filters
        assert r.contradictory == [f.measure] and f.at_least > f.at_most and not f.met
        assert (r.results, r.near_misses, r.hardest) == ([], [], None)
        assert r.note.startswith("No area can meet every condition, for two limits contradict")
        assert said in r.note and "ask which of them holds" in r.note
        assert "hardest" not in r.note and "I took it to mean at least 8%" not in r.note
        read = brief_ranking(r, cities)
        assert said in read["note"] and "near_misses" not in read and "contradictory" not in read

    @pytest.mark.parametrize("level", ["lsoa", "msoa"])
    def test_urban_and_rural(self, cities, level):
        r = rank(cities, "rural", "urban", level=level)
        assert r.contradictory == ["urban_share"] and not r.near_misses
        assert "each other: only urban areas and only rural ones. Say that first" in r.note

    def test_a_budget_and_a_word_that_is_over_it(self, cities):
        """The word holds for that list, and the budget is said to be left out of it (#641)."""
        r = rank(cities, "expensive", budget=[{"measure": "house_price", "at_most": 200_000}])
        assert r.contradictory == [] and [n.reason for n in r.not_checked] == ["budget_set_aside"]
        assert r.filters[0].at_most is None and r.results

    def test_a_range_with_something_in_it_is_none(self, cities):
        for asked in (HILLS, [{"measure": "hilliness", "at_least": 5, "at_most": 5}], ["flat"]):
            r = rank(cities, *asked, {"measure": "gp_distance", "at_most": 1})
            assert r.contradictory == [] and not r.results and r.near_misses and r.hardest

    def test_crime_is_met_on_one_side_of_the_border(self, cities):
        r = rank(cities, "crime_violence", within="Belfast and Dublin")
        assert r.results and r.contradictory == []

    def test_the_api_and_mcp_say_it(self, cities):
        from fastapi.testclient import TestClient

        from lix_api import main, mcp_server
        from lix_api.store import set_store

        asked = [{"measure": "flat"}, {"measure": "hilly"}]
        set_store(cities)
        try:
            with TestClient(main.app) as client:
                got = client.post("/api/v1/rank", json={"within": "Leeds", "conditions": asked})
            told = mcp_server.rank_areas(within="Leeds", conditions=asked)
        finally:
            set_store(None)
        assert got.json()["contradictory"] == told.contradictory == ["indicator:hilliness"]
        assert got.json()["note"] == told.note and "contradict each other" in told.note


class TestTheOrderIsNoLimit:
    """ "594 areas have both a station and fewer than 12 crimes", said of a list with a limit on
    crime that was in the order of the distance to a station (#489)."""

    LIMIT = {"measure": "gp_distance", "at_most": 1_000}

    def test_the_note_says_what_the_order_is(self, cities):
        r = rank(cities, self.LIMIT, sort_by="indicator:station_distance")
        assert r.candidates > len(r.results)
        assert (
            f"Only the first 5 of the {r.candidates} are listed, in the order of Distance to "
            f"nearest station. That is no condition: the {r.candidates} were not chosen by it"
        ) in r.note
        assert r.note in brief_ranking(r, cities)["note"]

    def test_and_who_was_left_out_for_it(self, cities):
        """ "1,560 were not chosen by it", and 490 had been left out for having no such figure."""
        gone = pl.when(pl.col("lsoa21cd").str.ends_with("1").not_())
        store = Store(serve_dir=cities.serve_dir)
        store.__dict__["features"] = cities.features.with_columns(
            gone.then(pl.col(c)).alias(c) for c in ("raw__station_distance", "n__station_distance")
        )
        r = rank(store, self.LIMIT, sort_by="indicator:station_distance", level="lsoa")
        met = rank(store, self.LIMIT, level="lsoa").candidates
        assert r.candidates < met and r.sort_missing
        assert (
            f"and {r.candidates} of those have a figure for what the list is sorted by. Only the "
            f"first 5 of the {r.candidates} are listed, in the order of Distance to nearest "
            f"station. That is no condition: none was left out for it but the "
            f"{met - r.candidates} without a figure"
        ) in r.note
        assert "not chosen by it" not in r.note

    @pytest.mark.parametrize("by", ["overall", "indicator:gp_distance"])
    def test_by_a_limit_or_the_overall_there_is_nothing_to_say(self, cities, by):
        r = rank(cities, self.LIMIT, sort_by=by)
        assert f"Only the first 5 of the {r.candidates} are listed. " in r.note
        assert "no condition" not in r.note

    def test_nor_where_all_are_listed(self, cities):
        near = {"measure": "gp_distance", "at_most": 300}
        r = rank(cities, near, sort_by="indicator:station_distance", limit=50)
        assert 5 < r.candidates == len(r.results) and "no condition" not in r.note
