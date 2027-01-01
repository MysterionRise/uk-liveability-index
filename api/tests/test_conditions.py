"""A ranking with conditions (#489): a question with several needs is answered on all of them.
Asked for somewhere "near the sea, no flooding, a doctor without the car", one of the three was
ranked and the others were dropped."""

import json
import math
import os
import re
import subprocess
import sys

import polars as pl
import pytest
from fastapi.testclient import TestClient

from lix_api.models import MAX_ALSO_SHOW, MAX_CONDITIONS, Condition
from lix_api.services import catalogue, ranking, scoring
from lix_api.services import conditions as conds
from lix_api.services.scoring import INDICATOR_WORDS, THEME_WORDS, figure, figure_of
from lix_api.store import Store
from lix_core.config import load_indicators
from lix_core.paths import get_project_root

ROOT = get_project_root()
DEMO = ROOT / "fixtures" / "demo" / "serve"
NATIONS = {"E": "England", "W": "Wales", "S": "Scotland", "N": "Northern Ireland", "I": "Ireland"}


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=DEMO)


def rank(store, *conditions, **asked):
    """Neighbourhoods that meet ``conditions``, each a measure or (measure, limits)."""
    conditions = [c if isinstance(c, dict) else {"measure": c} for c in conditions]
    return ranking.rank_areas(store, **{"level": "msoa", "conditions": conditions, **asked})


def inside(f, value) -> bool:
    return (
        value is not None
        and (f.at_most is None or value <= f.at_most)
        and (f.at_least is None or value >= f.at_least)
    )


class TestTheTableOfLimits:
    def test_every_measure_has_a_limit_or_can_be_no_condition(self):
        """A new measure is in neither until somebody has thought about what "near" or "low"
        means for it, or whether it is about the people who live there."""
        config = load_indicators()
        measures = {f"indicator:{i.id}" for i in config.indicators}
        measures |= {f"theme:{t}" for t in config.themes}
        measures |= {"overall", conds.URBAN}
        assert set(conds.DEFAULTS) | set(conds.NOT_CONDITIONS) == measures
        assert not set(conds.DEFAULTS) & set(conds.NOT_CONDITIONS)

    def test_each_limit_is_one_figure_with_a_reason(self):
        limits = [*conds.DEFAULTS.items(), *((m, e.limit) for m, e in conds.ENDS.items())]
        for measure, d in limits:
            assert (d.at_most is None) != (d.at_least is None), measure
            assert len(d.why) > 5 and set(d.by_nation) <= set(NATIONS), measure

    def test_a_limit_is_on_the_side_that_people_ask_for(self):
        specs = load_indicators().by_id()
        for measure, d in conds.DEFAULTS.items():
            kind, _, ident = measure.partition(":")
            lower = kind == "indicator" and specs[ident].direction == "lower_better"
            assert (d.at_most is not None) == lower, measure

    def test_who_lives_there_is_no_condition(self):
        for i in ("aged_65_plus", "under_16", "students_share", "households_with_children",
                  "household_income", "claimant_rate", "income_deprivation", "imd", "good_health",
                  "owner_occupied", "no_car", "overcrowded_households", "persons_per_room",
                  "sustainable_commute", "price_to_income", "rent_to_income"):  # fmt: skip
            assert conds.NOT_CONDITIONS[f"indicator:{i}"] == "about_people", i
        assert conds.NOT_CONDITIONS["theme:community"] == "about_people"

    def test_what_is_offered_instead_can_be_a_condition(self):
        known = {i.id for i in load_indicators().indicators}
        for measure, chain in conds.INSTEAD.items():
            assert conds._named(measure) in {*conds.DEFAULTS, *conds.NOT_CONDITIONS}, measure
            assert all(conds._named(m) in conds.DEFAULTS for m in chain), measure
        assert set(conds.WORDS.values()) <= known

    def test_the_page_gets_the_table_from_the_catalogue(self, cities):
        info = {i.id: i.condition for i in catalogue.list_indicators(cities)}
        assert info["station_distance"].model_dump() == {
            "at_most": 1200, "at_least": None, "by_nation": {},
        }  # fmt: skip
        assert info["crime_violence"].by_nation == {"I": 3}
        assert info["students_share"] is None and info["housing_condition"] is None
        for measure in conds.DEFAULTS:
            if measure.startswith("indicator:"):
                assert info[measure.partition(":")[2]] == conds.default_limit(measure)
        themes = catalogue.presets(cities)["themes"]
        assert themes["safety"]["condition"]["at_least"] == 60
        assert themes["community"]["condition"] is None
        assert catalogue.presets(cities)["overall"]["condition"]["at_least"] == 60

    def test_the_limit_is_the_nations_own_where_the_areas_are_all_in_it(self, cities):
        """Under 20 violent crimes is every area of Ireland, whose stations count another way."""

        def limit(measure, **scope):
            [f] = rank(cities, measure, **scope).filters
            assert f.by_default
            return f.at_most if f.at_most is not None else f.at_least

        assert limit("crime_violence", within="Dublin") == 3
        assert limit("crime_violence", within="Leeds") == limit("crime_violence") == 20
        assert limit("council_tax", within="Edinburgh") == 1_650
        # Scotland's and Wales's schools have no ratings, and their figure is another
        assert limit("secondary_school_quality", within="Leeds") == 0.62
        for city in ("Edinburgh", "Cardiff"):
            assert limit("secondary_school_quality", within=city) == 0.6
        # Of several nations only those with the measure count: Scotland alone has none of it
        assert limit("pm25", within="Leeds") == 6 and limit("pm25") == 5


