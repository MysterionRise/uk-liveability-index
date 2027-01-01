"""Whole countries as the scope of a list (#639).

"What are the ten best neighbourhoods in the UK?" had ten places in Ireland, six times out of six:
"UK" was no place to rank within, and without one both countries were in one list, by a score that
leaves out schools and housing in Ireland."""

import json
import re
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

    @pytest.mark.parametrize("theme", ["transport", "amenities", "climate", "health"])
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


def measured_by(store, theme: str, nation: str) -> set[str]:
    return {
        f"indicator:{i.id}"
        for i in store.scored
        if i.theme == theme and nation in store.applicable[i.id]
    }


class TestTheNationsOfTheUK:
    """All ten of "the best in the UK for health services" were in Northern Ireland: 398 had the
    same score, and were listed by their codes (#644)."""

    def test_equals_across_nations_are_listed_by_name(self, cities):
        ten = rank(cities, "UK", sort_by="theme:health", limit=10)
        first = rank(cities, "UK", sort_by="theme:health").results[: ten.tied_with_last]
        names = [a.name_en or a.name for a in first]
        assert {a.sort_score for a in first} == {100} and names == sorted(names)
        assert len({a.code[0] for a in first}) > 2 and len(nations(ten)) > 1
        assert "10 of them are on this list, by their names" in ten.note

    def test_within_a_nation_the_nearest_come_first(self, cities):
        """Edinburgh's neighbourhoods are of one size, and how near the doctor is tells them
        apart, though each is near enough for the score."""
        of = ["gp_distance", "pharmacy_distance", "dentist_distance", "hospital_ae_distance"]
        r = rank(cities, "Edinburgh", sort_by="theme:health", also_show=of)
        few = rank(cities, "Edinburgh", sort_by="theme:health", limit=5)
        same = r.results[: few.tied_with_last]
        total = [sum(a.measures[f"indicator:{m}"].value for m in of) for a in same]
        half = len(same) // 2
        assert half > 5 and sum(total[:half]) < 0.9 * sum(total[half : 2 * half])
        worst = rank(cities, "Edinburgh", sort_by="theme:health", direction="worst")
        assert [a.code for a in worst.results[-len(same) :]] == [a.code for a in reversed(same)]
        assert "the furthest past what the score counts as good enough first" in few.note
        # The last of the worst are near enough as well, and the first of them only just
        last = rank(cities, "Edinburgh", sort_by="theme:health", direction="worst",
                    limit=len(worst.results) - 1)  # fmt: skip
        assert last.results[-1].sort_score == 100
        assert "the nearest to what the score counts as good enough first" in last.note

    @pytest.mark.parametrize(
        ("uncut", "best", "said"),
        [
            # Ireland's worst for health, first the one 20.7 km from a doctor
            ([-52.3, -2.1], False, "the furthest short of what the score counts as good enough "
             "first, then by their names"),
            ([-2.1, -52.3], True, "the nearest to what the score counts as good enough first, "
             "then by their names"),
            ([0, 0], False, "by their names"),
            ([-52.3, 8.4], False, "by the figures behind the score, the worse first, then by "
             "their names"),
        ],
    )  # fmt: skip
    def test_the_worst_are_not_past_what_is_good_enough(self, uncut, best, said):
        """ "The furthest past what the score counts as good enough first" was said of those too."""
        tied = pl.DataFrame({"s": [0.0, 0.0], ranking.BEYOND: [float(v) for v in uncut]})
        assert ranking._order_of_equals(tied, "s", best) == said

    def test_how_far_past_is_by_the_scale_and_the_weights_of_the_score(self, cities):
        """Of a distance on a scale of proportions, and with a measure that counts for three."""
        doctor, chemist = (
            cities.indicators[i].model_copy(update={"weight": w, "log1p": log, "good": good,
                                                    "bad": bad})
            for i, w, log, good, bad in (("gp_distance", 1, True, 9, 99),
                                         ("pharmacy_distance", 3, False, 10, 110))
        )  # fmt: skip
        small = pl.DataFrame({
            "raw__gp_distance": [0.0, 99.0, None], "n__gp_distance": [100.0, 0.0, None],
            "raw__pharmacy_distance": [60.0, 10.0, 10.0], "n__pharmacy_distance": [50.0, 100, 100],
        })  # fmt: skip
        # log(1 + 0), log(10), log(100) are as far apart as 200, 100 and 0
        for multipliers, expected in (({}, [87.5, 75, 100]), ({"gp_distance": 3}, [125, 50, 100])):
            got = small.select(ranking._beyond_enough([doctor, chemist], multipliers))
            assert got.to_series().to_list() == pytest.approx(expected)

    def test_a_score_without_such_a_limit_has_no_order_past_it(self, cities):
        def cut(theme: str, **multipliers) -> list[str]:
            measure = ranking.sort_measure(cities, f"theme:{theme}")
            return [i.id for i in ranking._cut_off(cities, measure, multipliers)]

        assert cut("safety") == cut("housing") == cut("community") == []
        assert "supermarket_distance" in cut("amenities") and len(cut("amenities")) == 5
        assert cut("amenities", supermarket_distance=0) == []  # the only one with a limit

    def test_a_nation_without_the_score_is_not_one_that_counts_by_less(self, cities):
        """Northern Ireland has no score for schools, and two of its measures."""
        r = rank(cities, "England and Northern Ireland", sort_by="theme:education", limit=5)
        assert nations(r) == {"E"} and r.counted_in == {}
        over = conds.not_in_every_nation(cities, r.sort_by, ["E", "W", "N"], {})
        assert over and all(its in (["E"], ["W"]) for its in over.values())

    @pytest.mark.parametrize("theme", ["health", "safety", "transport", "environment"])
    def test_a_score_that_is_not_made_alike_says_so(self, cities, theme):
        r = rank(cities, "UK", sort_by=f"theme:{theme}", limit=5)
        made = {n: measured_by(cities, theme, n) for n in UK}
        every = set.intersection(*made.values())
        assert r.counted_in and set(r.counted_in) == set.union(*made.values()) - every
        for measure, its in r.counted_in.items():
            assert set(its) == {n for n in UK if measure in made[n]}
        assert "is not made from the same measures in every nation here: only in " in r.note
        read = as_read("rank_areas", r, cities)
        assert "offer the list within one nation" in read["note"] and "counted_in" not in read

    def test_health_names_what_england_has_more(self, cities):
        r = rank(cities, "UK", sort_by="theme:health", limit=5)
        assert "only in England does it count Patients per GP and GP practice ratings" in r.note

    def test_one_that_is_made_alike_says_nothing(self, cities):
        for how in (
            {"within": "UK", "sort_by": "theme:amenities"},
            {"within": "Scotland and Wales", "sort_by": "theme:health"},
            {"within": "England", "sort_by": "theme:health"},
            {"within": "UK", "sort_by": "gp_distance"},
            {"within": "UK"},
        ):
            r = rank(cities, **how)
            assert r.counted_in == {} and "the same measures" not in (r.note or ""), how

    def test_an_index_that_each_nation_makes_is_named(self, cities):
        """Housing over Great Britain is made alike, and of three indexes of the homes (#655)."""
        r = rank(cities, "Great Britain", sort_by="theme:housing", limit=5)
        assert r.counted_in == {} and r.own_in_each == ["indicator:housing_condition"]
        assert "each nation has its own measure of Housing condition. Say so in one line" in r.note
        assert "measured by fewer" not in r.note
        assert "own_in_each" not in as_read("rank_areas", r, cities)
        more = rank(cities, "UK", sort_by="theme:housing", limit=5)
        assert more.counted_in and more.own_in_each == r.own_in_each
        assert "measured by fewer can come first for that: say so" in more.note
        off = {"housing_condition": 0}
        # Only Scotland and Northern Ireland have the index of access, and by themselves it is said
        assert rank(cities, "UK", sort_by="theme:transport").own_in_each == []
        both = rank(cities, "Scotland and Northern Ireland", sort_by="theme:transport")
        assert both.own_in_each == ["indicator:access_deprivation"]
        for how in (
            {"within": "England", "sort_by": "theme:housing"},
            {"within": "UK", "sort_by": "theme:amenities"}, {"within": "UK"},
            {"within": "Great Britain", "sort_by": "theme:housing", "indicator_weights": off},
        ):  # fmt: skip
            r = rank(cities, **how)
            assert r.own_in_each == [] and "its own measure of" not in (r.note or ""), how

    def test_schools_that_each_nation_judges_apart_are_named(self, cities):
        """A list by the schools' score said only that England alone counts primary schools, and the
        ten best of England and Wales were in England and the ten worst in Wales (#672)."""
        theirs = ["secondary_school_quality", "school_choice", "nursery_access"]
        for within in ("Great Britain", "UK", "England and Wales", "Wales and Scotland"):
            r = rank(cities, within, sort_by="theme:education", limit=5)
            assert r.own_in_each == [f"indicator:{i}" for i in theirs], within
            labels = "Good secondary schools nearby, Choice of good schools and Good nurseries"
            assert f"each nation has its own measure of {labels} nearby. " in r.note, within
            assert ("only in England does it count" in r.note) == ("Wales and" not in within)
        # Northern Ireland has no score for its schools
        for within in ("England", "Wales", "Scotland and Northern Ireland"):
            r = rank(cities, within, sort_by="theme:education", limit=5)
            assert r.own_in_each == [] and "its own measure of" not in (r.note or ""), within
        off = {"school_choice": 0, "nursery_access": 0}
        r = rank(cities, "UK", sort_by="theme:education", indicator_weights=off)
        assert r.own_in_each == ["indicator:secondary_school_quality"]

    def test_a_measure_that_has_no_weight_is_none_of_it(self, cities):
        no_doctors = {"patients_per_gp": 0, "gp_quality": 0}
        r = rank(cities, "UK", sort_by="theme:health", indicator_weights=no_doctors)
        assert not r.counted_in


