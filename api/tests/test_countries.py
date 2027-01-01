"""Whole countries as the scope of a list (#639).

"What are the ten best neighbourhoods in the UK?" had ten places in Ireland, six times out of six:
"UK" was no place to rank within, and without one both countries were in one list, by a score that
leaves out schools and housing in Ireland."""

import json
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi.testclient import TestClient
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.brief import as_read
from lix_api.agent.state import LiveabilityState
from lix_api.services import conditions as conds
from lix_api.services import ranking, scopes
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

UK, BRITAIN = {"E", "S", "W", "N"}, {"E", "S", "W"}
NAMES = {
    "UK": UK, "the UK": UK, "U.K.": UK, "United Kingdom": UK, "the United Kingdom": UK,
    "y DU": UK, "DU": UK, "Y Deyrnas Unedig": UK, "an RA": UK, "RA": UK,
    "An Rìoghachd Aonaichte": UK, "An Ríocht Aontaithe": UK, "an riocht aontaithe": UK,
    "Great Britain": BRITAIN, "Britain": BRITAIN, "GB": BRITAIN, "great britain": BRITAIN,
    "Prydain Fawr": BRITAIN, "Prydain": BRITAIN, "Breatainn Mhòr": BRITAIN, "Breatainn": BRITAIN,
    "An Bhreatain Mhór": BRITAIN, "An Bhreatain": BRITAIN,
    "Ireland": {"I"}, "Éire": {"I"}, "Northern Ireland": {"N"}, "An Bhreatain Bheag": {"W"},
}  # fmt: skip


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


@pytest.fixture(autouse=True)
def _served(cities):
    set_store(cities)
    yield
    set_store(None)


def rank(store, within=None, **how):
    return ranking.rank_areas(store, within, **{"level": "msoa", "limit": 999, **how})


def nations(result) -> set[str]:
    return {a.code[0] for a in result.results}


class TestTheNameOfACountry:
    @pytest.mark.parametrize(("name", "its"), NAMES.items())
    def test_it_is_all_of_its_nations_and_no_other(self, cities, name, its):
        r = rank(cities, name)
        assert nations(r) == its
        assert r.total == rank(cities, " and ".join(cities.nation_names[n] for n in its)).total
        assert r.side is None and "No area in Ireland" not in (r.note or "")

    def test_the_list_names_them(self, cities):
        r = rank(cities, "UK")
        assert r.within == "the UK (England, Scotland, Wales and Northern Ireland)"
        assert set(r.nations) == UK
        r = rank(cities, "Britain")
        assert r.within == "Great Britain (England, Scotland and Wales)"
        assert set(r.nations) == BRITAIN
        for locale, words in (("cy", "y DU (Lloegr, "), ("gd", "an RA ("), ("ga", "an RA (")):
            assert rank(cities, "UK", locale=locale).within.startswith(words)
            other = rank(cities, "GB", locale=locale).within
            assert not other.startswith("Great Britain") and other.count(", ") == 2
        # Those of a place in one are not named
        assert rank(cities, "Leeds").nations == rank(cities, "Wales").nations == []

    def test_a_nation_that_the_pack_lacks_is_not_named(self, cities, monkeypatch):
        monkeypatch.setitem(cities.geography, "active", ["E", "S", "I"])
        assert scopes.nations_called(cities, "UK") == ["E", "S"]
        assert scopes.country(cities, "UK", "en").label == "the UK (England and Scotland)"
        monkeypatch.setitem(cities.geography, "active", ["I"])
        assert scopes.country(cities, "UK", "en") is None

    def test_in_a_list_of_names_it_is_the_same(self, cities):
        assert nations(rank(cities, "UK and Ireland")) == UK | {"I"}
        assert nations(rank(cities, "Great Britain and Ireland")) == BRITAIN | {"I"}
        assert nations(rank(cities, "Great Britain and Northern Ireland")) == UK

    def test_in_an_address_it_is_the_country_as_before(self, cities):
        """Belfast is in no part of Great Britain, and in the country that "GB" is short for."""
        for words in ("Belfast, UK", "Belfast, GB", "Belfast, Great Britain"):
            assert nations(rank(cities, words)) == {"N"}, words
        assert rank(cities, "Scotland, Great Britain").within == "Scotland"

    def test_a_place_with_the_word_in_its_name_is_that_place(self, cities):
        """Little Britain is in Warwickshire, and the demo has no such place."""
        for name in ("Little Britain", "New Britain", "Britannia", "Upper Britain"):
            assert scopes.nations_called(cities, name) == []
        with pytest.raises(LookupError):
            rank(cities, "Little Britain")
        other = Store(serve_dir=cities.serve_dir)
        row = other.places.filter(pl.col("name") == "Headingley").head(1)
        there = row.with_columns(pl.lit("Little Britain").alias("name"))
        other.places = pl.concat([other.places, there])
        found = rank(other, "Little Britain", radius_km=3)
        assert found.place == "Little Britain" and nations(found) == {"E"}

    def test_it_has_no_middle_to_measure_from(self, cities):
        with pytest.raises(ValueError, match=r"^the UK \(.*\) is not one place to measure 10 km"):
            rank(cities, "UK", radius_km=10)

    async def test_the_api_mcp_and_the_chat_rank_the_same(self, cities):
        from fastmcp import Client

        from lix_api.main import app
        from lix_api.mcp_server import mcp

        asked = {"within": "Great Britain", "limit": 7}
        expected = json.loads(ranking.rank_areas(cities, level="msoa", **asked).model_dump_json())
        with TestClient(app) as client:
            assert client.post("/api/v1/rank", json=asked).json() == expected
        async with Client(mcp) as c:
            assert (await c.call_tool("rank_areas", asked)).structured_content == expected
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        told = assistant.rank_areas(ctx, **asked).return_value
        assert [a.code for a in told.results] == [a["code"] for a in expected["results"]]