class TestEveryMeasureInEveryNation:
    """Each is applied, or is named with the reason: no error and no unexplained empty list."""

    @pytest.fixture(scope="class")
    def figures(self, cities) -> dict[str, list]:
        """Nation → its areas with every measure that can be shown, asked for eight at a time:
        what a condition is held against here."""
        every = [m for m in (*conds.DEFAULTS, *conds.NOT_CONDITIONS)]
        out = {}
        for n, name in NATIONS.items():
            rows: dict[str, dict] = {}
            for i in range(0, len(every), MAX_ALSO_SHOW):
                r = rank(cities, within=name, also_show=every[i : i + MAX_ALSO_SHOW], limit=5_000)
                assert len(r.results) == r.total == r.candidates
                for a in r.results:
                    values = rows.setdefault(a.code, {})
                    values |= {m: f.value for m, f in a.measures.items()}
            out[n] = rows
        return out

    @pytest.mark.parametrize("nation", NATIONS)
    def test_a_condition_lists_the_areas_whose_figure_is_inside_it(self, cities, figures, nation):
        rows = figures[nation]
        for measure in conds.DEFAULTS:
            # In the order of the overall score our own limit on that would hold nobody
            by = "indicator:rainfall" if measure == "overall" else "overall"
            r = rank(cities, measure, within=NATIONS[nation], sort_by=by, limit=5_000)
            has = [v for v in (a.get(measure) for a in rows.values()) if v is not None]
            if not has:
                [left] = r.not_checked
                assert left.reason in ("not_in_nation", "no_figure"), measure
                assert (r.filters, r.shown, r.candidates) == ([], [], r.total), measure
                assert left.label in r.note, measure
                continue
            [f] = r.filters
            assert r.not_checked == [] and f.by_default, measure
            met = {code for code, values in rows.items() if inside(f, values.get(measure))}
            assert {a.code for a in r.results} == met, measure
            assert (f.met, f.missing) == (len(met), len(rows) - len(has)), measure
            assert (r.hardest is None) == bool(met), measure

    @pytest.mark.parametrize("nation", NATIONS)
    def test_what_is_no_condition_is_said_and_can_still_be_shown(self, cities, figures, nation):
        for measure, reason in conds.NOT_CONDITIONS.items():
            r = rank(cities, measure, within=NATIONS[nation], also_show=[measure], limit=1)
            assert [n.reason for n in r.not_checked] == [reason], measure
            assert r.filters == [] and r.candidates == r.total, measure
            shown = any(measure in values for values in figures[nation].values())
            assert [m.measure for m in r.shown] == ([measure] if shown else []), measure


class TestAQuestionWithSeveralNeeds:
    NEEDS = (
        {"measure": "station", "at_most": 1_500}, "flooding",
        {"measure": "Distance to nearest GP practice"},
    )  # fmt: skip

    def test_every_listed_area_meets_all_and_shows_its_figures(self, cities):
        r = rank(cities, *self.NEEDS, within="Leeds", also_show=["indicator:tree_canopy", "gp"])
        assert [f.measure for f in r.filters] == [
            "indicator:station_distance", "indicator:flood_risk", "indicator:gp_distance",
        ]  # fmt: skip
        assert [f.by_default for f in r.filters] == [False, True, True]
        assert [m.measure for m in r.shown] == [
            *(f.measure for f in r.filters), "indicator:tree_canopy",
        ]  # fmt: skip
        assert 0 < r.candidates < min(f.met for f in r.filters)
        for area in r.results:
            assert list(area.measures) == [m.measure for m in r.shown]
            assert all(inside(f, area.measures[f.measure].value) for f in r.filters)

    def test_a_question_with_no_conditions_reads_as_before(self, store):
        r = ranking.rank_areas(store, within="Leeds", level="msoa")
        assert (r.filters, r.not_checked, r.shown, r.near_misses, r.hardest) == (
            [],
            [],
            [],
            [],
            None,
        )
        assert all(a.measures == {} for a in r.results)

    def test_an_average_says_how_many_of_its_parts_meet_the_limit(self, store):
        """Chapel Allerton's two small areas are 800 m and 2,500 m from a doctor."""
        near = {"measure": "gp_distance", "at_most": 2_000}
        r = rank(store, near, within="Leeds", also_show=["no2"])
        parts = {a.name: a.measures["indicator:gp_distance"] for a in r.results}
        assert (parts["Chapel Allerton"].parts_met, parts["Chapel Allerton"].parts) == (1, 2)
        assert (parts["Headingley"].parts_met, parts["Headingley"].parts) == (2, 2)
        assert {a.measures["indicator:no2"].parts_met for a in r.results} == {None}
        small = rank(store, near, within="Leeds", level="lsoa").results
        assert {(a.measures["indicator:gp_distance"].parts_met) for a in small} == {None}

    def test_a_figure_beside_an_area_is_the_one_every_result_gives(self, cities):
        by = "indicator:house_price"
        r = rank(cities, "theme:safety", within="Leeds", sort_by=by, also_show=[by, "overall"])
        for a in r.results:
            assert a.measures[by].value == a.sort_value == a.median_price
            assert a.measures["theme:safety"].value == a.themes["safety"]
            assert a.measures["overall"].value == a.overall

    def test_two_conditions_on_one_measure_are_one(self, store):
        cap = {"measure": "house_price", "at_most": 400_000}
        r = rank(store, cap, "house_price", {"measure": "price", "at_least": 250_000},
                 max_median_price=350_000)  # fmt: skip
        [f] = r.filters
        assert (f.at_least, f.at_most, f.by_default) == (250_000, 350_000, False)
        # A limit that somebody gave takes the default's place, whichever came first
        [f] = rank(store, "house_price", cap).filters
        assert (f.at_most, f.by_default) == (400_000, False)

    def test_the_older_ways_to_limit_a_list_are_conditions(self, cities):
        old = rank(cities, within="Leeds", max_median_price=250_000, limit=200,
                   min_theme_scores={"safety": 40})  # fmt: skip
        new = rank(cities, {"measure": "house_price", "at_most": 250_000}, within="Leeds",
                   *[{"measure": "theme:safety", "at_least": 40}], limit=200)  # fmt: skip
        assert old.model_dump() == new.model_dump() and old.results

    def test_a_mean_that_prints_as_the_limit_meets_it(self):
        """Practices rated Good, 0.75 each, had a mean of 0.7499999."""
        values = [0.7499999999, 0.75, 1200.0004, 12.34564999, 1234567.8914, 0.0, -3.4999999, None,
                  99.99999, 0.9999999, 5e-8]  # fmt: skip
        shown = pl.DataFrame({"v": values}).select(figure_of(pl.col("v")))["v"].to_list()
        assert shown == pytest.approx([figure(v) if v is not None else None for v in values])
        assert shown[0] == 0.75 and math.copysign(1, shown[5]) == 1

    def test_a_limit_that_is_an_areas_own_figure_is_met(self, cities):
        """Each area is held against the figure printed beside it, and not against the mean of
        its parts behind that: one half of them would miss it by the seventh decimal."""
        shown = {"within": "Leeds", "also_show": ["no2"], "limit": 60}
        for a in rank(cities, **shown).results:
            own = a.measures["indicator:no2"].value
            for side in ("at_most", "at_least"):
                r = rank(cities, {"measure": "no2", side: own}, within="Leeds", limit=500)
                assert a.code in {x.code for x in r.results}, (a.name, side, own)

    def test_areas_that_all_have_none_of_it_are_a_tie_and_no_error(self, cities):
        """Among the quiet areas, the quietest were refused: every one has 0, and so it was
        "published for the area they share (a council)"."""
        quiet = {"measure": "aircraft_noise", "at_most": 0}
        r = rank(cities, quiet, within="Belfast", sort_by="indicator:aircraft_noise", limit=5)
        assert 5 < r.candidates < r.total and {a.sort_value for a in r.results} == {0.0}
        assert r.tied_with_last == r.candidates


