"""Rows of a comparison whose figures are as good as level (#633)."""

import json
import sys

import pytest

from lix_api.agent.brief import LEVEL_OF_FIGURE, LEVEL_OF_SPREAD, as_read
from lix_api.services import compare
from lix_api.services.conditions import spread_of
from lix_api.store import Store
from lix_core.paths import get_project_root

ROOT = get_project_root()
sys.path.insert(0, str(ROOT / "api"))

from evals.rows import compared, wrong_way_round  # noqa: E402

TWO = ("Headingley, Leeds", "Chapel Allerton, Leeds")
THREE = (*TWO, "Harehills, Leeds")
A, B, C = "Headingley", "Chapel Allerton North", "Harehills South"
SCHOOLS, PRICE = "Good primary schools nearby", "Typical house price"


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=ROOT / "fixtures" / "demo" / "serve")


@pytest.fixture
def read(cities):
    """What the model reads of a comparison with these figures: safety=(50, 40), ..."""

    def reading(places=TWO, measures=None, **figures) -> dict:
        c = compare.compare_areas(cities, list(places), measures=measures)
        page = c.model_dump(mode="json")
        for ident, values in figures.items():
            kind = "themes" if ident in page["theme_labels"] else "indicators"
            for a, v in zip(page["areas"], values, strict=True):
                if ident == "overall":
                    a[ident] = v
                else:
                    a[kind][ident] = v
        return as_read("compare_areas", json.dumps(page), cities)

    return reading


def sides(found) -> str:
    return " ".join(x for a in found["areas"] for v in a.values() if type(v) is list for x in v)


class TestOfTwoAreas:
    def test_a_near_tie_and_a_tie_are_level(self, read):
        """ "A much better primary-school score", of 0.652 against 0.659, and "a more
        affordable-to-rent profile", of one rent for the whole council."""
        found = read(primary_school_quality=(0.659, 0.652))
        level = found["level_in_both"]
        assert f"{SCHOOLS}: 0.659 in {A} and 0.652 in {B}, quality 0–1" in level
        [rent] = [x for x in level if x.startswith("Private rent (council average): £")]
        assert rent.endswith(" a month") and A not in rent
        assert SCHOOLS not in sides(found) and "Private rent" not in sides(found)
        # The theme goes on favouring one of them, and is said not to speak for its measures
        assert "Schools & childcare" in sides(found)
        assert "does not speak for each of its measures" in found["scores"]

    @pytest.mark.parametrize(
        ("measure", "figures", "level"),
        [
            ("primary_school_quality", (0.659, 0.60), False),
            ("house_price", (300_000, 304_000), True),
            # Prices go up to millions, and £15,000 is money; so are the £8,000 of #455
            ("house_price", (140_000, 155_000), False),
            ("house_price", (280_631, 288_542), False),
            ("overall", (72.1, 71.99), True),
            ("overall", (70.25, 68.54), False),
            ("safety", (50.0, 49.5), True),
            ("safety", (1.0, 0.5), False),
            ("under_16", (18.1, 18.0), True),
            ("gp_distance", (341, 416), False),
            ("no2", (0.0, 0.0), True),
            ("crime_burglary", (0.0, 0.01), False),
        ],
    )
    def test_how_close_is_level(self, read, measure, figures, level):
        for pair in (figures, figures[::-1]):
            found = read(**{measure: pair})
            row = {"house_price": PRICE, "overall": "Overall", "safety": "Safety",
                   "primary_school_quality": SCHOOLS, "under_16": "Residents under 16",
                   "gp_distance": "Distance to nearest GP practice", "crime_burglary": "Burglary",
                   "no2": "Nitrogen dioxide (NO₂)"}[measure]  # fmt: skip
            assert any(x.startswith(f"{row}: ") for x in found["level_in_both"]) is level
            assert (f"{row}: " in sides(found)) is not level

    def test_what_varies_little_over_the_country_is_not_level_by_its_size_alone(self, read, cities):
        """1,500 hours of sun and 1,530 are 2% apart, and a fourteenth of the way from the
        dullest to the sunniest places."""
        gap = LEVEL_OF_SPREAD * spread_of(cities, "indicator:sunshine")
        assert gap < 30 <= LEVEL_OF_FIGURE * 1_530
        for figures, level in (((1_500, 1_530), False), ((1_500, 1_500 + 0.9 * gap), True)):
            [said] = read(measures=["sunshine"], sunshine=figures)["asked_about"]
            assert ("are about level at 1,5" in said) is level
            assert ("is the higher" in said) is not level

    def test_the_lines_at_the_end_say_nothing_else_of_it(self, read):
        """Who is the dearer, and the crime that goes against the score."""
        assert "to_buy" not in read(house_price=(300_000, 304_000))
        safety = {"safety": (45, 60), "crime_violence": (20.0, 30.0)}
        split = read(**safety, crime_burglary=(5.0, 5.05))["on_crime"]
        assert "violent" in split and "burglary" not in split
        assert "on_crime" not in read(**safety | {"safety": (50, 50.5)})
        # The dearer has the better score on housing by nothing that counts
        dearer = {"house_price": (280_631, 288_542)}
        assert "yet dearer to buy" in sides(read(**dearer, housing=(52.5, 62.8)))
        found = read(**dearer, housing=(52.5, 53.0))
        assert "yet dearer to buy" not in str(found) and "more affordable" not in found["to_buy"]