class TestAnIndexOfEachNation:
    """Six of the ten most deprived places "anywhere" were in Ireland, by an index of its own, and
    the others by four more (#644)."""

    @pytest.mark.parametrize("measure", sorted(conds.WITHIN_ONE - {conds.PRICE_CHANGE}))
    def test_no_list_puts_two_into_one_order(self, cities, measure):
        for within in (None, "UK", "Leeds and Cardiff", "Belfast and Edinburgh"):
            try:
                r = rank(cities, within, sort_by=measure, direction="worst")
            except ValueError as e:
                said = str(e)
                refused = ("each nation makes its own", "no one order of several nations",
                           "not available in", "has the same")  # fmt: skip
                assert any(why in said for why in refused), said
            else:
                assert len(nations(r)) == 1, within

    def test_the_refusal_says_what_to_ask_for(self, cities):
        with pytest.raises(
            ValueError, match="of England, Wales, Scotland and Northern Ireland.*one"
        ) as refused:
            rank(cities, "UK", sort_by="imd")
        assert "England and Wales as one" not in str(refused.value)  # as for the price change
        for nation in ("England", "Wales", "Scotland", "Northern Ireland", "Ireland"):
            assert rank(cities, nation, sort_by="imd", limit=3).results

    def test_around_a_place_near_the_border_it_is_of_the_places_nation(self, cities):
        for place, nation, name in (
            ("Belfast", "N", "Northern Ireland"),
            ("Dublin", "I", "Ireland"),
        ):
            r = rank(cities, place, sort_by="imd", direction="worst", radius_km=200)
            assert nations(r) == {nation} and r.one_nation == nation
            assert f"Only areas in {name} are on this list. Index of multiple deprivation" in r.note
            assert "each nation makes its own, and a place in one says nothing" in r.note
        assert rank(cities, "Belfast", sort_by="imd", radius_km=10).one_nation is None
        assert rank(cities, "Belfast", sort_by="no2", radius_km=200).one_nation is None

    def test_a_nation_without_a_figure_is_no_second_one(self, cities):
        """Nothing to choose between where one nation's areas are the only ones to rank."""
        df = pl.DataFrame({"nation": ["E", "E", "W"], "raw__imd": [0.4, 0.2, None]})
        asked = (cities, df, "indicator:imd", "Deprivation", "raw__imd", None)
        assert conds.of_one_nation(*asked) is None
        with pytest.raises(ValueError, match="This list would be of England and Wales"):
            conds.of_one_nation(cities, df.fill_null(0.1), *asked[2:])

    def test_the_list_has_every_index_of_the_catalogue(self, cities):
        """A measure that two nations' own indexes are sources of is one of them."""
        publishers = ("iod_", "wimd_", "simd_20", "nimdm_", "pobal_")
        for spec in cities.indicators.values():
            own = {p for p in publishers for s in spec.sources if s.startswith(p)}
            if spec.benchmark == "nation" and len(own) > 1:
                assert f"indicator:{spec.id}" in {*conds.OWN_INDEXES, *conds.COUNTED_APART}, spec.id