class TestWhatCannotBeChecked:
    def test_the_rest_is_applied_and_it_is_named(self, cities):
        r = rank(cities, "flood_risk", "bus", "no2", within="Belfast")
        assert [f.measure for f in r.filters] == ["indicator:bus_frequency", "indicator:no2"]
        assert r.candidates
        [flood] = r.not_checked
        assert (flood.asked, flood.reason, flood.nations) == ("flood_risk", "not_in_nation", ["N"])
        assert "Homes at risk of flooding is not measured in Northern Ireland" in r.note
        assert "Not checked, so say that" in r.note

    @pytest.mark.parametrize(
        ("asked", "within", "instead"),
        [
            ("rail_service", "Belfast", "indicator:station_distance"),
            ("private_rent", "Edinburgh", "indicator:house_price"),
            ("crime_violence", "Edinburgh", "indicator:recorded_crime"),
            ("council_tax", "Belfast", "indicator:domestic_rates"),
            ("primary_school_quality", "Cardiff", "indicator:school_choice"),
            ("bus_access", "Edinburgh", "indicator:bus_frequency"),
            ("house_price", "Dublin", None),
            ("price_to_income", "Leeds", "indicator:house_price"),
            ("rent_to_income", "Leeds", "indicator:private_rent"),
            ("rent_to_income", "Edinburgh", "indicator:house_price"),
            # Names that are none
            ("distance to the station", "Dublin", "indicator:station_distance"),
            ("gp_distnace", "Leeds", "indicator:gp_distance"),
            ("flood zone", "Leeds", "indicator:flood_risk"),
            ("flood zone", "Belfast", None),
            ("ethnicity", "Leeds", None),
            ("golf", "Leeds", None),
            ("cheap rent to pay", "Leeds", "indicator:private_rent"),
            ("hills for walking at weekends", "Leeds", "indicator:hilliness"),
        ],
    )
    def test_the_closest_measure_there_is_named(self, cities, asked, within, instead):
        [left] = rank(cities, asked, within=within).not_checked
        assert (left.instead and left.instead.measure) == instead
        if instead:
            assert rank(cities, instead, within=within).filters

    def test_a_measure_to_show_that_is_not_there_is_named_too(self, cities):
        r = rank(cities, within="Dublin", also_show=["house_price", "vibes", "bus", "Vibes"])
        assert [m.measure for m in r.shown] == ["indicator:bus_frequency"]
        assert [(n.asked, n.reason) for n in r.not_checked] == [
            ("house_price", "not_in_nation"), ("vibes", "unknown_measure"),
        ]  # fmt: skip

    def test_a_nation_that_lacks_it_is_counted_and_named(self, store):
        """In a scope of several nations the others' areas are still held against it."""
        cap = {"measure": "house_price", "at_most": 400_000}
        r = rank(store, cap, limit=50, within="UK and Ireland")
        [f] = r.filters
        assert (r.total, f.missing) == (7, 2) and f.met == r.candidates > 0
        assert "2 of the 7 areas (in Ireland) have no Typical house price" in r.note
        assert r.not_checked == []

    def test_a_councils_one_figure_is_said_to_be_the_councils(self, cities):
        said = "Published for whole councils"
        r = rank(cities, {"measure": "rent", "at_most": 5_000}, within="Leeds")
        assert f"{said}, so each area has its council's figure" in r.note
        assert "Private rent (council average). Say so" in r.note
        # Two nations: Wales has its councils' school results, England each school's
        both = rank(cities, "secondary_school_quality", also_show=["rent"]).note
        assert "Good secondary schools nearby (in Wales)" in both
        assert said not in (rank(cities, "gp", within="Leeds").note or "")
        assert said not in (rank(cities, "rent", level="lad").note or "")
        # A few areas of Belfast have their council's price, for want of sales of their own
        assert said not in (rank(cities, "house_price", within="Belfast").note or "")