class TestWithoutAPlace:
    def test_a_list_by_the_overall_score_is_of_the_uk_and_says_why(self, cities):
        r = rank(cities)
        assert nations(r) == UK == set(r.nations) and r.within is None
        assert (r.total, r.side.of, r.side.why) == (rank(cities, "UK").total, "uk", "score")
        assert r.side.leaves_out == ["education", "housing"]
        assert r.note.startswith(
            "No area in Ireland is on this list, which is of the UK: Ireland is ranked by itself, "
            "for its overall score leaves out Schools & childcare and Housing & affordability. "
            "Say that in one line"
        )
        assert "rank again within Ireland" in r.note and rank(cities, "Ireland").results
        read = as_read("rank_areas", r.model_dump_json(), cities)
        assert read["side"]["of"] == "uk" and read["note"].startswith("No area in Ireland")

    @pytest.mark.parametrize("level", ["lsoa", "msoa", "lad"])
    @pytest.mark.parametrize("direction", ["best", "worst"])
    def test_at_every_level_and_from_either_end(self, cities, level, direction):
        r = rank(cities, level=level, direction=direction, limit=10)
        assert r.results and "I" not in nations(r)

    def test_what_has_no_weight_is_no_reason(self, cities):
        """With no weight on schools or housing nothing that counts is left out."""
        r = rank(cities, theme_weights={"education": 0, "housing": 0})
        assert nations(r) == UK and r.side.leaves_out == []
        assert "for it makes this score from other figures" in r.note

    @pytest.mark.parametrize("theme", ["transport", "amenities", "climate", "community", "health"])
    def test_a_theme_that_ireland_makes_from_other_figures_too(self, cities, theme):
        r = rank(cities, sort_by=f"theme:{theme}")
        assert nations(r) == UK and (r.side.why, r.side.leaves_out) == ("score", [])
        assert "for it makes this score from other figures" in r.note

    def test_a_theme_that_is_made_alike_everywhere_has_every_nation(self, cities):
        """Without England's two figures about the doctors, health is four distances in each."""
        alike = {"patients_per_gp": 0, "gp_quality": 0}
        r = rank(cities, sort_by="theme:health", indicator_weights=alike)
        assert r.side is None and nations(r) == UK | {"I"}

    def test_a_theme_that_ireland_has_none_of_says_so_as_before(self, cities):
        r = rank(cities, sort_by="theme:housing")
        assert r.side is None and nations(r) == UK
        assert "(in Ireland) have no Housing & affordability and are left out for that" in r.note

    @pytest.mark.parametrize("sort_by", ["theme:safety", *conds.COUNTED_APART])
    def test_nor_by_crime_which_is_another_count(self, cities, sort_by):
        r = rank(cities, sort_by=sort_by)
        assert "I" not in nations(r) and (r.side.of, r.side.why) == ("uk", "crime")
        assert r.note.startswith(
            "No area in Ireland is on this list: crime is counted another way there. Say that "
            "first. For areas in Ireland, rank again within Ireland."
        )

    @pytest.mark.parametrize("measure", ["rainfall", "coast_distance", "no2", "gp_distance"])
    def test_a_measure_that_is_counted_alike_has_every_nation(self, cities, measure):
        r = rank(cities, sort_by=f"indicator:{measure}")
        assert nations(r) == UK | {"I"} == set(r.nations)
        assert r.side is None and "No area in Ireland" not in (r.note or "")

    def test_a_number_for_a_crime_is_said_with_it(self, cities):
        r = rank(cities, conditions=[{"measure": "crime_violence", "at_most": 10}])
        assert r.side.why == "score" and nations(r) <= UK
        assert (
            "Crime is counted another way there, and the user's number (Violent and sexual "
            "offences at most 10 per 1,000 residents a year) was read in the terms of the UK"
        ) in r.note


@pytest.mark.parametrize("sort_by", ["overall", "theme:safety", "theme:health"])
def test_with_a_place_nothing_is_left_out_for_its_order(cities, sort_by):
    """Who names both, or draws a circle over the border, has both."""
    for within, radius in (("UK and Ireland", None), ("Belfast and Dublin", None), ("Dublin", 200)):
        r = rank(cities, within, radius_km=radius, sort_by=sort_by)
        assert r.side is None and nations(r) >= {"I", "N"}, within
    r = rank(cities, "Ireland", sort_by=sort_by)
    assert r.side is None and nations(r) == {"I"}


def test_a_pack_of_one_country_has_no_side(cities):
    _, weights, multipliers = ranking.resolve_weights(cities)
    for here in ({"I"}, {"E", "N"}, {"S"}):
        assert conds.side_of_the_order(cities, "overall", here, weights, multipliers) is None
