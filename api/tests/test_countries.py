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

    @pytest.mark.parametrize("name", ["UK", "GB", "the island of Ireland"])
    @pytest.mark.parametrize("locale", ["en", "cy", "gd", "ga"])
    def test_its_heading_is_a_name_for_it(self, cities, name, locale):
        """The assistant gives a name back as it had it."""
        first = rank(cities, name, locale=locale, limit=3)
        for asked in (first.within, first.within.removeprefix("the ")):
            assert rank(cities, asked, locale=locale, limit=3) == first
        assert rank(cities, first.within, limit=3).results[0].code == first.results[0].code

    def test_other_words_in_brackets_are_not_passed_over(self, cities):
        for name in ("the UK (England)", "the UK (without Scotland)"):
            assert scopes.nations_called(cities, name) == []

    @pytest.mark.parametrize(
        "name",
        ["Island of Ireland", "the island of Ireland", "all Ireland", "All-Ireland",
         "the whole island of Ireland", "ynys Iwerddon", "Oileán na hÉireann"],
    )  # fmt: skip
    def test_the_island_of_ireland_is_ireland_and_northern_ireland(self, cities, name):
        """It was one neighbourhood in Galway."""
        r = rank(cities, name)
        assert nations(r) == {"I", "N"}
        assert r.within == "the island of Ireland (Ireland and Northern Ireland)"
        # No country that the page has a name for: the heading is the label, which names the two
        assert r.nations == []
        assert nations(rank(cities, "Ireland")) == {"I"}

    @pytest.mark.parametrize(
        ("names", "its"),
        [("Prydain Fawr ac Iwerddon", BRITAIN | {"I"}), ("Cymru a Lloegr", {"W", "E"}),
         ("an RA agus Éire", UK | {"I"}), ("Yr Alban, Cymru a Lloegr", BRITAIN),
         ("Alba agus Èirinn a Tuath", {"S", "N"})],
    )  # fmt: skip
    def test_names_of_other_languages_are_joined_too(self, cities, names, its):
        assert nations(rank(cities, names)) == its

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