class TestAWordMeansAMeasure:
    """ "A theme score is not an answer about buses or air": a word that is a theme's for a
    weighting is, as a condition, the measure with a figure to hold a limit against."""

    @pytest.mark.parametrize(
        ("word", "measure"),
        [
            ("flooding", "indicator:flood_risk"), ("gp", "indicator:gp_distance"),
            ("broadband", "indicator:gigabit_broadband"), ("parks", "indicator:green_space_access"),
            ("Station", "indicator:station_distance"), ("trains", "indicator:station_distance"),
            ("buses", "indicator:bus_frequency"), ("sea", "indicator:coast_distance"),
            ("rent", "indicator:private_rent"), ("rain", "indicator:rainfall"),
            ("urban_share", "urban_share"), ("Residents in urban areas", "urban_share"),
            ("shops", "indicator:shops"), ("students", "indicator:students_share"),
            ("safety", "theme:safety"), ("Schools & childcare", "theme:education"),
            ("crime", "theme:safety"), ("schools", "theme:education"),
            ("theme:schools", "theme:education"), ("indicator:safety", "theme:safety"),
            ("theme:station_distance", "indicator:station_distance"), ("overall", "overall"),
            ("indicator:no2", "indicator:no2"), ("vibes", None), ("", None), ("indicator:", None),
            # In capitals, with accents, in the singular or the plural, joined in another way
            ("CAFÉS", "indicator:food_and_drink"), ("café", "indicator:food_and_drink"),
            ("Beach", "indicator:bathing_water_distance"),
            ("A&E", "indicator:hospital_ae_distance"),
            ("swimming pools", "indicator:swimming_pool_distance"),
            ("libraries", "indicator:library_distance"), ("schools_childcare", "theme:education"),
            ("anti-social", "indicator:crime_asb"),
            ("NO₂", "indicator:no2"), ("shop", "indicator:supermarket_distance"),
            # Homes, and no flat ground
            ("flats", None),
        ],
    )  # fmt: skip
    def test_it(self, cities, word, measure):
        assert conds.match_measure(cities, word) == measure

    def test_no_everyday_word_is_lost(self, cities):
        for word in WORDS:
            assert conds.match_measure(cities, word), word


# Every entry of the tables of words
WORDS = [*INDICATOR_WORDS, *THEME_WORDS, *conds.WORDS, *conds.PEOPLE, *conds._ENDED]
# What may stand around one: some of it turns the word round, some says nothing, some is noise
BEFORE = "a the no not without less more some few low little too proper somewhere near and xyz ! -"
AFTER = "too nearby enough please and or not xyz ! ?"


class TestOnlyAWholeEntryIsRead:
    """The reader of phrases took "nowhere too hilly" rightly, and turned "quiet too", "low
    budget", "a few hills" and "more rain" round. Reading a sentence is for whoever can: a
    phrase is no measure, whatever it says, and the answer to it is to give one by its id."""

    @pytest.mark.parametrize(
        "around",
        [*(f"{b} %s" for b in BEFORE.split()), *(f"%s {a}" for a in AFTER.split()),
         "!%s", "%s!", "%s%s", "%s, %s"],
    )  # fmt: skip
    def test_a_word_with_anything_around_it_is_no_measure(self, cities, around):
        phrases = {around.replace("%s", word) for word in WORDS}
        assert len(phrases) == len(set(WORDS)) > 150
        # "Shops nearby" is a measure's own label
        phrases -= {i.label.lower() for i in cities.indicators.values()}
        read = conds.read(cities, [{"measure": p} for p in sorted(phrases)], None)
        assert {a.asked: a.measure for a in read if a.measure} == {}

    # "Slope" said neither flat nor hilly, and was taken for flat beside "hills" for hilly
    @pytest.mark.parametrize(
        "asked", ["quiet too", "low budget", "a few hills", "no students", "slope", "slopes"]
    )
    def test_it_is_said_with_what_to_do(self, cities, asked):
        r = rank(cities, asked, within="Leeds")
        [left] = r.not_checked
        assert (left.reason, left.measure, r.filters) == ("unknown_measure", None, [])
        assert f'"{asked}": give one by its id, with at_most or at_least' in r.note

    @pytest.mark.parametrize("word", conds.PEOPLE)
    def test_a_word_for_people_is_about_people(self, cities, word):
        [left] = rank(cities, word, within="Leeds").not_checked
        assert left.reason == "about_people"


