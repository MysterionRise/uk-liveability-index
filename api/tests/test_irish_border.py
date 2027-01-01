"""Crime in a list of both sides of the Irish border, where it is not one count (#612).

"Safe places within 30 km of Newry" took one limit, 20 violent offences per 1,000 residents: 83 of
119 areas in Northern Ireland met it and all 34 in Ireland, whose middle is 4."""

import polars as pl
import pytest

from lix_api.agent.brief import as_read
from lix_api.services import compare, ranking
from lix_api.services import conditions as conds
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

BOTH, IRISH, OTHERS = "Belfast and Dublin", "Dublin", "Belfast"
SAID = "Crime is counted one way in Ireland (the Garda's incidents, by station) and another in "


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


@pytest.fixture(autouse=True)
def _served(cities):
    set_store(cities)
    yield
    set_store(None)


def rank(store, within, *conditions, **how):
    conditions = [c if isinstance(c, dict) else {"measure": c} for c in conditions]
    how = {"level": "msoa", "limit": 400, **how}
    return ranking.rank_areas(store, within=within, conditions=conditions, **how)


def codes(result) -> set[str]:
    return {a.code for a in result.results}


# What lets a third of Ireland's areas through, two fifths for antisocial behaviour, and as large a
# share of Northern Ireland's: with the usual limits 61, 78, 22 and 85% of those met them
OWN = {
    "indicator:crime_violence": {"I": 3, "N": 11},
    "indicator:crime_burglary": {"I": 1, "N": 0.7},
    "indicator:crime_asb": {"I": 3, "N": 12},
    "indicator:crime_theft": {"I": 5, "N": 0.6},
}


@pytest.mark.parametrize("level", ["lsoa", "msoa"])
@pytest.mark.parametrize("measure", conds.COUNTED_APART)
def test_the_usual_limit_is_each_sides_own(cities, measure, level):
    """Around Newry burglary let 91 of 119 northern areas through and 1 of 34 Irish ones."""
    own = OWN[measure]
    both, irish, others = (
        rank(cities, w, limit, level=level, limit=3_000)
        for w, limit in [
            (BOTH, measure),
            (IRISH, measure),
            (OTHERS, {"measure": measure, "at_most": own["N"]}),
        ]
    )
    assert codes(both) == codes(irish) | codes(others) and codes(others)
    [f], [i] = both.filters, irish.filters
    # Nobody here is held to the general limit, and it is not said
    assert (f.at_most_by_nation, f.at_most) == (own, max(own.values()))
    assert (i.at_most, i.at_most_by_nation) == (own["I"], {})
    assert f.met == i.met + others.filters[0].met == both.candidates and f.by_default
    higher, lower = sorted(own, key=own.get, reverse=True)
    name = {"I": "Ireland", "N": "Northern Ireland"}
    read = as_read("rank_areas", rank(cities, BOTH, measure, level=level, limit=5), cities)
    said = read["measures"][measure.removeprefix("indicator:")]
    assert f": at most {own[higher]:g} per 1,000 residents a year, in {name[lower]} " in said
    assert f"in {name[lower]} {own[lower]:g}, your own choice" in said
    assert f", in {name[higher]} " not in said


@pytest.mark.parametrize("measure", conds.COUNTED_APART)
def test_a_list_of_one_side_keeps_the_usual_limit(cities, measure):
    usual = conds.DEFAULTS[measure]
    for within in (OTHERS, "Belfast and Leeds"):
        [f] = rank(cities, within, measure).filters
        assert (f.at_most, f.at_most_by_nation) == (usual.at_most, {})
    # Leeds and Belfast count crime in one way, and have one limit in one list
    for within in ("Belfast, Dublin and Leeds", "Dublin and Leeds", "UK and Ireland"):
        [f] = rank(cities, within, measure).filters
        assert (f.at_most, f.at_most_by_nation) == (usual.at_most, {"I": OWN[measure]["I"]})


def test_a_larger_area_says_how_many_of_its_parts_meet_its_own_limit(cities):
    both, irish = (rank(cities, w, also_show=["crime_violence"]) for w in (BOTH, IRISH))
    assert both.results[0].measures["indicator:crime_violence"].parts_met is None
    both, irish = (rank(cities, w, "crime_violence") for w in (BOTH, IRISH))
    met = {a.code: a.measures["indicator:crime_violence"].parts_met for a in both.results}
    own = {a.code: a.measures["indicator:crime_violence"].parts_met for a in irish.results}
    assert own and own.items() <= met.items()