class TestOfThreeAreas:
    def test_the_best_has_the_one_that_is_level_beside_it(self, read):
        found = read(THREE, primary_school_quality=(0.659, 0.652, 0.30))
        assert found["rows"][SCHOOLS]["in_words"].startswith(
            f"From the highest: {A} and {B} about level at 0.659 and 0.652, {C} 0.3"
        )
        a, b, c = found["areas"]
        assert f"{SCHOOLS}, about level with {B}" in a["best_on"]
        assert SCHOOLS not in " ".join(b["best_on"] + b["worst_on"])
        assert f"{SCHOOLS} (lowest)" in c["worst_on"]

    def test_where_all_are_level_no_area_is_the_best_or_the_worst(self, read):
        found = read(THREE, primary_school_quality=(0.659, 0.652, 0.655), safety=(50, 50.4, 49.8))
        assert found["rows"][SCHOOLS]["in_words"] == (
            f"{A}, {C} and {B} are about level at 0.659, 0.655 and 0.652"
        )
        assert found["rows"]["Safety"]["in_words"] == (
            f"{B}, {A} and {C} are about level at 50.4, 50 and 49.8"
        )
        assert SCHOOLS not in sides(found) and "Safety" not in sides(found)
        assert "on_safety" not in found

    def test_the_safest_two_are_named_together(self, read):
        found = read(THREE, safety=(50, 50.4, 20))
        assert found["on_safety"] == (
            f"{B} and {A} are the safest (Safety 50.4 and 50) and {C} the least safe (20)"
        )

    def test_who_leads_on_the_theme_is_named_with_who_is_level(self, read):
        """Beside a crime that is lower elsewhere."""
        words = {"crime_violence": (20.0, 21.0, 9.0)}
        found = read(THREE, safety=(50, 50.4, 20), **words)["rows"]
        [violence] = [r["in_words"] for label, r in found.items() if label.startswith("Violent")]
        assert violence.endswith(f", though {B} and {A} score highest on Safety")
        found = read(THREE, safety=(50, 50.4, 49.9), **words)["rows"]  # nobody leads
        assert "score highest on Safety" not in str(found)

    @pytest.mark.parametrize(
        ("prices", "said"),
        [
            # "Marks Gate the cheapest (£362,715)", and its row had it level with £363,316
            ((362_715, 363_316, 450_000),
             f"{C} is the dearest to buy (£450,000) and {A} and {B} the cheapest "
             "(£362,715 and £363,316)"),
            ((450_000, 300_000, 452_000),
             f"{A} and {C} are the dearest to buy (£450,000 and £452,000) and {B} the cheapest "
             "(£300,000)"),
            ((300_000, 300_000, 452_000),
             f"{C} is the dearest to buy (£452,000) and {A} and {B} the cheapest (£300,000)"),
            ((300_000, 350_000, 450_000),
             f"{C} is the dearest to buy (£450,000) and {A} the cheapest (£300,000)"),
            ((300_000, 302_000, 304_000), None),
        ],
    )  # fmt: skip
    def test_the_line_at_the_end_names_those_that_the_row_calls_level(self, read, prices, said):
        found = read(THREE, house_price=prices)
        assert said is None or found["to_buy"].startswith(f"{said}. ")
        assert ("to_buy" in found) is (said is not None)

    def test_steps_that_are_each_small_are_not_one_level(self, read):
        """Level is level with the first of them: 50, 49.2 and 48.4 are two steps."""
        words = read(THREE, safety=(50, 49.2, 48.4))["rows"]["Safety"]["in_words"]
        assert words == f"Best {A} and {B} about level at 50 and 49.2, worst {C} 48.4"


def test_the_checks_of_the_evals_read_each_areas_own_figure(read):
    found = read(primary_school_quality=(0.659, 0.652), overall=(72.1, 71.99))
    areas, _ = compared([json.dumps(found)])
    assert [areas[n]["primary_school_quality"] for n in (A, B)] == [0.659, 0.652]
    assert [areas[n]["overall"] for n in (A, B)] == [72.1, 72]
    for reply, wrong in (
        (f"{B} has a much better primary-school score.", True),
        (f"{A} has slightly better primary schools.", False),
        ("Primary schools are about level.", False),
    ):
        assert bool(wrong_way_round(reply, areas)) is wrong, reply


def test_a_comparison_without_the_rows_that_are_looked_up_is_read(cities):
    """It comes back from the page with every later question."""
    page = compare.compare_areas(cities, list(TWO)).model_dump(mode="json")
    page |= {"theme_labels": {"evil": "Evil"}, "indicator_labels": {"none": "None"}, "rows": []}
    for a in page["areas"]:
        a |= {"themes": {"evil": 1.0}, "indicators": {"none": 2.0}}
    found = as_read("compare_areas", json.dumps(page), cities)
    assert "None: 2" in " ".join(found["level_in_both"])


def test_how_far_a_measure_goes_is_worked_out_once(cities):
    spread_of(cities, "indicator:no2")
    assert cities.spreads["raw__no2"] == spread_of(cities, "indicator:no2") > 0
    figures = cities.features["raw__no2"].drop_nulls()
    assert cities.spreads["raw__no2"] == figures.quantile(0.95) - figures.quantile(0.05)
    assert spread_of(cities, "indicator:nothing") == 1.0 and "raw__nothing" not in cities.spreads