class TestAllOfAPlace:
    """ "The whole UK" was ten kilometres around a hamlet called Hole, and "all of Scotland" was
    not found."""

    @pytest.mark.parametrize(
        ("words", "name"),
        [
            ("the whole UK", "UK"), ("The whole of the UK", "the UK"), ("all of the UK", "the UK"),
            ("anywhere in the UK", "the UK"), ("any where within Great Britain", "Great Britain"),
            ("everywhere in Wales", "Wales"), ("all of Scotland", "Scotland"),
            ("the entire  United Kingdom", "UK"), ("UK-wide", "UK"), ("all of Ireland", "Ireland"),
            ("all parts of Northern Ireland", "Northern Ireland"), ("all of Leeds", "Leeds"),
            ("anywhere in England and Wales", "England and Wales"),
            ("any neighbourhood in Edinburgh", "Edinburgh"), ("the whole of LS6", "LS6"),
            ("Cymru gyfan", "Cymru"), ("Alba air fad", "Alba"), ("Éire ar fad", "Éire"),
            ("Éire go léir", "Éire"), ("Éire uile", "Éire"), ("Iwerddon gyfan", "Iwerddon"),
            ("all over the UK", "the UK"), ("anywhere across the UK", "the UK"),
            ("anywhere across the whole of the UK", "the UK"), ("all across Wales", "Wales"),
            ("Leeds and all of Cardiff", "Leeds and Cardiff"),
            ("all of Leeds and all of Cardiff", "Leeds and Cardiff"),
            ("UK and the whole of Ireland", "UK and Ireland"),
            ("the whole island of Britain", "Great Britain"),
        ],
    )  # fmt: skip
    def test_is_that_place(self, cities, words, name):
        assert rank(cities, words) == rank(cities, name)

    def test_a_radius_is_around_it_all_the_same(self, cities):
        said, plain = (rank(cities, w, radius_km=3) for w in ("all of Headingley", "Headingley"))
        assert said == plain

    @pytest.fixture
    def saints(self, cities):
        """Places with such a word in their name, which the demo has none of."""
        other = Store(serve_dir=cities.serve_dir)
        row = other.places.filter(pl.col("name") == "Headingley").head(1)
        names = (
            "All Saints", "Saints", "All Stretton", "Stretton", "Holl", "Allhallows", "Hallow",
            "Storeton", "North Country", "Over", "Cross", "Hole", "Cork",
        )  # fmt: skip
        rows = [
            row.with_columns(pl.lit(name).alias("name"), pl.lit(f"x{i}").alias("place_id"))
            for i, name in enumerate(names)
        ]
        other.places = pl.concat([other.places, *rows])
        return other

    @pytest.mark.parametrize("name", ["All Saints", "all stretton", "All Saints, Leeds", "Holl"])
    def test_a_place_with_the_word_in_its_name_is_itself(self, saints, name):
        assert scopes.all_of(saints, name) is None
        assert rank(saints, name, radius_km=3).place.casefold() == name.split(",")[0].casefold()
        assert scopes.all_of(saints, "all of Stretton") == "Stretton"

    @pytest.mark.parametrize(
        ("words", "place"),
        [
            # A near spelling of what is left is a guess on top of a guess
            ("All Hallows", "Allhallows"), ("All Streton", "All Stretton"),
            ("all of Strettn", None), ("all of Edinburg", None), ("the whole of Hallows", None),
            # And a bare word is no name: North Country, and ten kilometres around Cork
            *((f"{said} {word}", None)
              for said in ("the whole", "anywhere in the", "all over the", "across the")
              for word in ("country", "county", "city", "town", "island", "area", "place")),
            ("county-wide", None), ("country wide", None), ("Leeds and the whole country", None),
            # Over, Cross and Hole are villages
            ("all over the UK", "the UK"), ("anywhere across the UK", "the UK"),
            ("the whole UK", "the UK"), ("all of Over", "Over"), ("the whole of Hole", "Hole"),
        ],
    )  # fmt: skip
    def test_what_is_left_is_a_name_and_no_guess(self, saints, words, place):
        if place is None:
            bare = not words.startswith(("all of", "the whole of"))
            why = "has no name of a place in it: give the name" if bare else "Couldn't find"
            with pytest.raises(LookupError, match=why):
                rank(saints, words)
        else:
            assert rank(saints, words).within.split(" (")[0].endswith(place)

    def test_what_is_not_found_is_refused_by_the_words_that_were_said(self, cities):
        with pytest.raises(LookupError, match="all of Xanadu"):
            rank(cities, "all of Xanadu")
        for words in ("all", "whole", "anywhere", "the whole", "all of Leeds " * 99):
            assert scopes.all_of(cities, words) is None

    async def test_the_tool_of_the_assistant_takes_it(self, cities):
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        told = assistant.rank_areas(ctx, within="the whole of the UK", limit=3).return_value
        assert told.within.startswith("the UK (England, ")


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

    def test_a_price_is_still_said_to_be_in_pounds(self, cities):
        """Ireland is not in the list, and the limit may have been meant for it."""
        price = [{"measure": "house_price", "at_most": 300_000}]
        for how in ({}, {"sort_by": "theme:health"}, {"sort_by": "indicator:crime_violence"}):
            r = rank(cities, conditions=price, limit=3, **how)
            assert r.side.of == "uk" and "The price limit was read as pounds" in r.note, how
        assert "read as pounds" not in rank(cities, "the UK", conditions=price, limit=3).note

    def test_what_has_no_weight_is_no_reason(self, cities):
        """With no weight on schools or housing nothing that counts is left out."""
        r = rank(cities, theme_weights={"education": 0, "housing": 0})
        assert nations(r) == UK and r.side.leaves_out == []
        assert "its score is not made from the same figures as in every nation of the UK" in r.note

    @pytest.mark.parametrize("theme", ["transport", "amenities", "climate", "community", "health"])
    def test_a_theme_that_ireland_makes_from_other_figures_too(self, cities, theme):
        r = rank(cities, sort_by=f"theme:{theme}")
        assert nations(r) == UK and (r.side.why, r.side.leaves_out) == ("score", [])
        assert "its score is not made from the same figures as in every nation of the UK" in r.note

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