def test_the_near_misses_are_as_near_on_both_sides(cities):
    """Half as much again as the limit is as far on either side, and what an Irish area misses is
    Ireland's limit."""
    r = rank(cities, BOTH, "crime_violence", {"measure": "gp_distance", "at_most": 1})
    [limit] = [f for f in r.filters if f.measure == "indicator:crime_violence"]
    assert not r.results and len(r.near_misses) == 3
    for near in r.near_misses:
        most = 3 if near.code[0] == "I" else 11
        over = {m.measure: m.value for m in near.misses}
        assert "indicator:gp_distance" in over
        assert over.get("indicator:crime_violence", most + 1) > most
    df = conds.pl.DataFrame({"nation": ["I", "N", "I", "N"], limit.measure: [4.5, 16.5, 3.0, 11.0]})
    gaps = df.select(conds._gap(limit, 10.0)).to_series().to_list()
    assert gaps[0] == pytest.approx(gaps[1]) and gaps[0] > 0 and gaps[2:] == [0, 0]


def test_an_irish_near_miss_says_what_it_misses(cities):
    """3.3 is over Ireland's limit and under Northern Ireland's: it was near for no reason."""
    r = rank(cities, BOTH, "crime_violence", {"measure": "gp_distance", "at_most": 250})
    over = [m.value for n in r.near_misses for m in n.misses if m.measure.endswith("violence")]
    assert len(r.near_misses) == 3 and all(n.misses for n in r.near_misses)
    assert over and all(3 < value < 11 for value in over)


class TestANumberThatIsGiven:
    """ "Fewer than 10 violent crimes per 1,000 residents" without a place filtered nothing, for
    Ireland counts crime another way: the list had nothing to do with the wish (#626)."""

    @pytest.mark.parametrize("measure", conds.COUNTED_APART)
    def test_it_holds_for_the_uk_and_no_irish_area_is_listed(self, cities, measure):
        given = {"measure": measure, "at_most": 5}
        for within, why in ((None, "score"), ("UK and Ireland", "crime"), (BOTH, "crime")):
            r = rank(cities, within, given, "gp_distance")
            assert (r.side.of, r.side.why) == ("uk", why) and not r.not_checked
            assert r.results and not {c for c in codes(r) if c[0] == "I"}
            assert all(a.measures[measure].value <= 5 for a in r.results)
            [f] = [f for f in r.filters if f.measure == measure]
            assert (f.at_most, f.at_most_by_nation, f.by_default) == (5, {}, False)
        # As if only the UK had been asked about
        belfast = rank(cities, OTHERS, given, "gp_distance")
        assert codes(r) == codes(belfast) and (r.total, belfast.side) == (belfast.total, None)

    @pytest.mark.parametrize("level", ["lsoa", "msoa", "lad"])
    def test_at_every_level(self, cities, level):
        r = rank(cities, None, {"measure": "crime_violence", "at_most": 60}, level=level)
        assert r.results and not {c for c in codes(r) if c[0] == "I"}

    def test_the_note_says_first_why_no_irish_area_is_there(self, cities):
        given = {"measure": "crime_violence", "at_most": 10}
        r = rank(cities, BOTH, given)
        assert r.note.startswith(
            "No area in Ireland is on this list: crime is counted another way there, and the "
            "user's number (Violent and sexual offences at most 10 per 1,000 residents a year) was "
            "read in the terms of the UK. Say that first. For areas in Ireland, rank again within "
            "Ireland, or without the number"
        )
        read = as_read("rank_areas", r.model_dump_json(), cities)
        assert read["side"]["of"] == "uk" and read["note"].startswith("No area in Ireland")
        # And doing so gives one
        assert rank(cities, "Ireland", given).results
        # It does not say that the two are in one list, or what the limit would be there
        assert SAID not in r.note

    def test_a_list_around_an_irish_place_is_of_irelands_count(self, cities):
        """Dundalk, and Newry 20 km away: the number is that of the place asked about."""
        given = {"measure": "crime_violence", "at_most": 8}
        for place, side in (("Dublin", "ireland"), ("Belfast", "uk")):
            r = rank(cities, place, given, radius_km=200)
            assert r.side.of == side and r.results
            assert {c[0] == "I" for c in codes(r)} == {side == "ireland"}
        [f] = rank(cities, "Dublin", given, radius_km=200).filters
        assert (f.at_most, f.at_most_by_nation) == (8, {})

    def test_the_side_has_the_figure_that_the_list_is_in_the_order_of(self, cities):
        """40 km around Dundalk, by the house price: Ireland has none, and the call failed."""
        given = {"measure": "crime_violence", "at_most": 30}
        price = {"sort_by": "indicator:house_price", "radius_km": 200}
        for place in ("Dublin", "Belfast"):
            r = rank(cities, place, given, **price)
            assert (r.side.of, r.side.why, r.sort_by) == ("uk", "crime", "indicator:house_price")
            assert r.results and {c[0] for c in codes(r)} == {"N"}
            assert r.sort_missing == 0 and all(a.sort_value for a in r.results)
            turned = (
                "Ireland has no Typical house price, which the list is in the order of. So the "
                "user's number (Violent and sexual offences at most 30 per 1,000 residents a year) "
                "was read in the terms of the UK. Say that first. For areas in Ireland, rank again "
                "within Ireland in another order"
            )
            assert (turned in r.note) is (place == "Dublin")
        # The other way round: a measure that only Ireland has
        r = rank(cities, "Belfast", given, sort_by="indicator:bus_access", radius_km=200)
        assert r.side.of == "ireland" and {c[0] for c in codes(r)} == {"I"}
        # With nothing on the other side it is said as before
        with pytest.raises(ValueError, match="Typical house price is not available in Ireland"):
            rank(cities, "Dublin", given, sort_by="indicator:house_price", radius_km=10)

    def test_a_figure_that_neither_side_has_turns_no_list(self):
        side = conds.OneSide(of="ireland", why="crime")
        for its, other, turned in ((None, None, False), (None, 1.0, True), (1.0, 1.0, False)):
            df = pl.DataFrame(
                {"nation": ["I", "N"], "x": [its, other]}, schema_overrides={"x": float}
            )
            assert conds.side_with(side, df, "x")[1] is turned

    def test_near_misses_are_of_the_same_side(self, cities):
        r = rank(cities, BOTH, {"measure": "crime_violence", "at_most": 0.01})
        assert not r.results and len(r.near_misses) == 3
        assert all(n.code[0] != "I" for n in r.near_misses)

    def test_without_one_or_on_one_side_no_area_is_left_behind(self, cities):
        given = {"measure": "crime_violence", "at_most": 10}
        for within, limit in (
            (IRISH, given),
            (OTHERS, given),
            ("Leeds", given),
            (BOTH, "crime_violence"),
            (BOTH, {"measure": "theme:safety", "at_least": 40}),
            (BOTH, {"measure": "gp_distance", "at_most": 900}),
        ):
            r = rank(cities, within, limit)
            assert r.side is None and "is on this list" not in r.note, within
        assert len({c[0] for c in codes(r)}) == 2