class TestAPriceIsAPrice:
    """Among "the dearest places in the UK", each by its own nation's scale, £425,000 in Holywood
    stood before £2.8 million in Wimbledon (#649)."""

    PRICE, VIOLENCE = "indicator:house_price", "indicator:crime_violence"

    @staticmethod
    def figures(r) -> list[float]:
        return [a.sort_value for a in r.results]

    @pytest.mark.parametrize("level", ["msoa", "lsoa"])
    @pytest.mark.parametrize("within", ["UK", "Great Britain", None, "Belfast and Edinburgh"])
    @pytest.mark.parametrize("direction", ["best", "worst"])
    def test_a_list_by_price_goes_by_the_pounds(self, cities, level, within, direction):
        r = rank(cities, within, sort_by=self.PRICE, direction=direction, level=level)
        shown = self.figures(r)
        assert shown == sorted(shown, reverse=direction == "worst")
        assert len(nations(r)) >= 2 and "I" not in nations(r)
        end = "dearest" if direction == "worst" else "cheapest"
        assert r.order == f"Sorted by Typical house price, {end} first"

    def test_around_a_place_near_a_border_too(self, cities):
        r = rank(cities, "Edinburgh", sort_by=self.PRICE, radius_km=600)
        assert nations(r) >= {"E", "S", "N"} and self.figures(r) == sorted(self.figures(r))

    def test_it_says_whose_prices_they_are_and_of_when(self, cities):
        r = rank(cities, "UK", sort_by=self.PRICE, direction="worst", limit=5)
        assert r.published_by == {
            "price_paid": ["E", "W"], "ros_house_prices": ["S"], "lps_house_prices_ward": ["N"],
        }  # fmt: skip
        known = cities.manifest["sources"]
        assert "England and Wales: HM Land Registry Price Paid Data" in r.note
        for source in r.published_by:
            assert f"({known[source]['period']['label']})" in r.note
        read = as_read("rank_areas", r, cities)
        assert "Say in one line that they are not all published in the same way" in read["note"]
        assert "published_by" not in read and "within each nation" not in read["order"]

    def test_where_one_office_has_them_all_there_is_nothing_to_say(self, cities):
        for within, by in (
            ("England and Wales", self.PRICE), ("Scotland", self.PRICE),
            ("UK", "indicator:private_rent"), ("UK", self.VIOLENCE), ("UK", "indicator:no2"),
        ):  # fmt: skip
            r = rank(cities, within, sort_by=by, limit=5)
            assert r.published_by == {} and "different sources" not in (r.note or ""), by

    @pytest.mark.parametrize(
        "measure",
        ["private_rent", "council_tax_typical", "price_to_income", "rent_to_income",
         "crime_violence", "crime_burglary", "crime_asb", "crime_theft", "crime_damage_disorder"],
    )  # fmt: skip
    def test_what_is_one_measure_goes_by_its_figure(self, cities, measure):
        """One source has the three nations' crime, by one set of rules, and a comparison calls
        it one measure; what the homes of an area are charged is money."""
        for direction in ("best", "worst"):
            r = rank(cities, "UK", sort_by=f"indicator:{measure}", direction=direction)
            assert self.figures(r) == sorted(self.figures(r), reverse=direction == "worst")
            assert len(nations(r)) >= 2 and "within each nation" not in r.order

    def test_what_each_nation_takes_its_own_way_goes_by_the_score(self, cities):
        r = rank(cities, "UK", sort_by="indicator:students_share")
        scores = [a.sort_score for a in r.results]
        assert scores == sorted(scores, reverse=True) and "within each nation" in r.order
        assert r.published_by == {}

    def test_a_band_d_home_is_another_home_in_each_nation(self, cities):
        """Cardiff's rate is below York's, and a typical home there is charged more."""
        by = {"sort_by": "indicator:council_tax", "level": "lad"}
        for within, named in (("UK", "WS"), ("Great Britain", "WS"), ("Leeds and Cardiff", "W")):
            with pytest.raises(ValueError, match="one that was worth £68,001 to £88,000 in 1991 in"
                               " England") as refused:  # fmt: skip
                rank(cities, within, **by)
            said = str(refused.value)
            assert ("£91,001 to £123,000 in 2003 in Wales" in said) == ("W" in named)
            assert ("£45,001 to £58,000 in 1991 in Scotland" in said) == ("S" in named)
            way_out = "by indicator:council_tax_typical (Council tax (typical home here)): answer"
            assert way_out in said
        assert rank(cities, "England", **by).results
        around = rank(cities, "Cardiff", radius_km=300, **by)
        assert nations(around) == {"W"} and around.one_nation == "W"
        assert "Only areas in Wales are on this list. Council tax" in around.note
        assert "£91,001 to £123,000 in 2003 in Wales. Say so" in around.note  # and no Scotland
        assert "each nation makes its own" not in around.note
        assert way_out in around.note
        # There is none to offer where one of the two is not in it
        for within in ("Leeds and Edinburgh", "Cardiff and Edinburgh"):
            with pytest.raises(ValueError, match="keep the lists apart$"):
                rank(cities, within, **by)
        # From Scotland there is no such bill to offer
        around = rank(cities, "Edinburgh", radius_km=600, **by)
        assert nations(around) == {"S"} and "council_tax_typical" not in around.note
        # One council's areas have one rate, and the list was "of every one of the 8 areas in within
        # 60 km of Berwick", with no word of the 36 in Scotland
        with pytest.raises(ValueError) as refused:
            rank(cities, "Cardiff", radius_km=300, sort_by="indicator:council_tax", level="msoa")
        said = str(refused.value)
        assert re.match(r"Every one of the \d+ areas within 300 km of Cardiff that are in Wales"
                        r" has the same Council tax", said)  # fmt: skip
        assert ". Only areas in Wales are on this list. Council tax" in said and way_out in said
        with pytest.raises(ValueError) as refused:
            rank(cities, "Leeds and Edinburgh", sort_by="indicator:private_rent", level="msoa")
        assert "107 areas in Leeds and Edinburgh that are in England has" in str(refused.value)
        assert "117 of the 224 areas (in Scotland) have no Private rent" in str(refused.value)
        # Nobody has a limit in pounds taken away, on either side of a border
        limit = [{"measure": "council_tax", "at_most": 2_200}]
        assert len(nations(rank(cities, "UK", conditions=limit))) > 1

    def test_how_prices_have_changed_is_over_other_years_in_scotland(self, cities):
        """Both ends of the UK's list were ten of ten in Northern Ireland (#655)."""
        by = {"sort_by": "indicator:price_change"}
        label = {
            nation: cities.manifest["sources"][source]["period"]["label"]
            for nation, source in (
                ("E", "price_paid"), ("S", "ros_house_prices"), ("N", "lps_house_prices_ward"),
            )
        }  # fmt: skip
        assert len({*label.values()}) == 3
        # England with Wales is one list, and Scotland's year is not Northern Ireland's (#673)
        for within, both_named in (("UK", True), ("Great Britain", True),
                                   ("Belfast and Edinburgh", False), ("Leeds and Belfast", False),
                                   ("Leeds and Edinburgh", False)):  # fmt: skip
            with pytest.raises(ValueError, match="Rank within one of them at a time") as refused:
                rank(cities, within, **by)
            said = str(refused.value)
            assert ("at a time, England and Wales as one, and keep" in said) == both_named
            assert ("at a time, and keep the lists apart" in said) != both_named
            names = {"E": "England and Wales" if both_named else "England", "S": "Scotland",
                     "N": "Northern Ireland"}  # fmt: skip
            named = {n for n, name in names.items() if f"{label[n]} in {name}" in said}
            there = {"UK": "ESN", "Great Britain": "ES", "Belfast and Edinburgh": "SN",
                     "Leeds and Belfast": "EN", "Leeds and Edinburgh": "ES"}  # fmt: skip
            assert named == {*there[within]}, said
        both = rank(cities, "England and Wales", limit=300, **by)
        assert nations(both) == {"E", "W"} and both.one_nation is None
        assert self.figures(both) == sorted(self.figures(both), reverse=True)
        assert nations(rank(cities, "Scotland", **by)) == {"S"}
        around = rank(cities, "Edinburgh", radius_km=600, **by)
        assert nations(around) == {"S"} and around.one_nation == "S"
        assert "on this list. House price change makes no one order" in around.note

    def test_each_nation_judges_its_schools_and_nurseries_by_itself(self, cities):
        """The UK's ten best for secondary schools were in Wales, and so were its ten worst, and the
        ten worst for nurseries in Northern Ireland, which grades none (#666)."""
        # Every measure of the theme that more than one nation has
        judged = {i.id for i in cities.scored if i.theme == "education"}
        judged = {i for i in judged if len(set(cities.applicable[i])) > 1}
        assert judged == {"secondary_school_quality", "school_choice", "nursery_access"}
        for measure in sorted(judged):
            by = {"sort_by": f"indicator:{measure}"}
            for within in ("UK", "Great Britain", "Leeds and Cardiff", None):
                for direction in ("best", "worst"):
                    with pytest.raises(ValueError, match="each judges its schools and nurseries in"
                                       " its own way.*Rank within one of them"):  # fmt: skip
                        rank(cities, within, direction=direction, **by)
            assert nations(rank(cities, "Scotland", **by)) == {"S"}
            around = rank(cities, "Leeds", radius_km=400, **by)
            assert nations(around) == {"E"} and around.one_nation == "E"
            assert "Only areas in England are on this list. " in around.note
            # A limit is held to each nation's own figure, as before
            limit = rank(cities, "UK", conditions=[{"measure": measure}])
            assert [f.measure for f in limit.filters] == [f"indicator:{measure}"]
            assert len(nations(limit)) > 1
        # England alone has the results of its schools, and their list is of England
        assert nations(rank(cities, "UK", sort_by="indicator:primary_school_quality")) == {"E"}

    def test_one_price_in_two_nations_is_a_tie(self, cities):
        """It has two scores, and the one with the higher was first."""
        store = Store(serve_dir=cities.serve_dir)
        same = pl.col("lad_nm").is_in(["Cardiff", "Belfast"])
        store.features = store.features.with_columns(
            pl.when(same).then(90_000.0).otherwise("raw__house_price").alias("raw__house_price")
        )
        r = rank(store, "UK", sort_by=self.PRICE)
        tied = [a for a in r.results if a.sort_value == 90_000]
        names = [a.name_en or a.name for a in tied]
        assert nations(SimpleNamespace(results=tied)) == {"W", "N"} and names == sorted(names)

    def test_no_price_in_pounds_is_irelands(self, cities):
        """Its euro would go into the same order."""
        for spec in cities.indicators.values():
            if spec.unit.startswith("£"):
                assert "I" not in (spec.coverage or "I"), spec.id

    async def test_every_door_gives_the_same_order(self, cities):
        from fastmcp import Client

        from lix_api.main import app
        from lix_api.mcp_server import mcp

        asked = {"within": "UK", "sort_by": self.PRICE, "direction": "worst", "limit": 8}
        codes = [a.code for a in rank(cities, **asked).results]
        with TestClient(app) as client:
            got = client.post("/api/v1/rank", json=asked | {"level": "msoa"}).json()
        async with Client(mcp) as c:
            told = (await c.call_tool("rank_areas", asked)).structured_content
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        said = assistant.rank_areas(ctx, **asked).return_value
        assert [a["code"] for a in got["results"]] == [a["code"] for a in told["results"]] == codes
        assert [a.code for a in said.results] == codes and got["published_by"]


class TestDeprivationIsNoLowScore:
    """ "Where are the most deprived places in the UK?" had the remote Highlands twice in six
    times, the lowest by the overall score, and "the index has no direct deprivation measure"
    (#644)."""

    def test_the_lowest_overall_scores_say_what_they_are_not(self, cities):
        r = rank(cities, "UK", direction="worst", limit=5, also_show=["no2"])
        assert r.order.endswith("no order of deprivation: that is indicator:imd, within one nation")
        for how in ({}, {"direction": "worst", "sort_by": "theme:housing"}):
            assert "deprivation" not in rank(cities, "UK", limit=5, **how).order

    async def test_the_words_of_both_tools_name_the_index(self):
        from fastmcp import Client

        from lix_api.mcp_server import mcp

        tool = assistant.agent._function_toolset.tools["rank_areas"]
        own = tool.function_schema.json_schema["properties"]["sort_by"]["description"]
        async with Client(mcp) as c:
            [other] = [t.description for t in await c.list_tools() if t.name == "rank_areas"]
        for said in (own, " ".join(other.split())):
            assert "indicator:imd" in said and "one nation at a time" in said