class TestAWordMeansAnEnd:
    """ "Hills" gave the same areas as "flat", at most 5%, and nothing said that it was turned
    round. So did "windy", "noisy", "rainy" and "expensive" (at most £250,000)."""

    # Every word of both ends, and what it means
    WORDS = {
        "urban_share": ("urban city cities", "rural countryside"),
        "indicator:hilliness": ("flat", "hilly hill hills steep mountains"),
        "indicator:noise_exposure": ("quiet peaceful", "noisy loud"),
        "indicator:rainfall": ("dry drier", "wet wetter rainy"),
        "indicator:wind_speed": ("sheltered calm", "windy windswept"),
        "indicator:snow_days": ("", "snowy"),
        "indicator:house_price": ("cheap cheaper affordable budget", "expensive pricey"),
    }

    def test_every_word_of_the_table_is_tried_here(self):
        for measure, (usual, other) in self.WORDS.items():
            ends = conds.ENDS[measure]
            assert {*usual.split(), *other.split()} == {
                w for w in (*ends.usual, *ends.other) if " " not in w
            }
        assert set(self.WORDS) == set(conds.ENDS)

    @pytest.mark.parametrize("measure", WORDS)
    def test_the_two_ends_take_opposite_limits(self, cities, measure):
        def found(word):
            r = rank(cities, word, limit=5_000)
            [f] = r.filters
            assert (f.measure, f.by_default, r.not_checked) == (measure, True, []), word
            assert all(inside(f, a.measures[measure].value) for a in r.results), word
            return f, {a.code for a in r.results}

        usual, other = (words.split() for words in self.WORDS[measure])
        default = conds.default_limit(measure)
        for word in usual:
            f, _ = found(word)
            assert (f.at_most, f.at_least) == (default.at_most, default.at_least), word
        _, one_end = found(measure)
        for word in other:
            f, codes = found(word)
            assert (f.at_most is None) != (default.at_most is None), word
            assert codes and one_end and not codes & one_end, word

    def test_both_ends_at_once_are_met_by_none(self, cities):
        """The second was passed over, as if it said the same."""
        r = rank(cities, "flat", "hilly", within="Leeds")
        [f] = r.filters
        assert (f.at_least, f.at_most, f.by_default, r.candidates) == (8, 5, True, 0)

    @pytest.mark.parametrize(
        ("asked", "limits"),
        [
            # All of Sheffield was listed, and nothing said that the hills had gone
            ([{"measure": "hilliness", "at_most": 3}, "hills"], (3, 8)),
            ([{"measure": "house_price", "at_most": 200_000}, "expensive"], (200_000, 400_000)),
            ([{"measure": "coast_distance", "at_least": 30}, "sea"], (5, 30)),
        ],
    )
    def test_a_word_against_a_limit_is_not_dropped(self, cities, asked, limits):
        for conditions in (asked, asked[::-1]):
            r = rank(cities, *conditions, within="Leeds")
            [f] = r.filters
            assert (f.at_most, f.at_least, f.by_default) == (*limits, False)
            assert (r.candidates, r.results, r.near_misses) == (0, [], [])
            assert r.contradictory == [f.measure]  # which says more than three near misses (#614)

    def test_rural_among_the_urban_areas_is_nowhere(self, cities):
        """It listed urban areas."""
        r = rank(cities, "rural", urban=True, level="lsoa", within="Leeds")
        [f] = r.filters
        assert (f.at_least, f.at_most, r.candidates) == (50, 50, 0)

    def test_a_limit_takes_the_place_of_the_usual_one_on_its_side(self, cities):
        [f] = rank(cities, "flat", {"measure": "hilliness", "at_most": 7}, within="Leeds").filters
        assert (f.at_most, f.at_least, f.by_default) == (7, None, False)

    def test_a_limit_that_is_given_holds_for_either(self, cities):
        [f] = rank(cities, {"measure": "hills", "at_most": 3}, within="Leeds").filters
        assert (f.at_most, f.at_least, f.by_default) == (3, None, False)
        [f] = rank(cities, {"measure": "rural", "at_most": 0}, within="Leeds").filters
        assert (f.measure, f.at_most) == ("urban_share", 0)

    def test_urban_and_rural_are_what_the_older_choice_gives(self, cities):
        for word, urban in (("urban", True), ("rural", False)):
            new, old = rank(cities, word, limit=500), rank(cities, urban=urban, limit=500)
            assert [a.code for a in new.results] == [a.code for a in old.results] and new.results

    def test_a_weighting_keeps_its_own_meaning(self, cities):
        assert scoring.match_indicator(cities, "rainy") == "wet_days"
        assert scoring.match_indicator(cities, "noisy") == "noise_exposure"
        assert scoring.match_indicator(cities, "hills") is None