@pytest.mark.parametrize(
    "how",
    [
        {"conditions": ("crime_violence",)},
        {"conditions": ("theme:safety",)},
        {"sort_by": "indicator:crime_burglary"},
        {"sort_by": "theme:safety"},
        {"also_show": ["crime_theft"]},
        {"also_show": ["theme:safety"]},
    ],
    ids=str,
)
def test_the_list_says_that_it_is_not_one_count(cities, how):
    how = dict(how)
    conditions = how.pop("conditions", ())
    both = rank(cities, BOTH, *conditions, limit=9, **how)
    assert f"{SAID}Northern Ireland: say so" in both.note
    assert "call neither side the safer" in both.note
    of_the_theme = "The Safety score compares an area with its own nation's" in both.note
    assert of_the_theme is ("theme:safety" in str((conditions, how)))
    assert SAID in as_read("rank_areas", both.model_dump_json(), cities)["note"]
    for one in (IRISH, OTHERS, "Leeds and Cardiff"):
        assert SAID not in (rank(cities, one, *conditions, **how).note or "")


def test_a_list_without_crime_says_nothing_of_it(cities):
    assert SAID not in rank(cities, BOTH, "gp_distance", also_show=["no2"]).note


def test_in_the_order_of_crime_neither_side_comes_first_for_its_count(cities):
    """By the score that each nation's areas have among their own."""
    r = rank(cities, BOTH, sort_by="indicator:crime_violence")
    scores = [a.sort_score for a in r.results]
    assert scores == sorted(scores, reverse=True) and "within each nation" in r.order


def test_the_measures_are_those_that_a_comparison_calls_not_one(cities):
    """A measure of crime that Ireland gets later is one of them, or is one count there."""
    apart = {
        f"indicator:{i.id}"
        for i in cities.indicators.values()
        if i.theme == "safety"
        and "I" in (i.coverage or ())
        and any(compare._across(cities, i.id, [n, "I"]) for n in "EWSN" if n in (i.coverage or ()))
    }
    assert apart == {*conds.COUNTED_APART}
    assert all("I" in conds.DEFAULTS[m].by_nation for m in conds.COUNTED_APART)
