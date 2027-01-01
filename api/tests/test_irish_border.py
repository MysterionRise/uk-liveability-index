"""Crime in a list of both sides of the Irish border, where it is not one count (#612).

"Safe places within 30 km of Newry" took one limit, 20 violent offences per 1,000 residents: 83 of
119 areas in Northern Ireland met it and all 34 in Ireland, whose middle is 4."""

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
    for within in ("Belfast, Dublin and Leeds", "Dublin and Leeds", None):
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


@pytest.mark.parametrize("measure", conds.COUNTED_APART)
def test_a_number_that_is_given_holds_on_no_two_sides(cities, measure):
    r = rank(cities, BOTH, {"measure": measure, "at_most": 10}, "gp_distance")
    assert [(n.measure, n.reason, n.instead) for n in r.not_checked] == [
        (measure, "no_shared_scale", None)
    ]
    assert [f.measure for f in r.filters] == ["indicator:gp_distance"]
    assert "is counted another way in Ireland, so one number does not hold on both sides" in r.note
    assert "without a number, each side is held to its own usual limit" in r.note
    for one in (IRISH, OTHERS, "Leeds"):
        alone = rank(cities, one, {"measure": measure, "at_most": 10})
        assert [f.at_most for f in alone.filters] == [10] and not alone.not_checked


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