class TestWhenFewOrNoneMeetThem:
    def test_the_nearest_misses_and_the_hardest(self, store):
        """Four neighbourhoods in Britain with a doctor at 377, 1,676, 376 and 577 m, and
        prices of £299,000, £284,000, £485,000 and £270,000."""
        r = rank(store, {"measure": "gp_distance", "at_most": 400},
                 {"measure": "house_price", "at_most": 250_000}, limit=50)  # fmt: skip
        assert (r.candidates, r.results) == (0, [])
        assert {f.measure: f.met for f in r.filters}[r.hardest] == min(f.met for f in r.filters)
        assert len(r.near_misses) == 3
        # One condition missed comes before two, and no area without a price is "close"
        missed = [len(n.misses) for n in r.near_misses]
        assert missed == sorted(missed) and missed[0] == 1
        assert all(n.code[0] in "EW" and n.local_authority for n in r.near_misses)
        limits = {f.measure: f for f in r.filters}
        for n in r.near_misses:
            assert not any(inside(limits[m.measure], m.value) for m in n.misses)

    @pytest.mark.parametrize(
        "limits",
        [
            # Within 1 km every doctor has a score of 100, so by the score all were as near
            {"gp_distance": 0},
            {"gp_distance": -50},
            # Metres are always more than micrograms: by the raw figures the nearest miss is
            # the one that misses the measure with the smallest numbers
            {"gp_distance": 200, "no2": 5},
            # Nine homes in ten have none of it
            {"aircraft_noise": -1, "gp_distance": 100},
        ],
    )
    def test_the_nearest_miss_is_the_one_with_the_smallest_gap(self, cities, limits):
        """The gap of each measure is a share of what it spans, from the 5th to the 95th of a
        hundred small areas. "No more than 0 m to a doctor" gave the three at 916, 879 and
        928 m in Leeds, and the closest are at 206, 245 and 341."""
        asked = [{"measure": m, "at_most": v} for m, v in limits.items()]
        r = rank(cities, *asked, within="Leeds")
        assert r.candidates == 0

        def spans(m):
            values = cities.features[f"raw__{m}"].drop_nulls().sort()
            return values.quantile(0.95) - values.quantile(0.05) or values.max() - values.min()

        def gap(figures):
            over = [(figures[m] - v) / spans(m) for m, v in limits.items() if figures[m] > v]
            return len(over), sum(over)

        every = rank(cities, within="Leeds", also_show=list(limits), limit=500).results
        gaps = {a.code: gap({m: a.measures[f"indicator:{m}"].value for m in limits})
                for a in every}  # fmt: skip
        least = sorted(g for g in gaps.values() if g[0])[:3]
        assert [gaps[n.code] for n in r.near_misses] == [
            (missed, pytest.approx(g, rel=1e-6)) for missed, g in least
        ]

    def test_a_list_by_a_measure_that_none_of_them_has_is_by_the_overall(self, cities):
        """1,007 areas of Ireland met a limit on the rain, and an empty list was given with no
        word of why: it was to be sorted by price, and Ireland has no open prices."""
        r = rank(cities, "rainfall_total", sort_by="house_price", limit=3)
        [f] = r.filters
        assert len(r.results) == 3 and r.candidates == f.met > 0 and r.sort_by == "overall"
        assert r.order.startswith("Sorted by the overall score")
        [left] = r.not_checked
        assert (left.asked, left.measure, left.reason) == (
            "house_price", "indicator:house_price", "no_figure",
        )  # fmt: skip
        assert "Typical house price has no figure in any of the areas listed" in r.note
        # A scope that has none of it at all is still refused, and one that has some is sorted
        with pytest.raises(ValueError, match="house price"):
            rank(cities, "gp", within="Dublin", sort_by="house_price")
        assert rank(cities, "gp", sort_by="house_price").sort_by == "indicator:house_price"

    def test_enough_that_pass_have_no_misses_beside_them(self, store):
        r = rank(store, {"measure": "gp_distance", "at_most": 10_000}, limit=50)
        assert (r.candidates, r.near_misses, r.hardest) == (r.total, [], None)
        r = rank(store, {"measure": "house_price", "at_most": 275_000}, limit=50)
        assert 0 < r.candidates < 3 and r.near_misses and r.hardest is None

    def test_a_condition_no_area_has_a_figure_for_hides_no_other(self, cities):
        r = rank(cities, {"measure": "gp_distance", "at_most": 1}, "house_price", within="Dublin")
        assert r.candidates == 0 and r.near_misses and r.hardest == "indicator:gp_distance"


class TestTheOrderIsSaid:
    @pytest.mark.parametrize(
        ("asked", "said"),
        [
            ({}, "Sorted by the overall score under these weights, highest first"),
            ({"direction": "worst"}, "Sorted by the overall score under these weights, lowest"),
            ({"sort_by": "station"}, "Sorted by Rail service nearby, highest first"),
            (
                {"sort_by": "indicator:station_distance"},
                "Sorted by Distance to nearest station, nearest first",
            ),
            (
                {"sort_by": "indicator:station_distance", "direction": "worst"},
                "Sorted by Distance to nearest station, furthest first",
            ),
            ({"sort_by": "indicator:house_price"}, "Sorted by Typical house price, cheapest first"),
            ({"sort_by": "indicator:hilliness"}, "Sorted by Hilliness around homes, lowest first"),
            (
                {"sort_by": "indicator:hilliness", "direction": "worst"},
                "Sorted by Hilliness around homes, highest first",
            ),
            ({"sort_by": "theme:safety"}, "Sorted by the Safety score, highest first"),
        ],
    )
    def test_which_end_is_first(self, cities, asked, said):
        r = rank(cities, within="Leeds", **asked)
        assert r.order.startswith(said) and "other measures" not in r.order
        figures = [a.sort_value if a.sort_value is not None else a.overall for a in r.results]
        down = "highest" in said or "furthest" in said
        assert figures == sorted(figures, reverse=down)

    def test_a_condition_is_not_what_the_list_is_sorted_by(self, cities):
        """The first of a list sorted by the overall score was called the closest to a station."""
        r = rank(cities, "station", within="Leeds")
        assert "not by the other measures shown" in r.order
        alone = rank(cities, "station", within="Leeds", sort_by="indicator:station_distance")
        assert "other measures" not in alone.order

    def test_across_nations_a_share_counted_in_two_ways_goes_by_its_nations_score(self, cities):
        r = rank(cities, sort_by="indicator:students_share")
        assert "within each nation" in r.order


class TestTheWorstOfAllNeedNoLimit:
    """ "The furthest from a GP" with a condition on the GP that has no limit was the furthest of
    those within our own usual 1,200 m (#671)."""

    @pytest.fixture
    def worst(self, cities):
        def of(by, *conditions, **how):
            how = {"within": "Leeds", "direction": "worst", "sort_by": by, **how}
            return rank(cities, *conditions, **how)

        return of

    def test_the_list_is_the_one_without_the_condition(self, worst):
        same = 0
        for by in conds.DEFAULTS.keys() - {conds.URBAN}:
            try:
                plain = worst(by)
            except ValueError:  # no order of Leeds: no ferries, and one river for all of it
                continue
            assert worst(by, by) == plain and not plain.filters, by
            same += 1
        assert same > 60
        far = worst("indicator:gp_distance", "gp")
        assert far.results[0].sort_value > 3_900 and "1,200" not in (far.note or "")

    def test_what_somebody_said_holds(self, worst):
        """A number, and a word for one end: "the dearest of the cheap". With the best first our own
        limit says how many areas are near enough. ``also_show`` is no limit."""
        gp, price, slope = (f"indicator:{i}" for i in ("gp_distance", "house_price", "hilliness"))
        for by, condition, limit in (
            (gp, {"measure": "gp_distance", "at_most": 2_000}, (2_000, None)),
            (price, "cheap", (250_000, None)),
            (slope, "flat", (5, None)),
            (slope, "hilly", (None, 8)),
            ("indicator:private_rent", "cheap rent", (1_000, None)),
        ):
            [f] = worst(by, condition).filters
            assert (f.at_most, f.at_least) == limit, condition
        both = worst(gp, "gp_distance", {"measure": "gp_distance", "at_least": 1_500})
        assert [(f.at_most, f.at_least) for f in both.filters] == [(None, 1_500)]
        assert worst(gp, "gp_distance", direction="best").filters[0].at_most == 1_200
        for shown in (["gp_distance"], ["gp_distance", "no2"]):
            assert [m.label for m in worst(gp, also_show=shown).shown] == [
                m.label for m in worst(slope, also_show=shown).shown
            ] and len(worst(gp, also_show=shown).shown) == len(shown)

    def test_another_measure_than_the_orders_is_still_a_condition(self, worst):
        """To sort by "gp" is to sort by the health services' score."""
        for by, condition in (("gp", "gp"), ("indicator:gp_distance", "station")):
            r = worst(by, condition)
            assert [f.by_default for f in r.filters] == [True] and r.sort_by != r.filters[0].measure

    def test_what_is_no_condition_is_still_named(self, worst):
        for by, reason in (("indicator:imd", "about_people"), ("iod_crime", "no_shared_scale")):
            assert [n.reason for n in worst(by, by).not_checked] == [reason]
        [unknown] = worst("indicator:gp_distance", "a good feeling").not_checked
        assert unknown.reason == "unknown_measure"
        # "Wealthy" is no measure's name, and with a condition the list is by the overall score
        r = worst("wealthy", "station")
        assert r.sort_by == "overall" and [n.reason for n in r.not_checked] == ["about_people"]


class TestOurOwnLimitNeverCutsTheOrderShort:
    """ "The cleanest air in London" had no area at all: the order came as a condition too, and none
    there has the figure that we would call clean (#678)."""

    PLACES = ("Leeds", "Edinburgh", "Cardiff", "Belfast", "Dublin", "Brighton")

    def test_the_list_is_the_one_without_the_condition(self, cities):
        whole = said = 0
        for place in self.PLACES:
            for by in conds.DEFAULTS.keys() - {conds.URBAN}:
                how = {"within": place, "sort_by": by}
                try:
                    plain = rank(cities, **how)
                except ValueError:  # no order of this place
                    continue
                r = rank(cities, by, **how)
                assert [a.code for a in r.results] == [a.code for a in plain.results], (place, by)
                if r.filters:
                    whole += 1
                    assert r.filters[0].met == r.candidates and "usual limit for" not in r.note
                else:
                    said += 1
                    [n] = re.findall(r"(\d+|None) of these", r.note)
                    limit = conds.DEFAULTS[by]
                    met = [
                        (v <= limit.at_most if limit.at_most is not None else v >= limit.at_least)
                        for a in r.results
                        if (v := a.sort_value if a.sort_value is not None else a.sort_score)
                        is not None
                    ]
                    if not limit.by_nation:
                        assert sum(met) == (0 if n == "None" else int(n)) < 10, (place, by)
        assert whole > 200 and said > 30

    def test_beside_another_need_it_gives_way_only_where_it_leaves_none(self, cities):
        """Four places that are near the sea and dry are the answer, and none is no answer."""
        gave_way = stood = 0
        for by in conds.DEFAULTS.keys() - {conds.URBAN, "indicator:station_distance"}:
            how = {"within": "Edinburgh", "sort_by": by}
            try:
                near = rank(cities, "station", **how)
            except ValueError:
                continue
            r = rank(cities, by, "station", **how)
            if gone := len(r.filters) == 1:
                assert [a.code for a in r.results] == [a.code for a in near.results], by
                assert f"None of these {near.candidates} areas is within our usual" in r.note
            assert r.results and {f.measure for f in r.filters} >= {"indicator:station_distance"}
            gave_way, stood = gave_way + gone, stood + (not gone)
        assert gave_way > 3 and stood > 30

    def test_a_limit_that_somebody_gave_and_the_other_end_hold(self, cities):
        price, slope = "indicator:house_price", "indicator:hilliness"
        cap = {"measure": "house_price", "at_most": 90_000}
        r = rank(cities, cap, within="Brighton", sort_by=price)
        assert r.filters[0].at_most == 90_000 and not r.results and r.near_misses
        # The flattest of the hills: without the limit they would be no hills
        r = rank(cities, "hilly", within="Belfast", sort_by=slope, limit=50)
        assert [f.at_least for f in r.filters] == [8] and len(r.results) < 50
        # It stands where every area meets it, and where another limit leaves none by itself
        [f] = rank(cities, "rain", within="Leeds", sort_by="indicator:rainfall", limit=500).filters
        assert f.met == 107
        no_station = {"measure": "station", "at_most": 1}
        r = rank(cities, "pm25", no_station, within="Leeds", sort_by="indicator:pm25")
        assert len(r.filters) == 2 and not r.results and r.near_misses
        # Few are cheap in Brighton, and the cheapest are listed all the same
        r = rank(cities, "cheap", within="Brighton", sort_by=price)
        assert len(r.results) == 10 and "usual limit for Typical house price, at most" in r.note


class TestTheThreeDoors:
    ASKED = {
        "within": "Leeds",
        "conditions": [
            {"measure": "indicator:station_distance"},
            {"measure": "flooding", "at_most": 8},
            {"measure": "students"},
        ],
        "also_show": ["indicator:tree_canopy"],
        "limit": 5,
    }

    async def test_the_api_and_mcp_give_what_the_service_gives(self, cities):
        from fastmcp import Client

        from lix_api.main import app
        from lix_api.mcp_server import mcp
        from lix_api.store import set_store

        set_store(cities)
        expected = json.loads(
            ranking.rank_areas(cities, level="msoa", **self.ASKED).model_dump_json()
        )
        assert expected["results"] and expected["filters"] and expected["not_checked"]
        with TestClient(app) as client:
            assert client.post("/api/v1/rank", json=self.ASKED).json() == expected
        async with Client(mcp) as c:
            assert (await c.call_tool("rank_areas", self.ASKED)).structured_content == expected

    def test_the_catalogue_carries_the_limits(self, cities):
        from lix_api.main import app
        from lix_api.store import set_store

        set_store(cities)
        with TestClient(app) as client:
            listed = {i["id"]: i for i in client.get("/api/v1/indicators").json()}
            themes = client.get("/api/v1/presets").json()["themes"]
        assert listed["gp_distance"]["condition"]["at_most"] == 1200
        assert listed["aged_65_plus"]["condition"] is None
        assert themes["environment"]["condition"]["at_least"] == 75

    @pytest.mark.parametrize(
        "body",
        [
            {"conditions": [{"measure": "no2"}] * (MAX_CONDITIONS + 1)},
            {"also_show": ["no2"] * (MAX_ALSO_SHOW + 1)},
            {"conditions": [{"measure": "x" * 81}]},
            {"also_show": ["x" * 81]},
            {"conditions": [{"measure": ""}]},
            {"conditions": [{"at_most": 3}]},
            {"conditions": [{"measure": "no2", "at_most": "low"}]},
            {"conditions": ["no2"]},
            {"conditions": [{"measure": "no2", "max": 5}]},
            {"min_theme_scores": {f"t{i}": 1 for i in range(33)}},
        ],
    )
    def test_what_comes_from_outside_is_bounded(self, store, body):
        from lix_api.main import app

        with TestClient(app) as client:
            assert client.post("/api/v1/rank", json=body).status_code == 422

    def test_a_limit_by_another_name_is_refused_with_the_right_ones(self, store):
        """ "max" was passed over, and the measure's usual limit held in its place."""
        from lix_api.main import app

        body = {"conditions": [{"measure": "no2", "max": 5, "x" * 500: 1}]}
        with TestClient(app) as client:
            said = client.post("/api/v1/rank", json=body).text
        assert "its limits at_most and at_least, and no 'max', 'xxx" in said
        assert "x" * 41 not in said.partition("and no 'max'")[2].partition('"')[0]

    def test_a_limit_is_a_finite_number(self, store):
        from lix_api.main import app

        headers = {"content-type": "application/json"}
        with TestClient(app) as client:
            for limit in ("NaN", "Infinity", "-1e999"):
                body = f'{{"conditions": [{{"measure": "no2", "at_most": {limit}}}]}}'
                r = client.post("/api/v1/rank", content=body, headers=headers)
                assert r.status_code in (400, 422), limit
        with pytest.raises(ValueError):
            Condition(measure="no2", at_least=float("nan"))

    def test_a_long_name_is_said_back_short(self, store):
        r = ranking.rank_areas(store, "Leeds", min_theme_scores={"y" * 9_000: 1})
        [left] = r.not_checked
        assert len(left.asked) == len(left.label) == 80 and len(r.note) < 500


AT_ONCE = """
import faulthandler
from concurrent.futures import ThreadPoolExecutor

from lix_api.services import conditions, ranking
from lix_api.store import get_store

faulthandler.dump_traceback_later(50, exit=True)
store = get_store()
every = list(conditions.DEFAULTS)
nations = ["England", "Wales", "Scotland", "Northern Ireland", "Ireland", None]


def ask(i):
    four = [{"measure": every[(i * 4 + j) % len(every)]} for j in range(4)]
    none = [{"measure": "gp_distance", "at_most": 1}] if i % 2 else []
    r = ranking.rank_areas(store, within=nations[i % 6], level="msoa", conditions=four + none)
    return bool(r.hardest) if none else bool(r.filters or r.not_checked)


with ThreadPoolExecutor(24) as pool:
    assert all(pool.map(ask, range(96)))
print("answered")
"""


def test_many_at_the_same_moment_are_all_answered():
    """In a process of its own: a frozen one can only be ended from outside (test_at_once)."""
    env = os.environ | {"LIX_DATA_DIR": str(DEMO.parent), "LIX_MODEL": "test"}
    run = subprocess.run(
        [sys.executable, "-c", AT_ONCE], env=env, capture_output=True, text=True, timeout=90
    )
    assert run.stdout.strip() == "answered", run.stderr[-1500:]
