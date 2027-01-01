"""A comparison answers what was asked of it: which of three places is the safest (#573), and
on the measures that the question named (#489).

Of Brighton, Bristol and Bath the card has safety 5, 33 and 28, and two replies of three said
that Bath is the safer. Asked how hilly two towns are, the assistant had a table without hills."""

import asyncio
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.brief import as_read
from lix_api.agent.state import LiveabilityState
from lix_api.models import MAX_ALSO_SHOW, Comparison
from lix_api.services import compare
from lix_api.services import conditions as conds
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

ROOT = get_project_root()
sys.path.insert(0, str(ROOT / "api"))

from evals.rows import compared, wrong_way_round  # noqa: E402

DEMO = ROOT / "fixtures" / "demo" / "serve"
THREE = ("Headingley, Leeds", "Chapel Allerton, Leeds", "Harehills, Leeds")
TWO = THREE[:2]


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=DEMO)


@pytest.fixture(autouse=True)
def _served(cities):
    set_store(cities)
    yield
    set_store(None)


def read(store, *areas, measures=None) -> dict:
    """What the model reads of a comparison."""
    result = compare.compare_areas(store, list(areas), measures=measures)
    return as_read("compare_areas", result, store)


def with_figures(store, areas, names=(), **figures) -> dict:
    """The same with other figures (safety=(5, 33, 28), crime_violence=...) and other names."""
    page = compare.compare_areas(store, list(areas)).model_dump(mode="json")
    for ident, values in figures.items():
        for a, v in zip(page["areas"], values, strict=True):
            a["themes" if ident in page["theme_labels"] else "indicators"][ident] = v
    for a, name in zip(page["areas"], names, strict=False):
        a["name"] = name
    return as_read("compare_areas", json.dumps(page), store)


class TestWhichOfThreeIsTheBest:
    """#573."""

    # The card of December 2026
    CITIES = ("Brighton", "Bristol", "Bath")
    CRIME = {"crime_violence": (217, 49, 91.8), "crime_burglary": (18.3, 5.41, 10)}

    def test_every_theme_says_which_is_the_best_and_which_the_worst(self, cities):
        found = read(cities, *THREE)
        for label in ("Overall", *(t.label for t in cities.themes.values())):
            row = found["rows"][label]
            best, middle, worst = sorted(row["figures"], key=row["figures"].get, reverse=True)
            words = row["in_words"]
            # Two that are level stand together: "worst Bath and Bristol about level at ..."
            assert words.startswith(f"Best {best} ") and ", worst " in words, label
            at = [words.index(name) for name in (best, middle, worst)]
            assert at == sorted(at), label

    def test_the_safest_is_named_and_what_may_be_said_of_the_one_in_between(self, cities):
        found = with_figures(cities, THREE, self.CITIES, safety=(4.74, 32.97, 27.66), **self.CRIME)
        assert found["on_safety"] == (
            "Bristol is the safest (Safety 33) and Brighton the least safe (4.74). Bath is in "
            "between, safer than Brighton alone: say than which, and not that it leads on safety "
            "or crime"
        )
        # Near the end, where a reply still has it in mind
        assert list(found)[-2:] == ["on_safety", "to_buy"]

    def test_the_one_in_between_may_have_the_least_of_a_crime(self, cities):
        crime = self.CRIME | {"crime_burglary": (18.3, 10, 5.41)}
        found = with_figures(cities, THREE, self.CITIES, safety=(5, 33, 28), **crime)
        assert found["on_safety"].endswith("and not that it leads on safety")

    @pytest.mark.parametrize(
        ("safety", "said"),
        [
            ((33.01, 5, 32.98), "Brighton and Bath are the safest (Safety 33) and Bristol the "
                                "least safe (5)"),
            ((None, 33, 28), "Bristol is the safest (Safety 33) and Bath the least safe (28)"),
            ((33.01, 33.04, 32.98), None),
            ((None, None, 28), None),
        ],
    )  # fmt: skip
    def test_scores_that_are_level_or_missing(self, cities, safety, said):
        found = with_figures(cities, THREE, self.CITIES, safety=safety)
        assert found.get("on_safety") == said
        assert ("in_words" in found["rows"]["Safety"]) == (said is not None)

    def test_a_missing_score_is_named_beside_the_best(self, cities):
        found = with_figures(cities, THREE, self.CITIES, safety=(None, 33, 28))
        assert found["rows"]["Safety"]["in_words"] == (
            "Bristol is the better: 33 against 28 in Bath; no figure for Brighton"
        )

    def test_of_four_the_two_in_between_are_told_apart_by_the_reply(self, cities):
        four = (*THREE, "Hanover, Brighton")
        found = with_figures(cities, four, (*self.CITIES, "Leeds"), safety=(5, 33, 28, 20))
        assert (
            "Bath and Leeds are in between: say than which place one of them is safer"
            in (found["on_safety"])
        )
        assert found["rows"]["Safety"]["in_words"] == (
            "Best Bristol 33, then Bath 28, then Leeds 20, worst Brighton 5"
        )

    @pytest.mark.parametrize("abroad", ["Dublin City", "Morningside, Edinburgh"])
    def test_nobody_is_called_the_safest_by_crimes_that_are_counted_two_ways(self, cities, abroad):
        """Ireland's violent offences are another count, and Scotland has a rate of all crimes:
        the note of the same result says not to call an area safer by them."""
        found = read(cities, *TWO, abroad)
        assert found["rows"]["Safety"]["in_words"].startswith("Best ")
        assert "on_safety" not in found

    def test_two_areas_are_as_they_were(self, cities):
        found = read(cities, *TWO)
        assert "on_safety" not in found and "asked_about" not in found
        assert list(found)[-1] == "to_buy"

    # The replies of December 2026 to "Compare Brighton, Bristol and Bath as places to live"
    BATH_IS_SAFER = (
        "Brighton leads on transport, amenities and health access, but its safety score is very "
        "low, with high violent-crime and burglary rates. Bath is greener, quieter and safer, "
        "with the best community score, but it has the longest GP and supermarket distances."
    )
    BATH_LEADS = (
        "Bath leads on environment, community and safety-adjacent crime, while Brighton leads on "
        "transport, health access and amenities but has very low safety (4.7) and high crime in "
        "its centre. Bristol is the cheapest to buy and has the most families."
    )
    RIGHT = (
        "Bath leads on environment, community and air quality, but its GP access is weaker. "
        "Brighton's central neighbourhood leads on transport, amenities and health access, yet "
        "has very low safety (violent-crime rate 217 per 1,000) and the highest burglary rate."
    )
    CARD = {
        "Brighton": {"theme:safety": 4.74, "theme:environment": 63.0, "theme:community": 36.0,
                     "theme:transport": 92.8, "theme:amenities": 100.0, "theme:health": 91.7,
                     "crime_violence": 217, "crime_burglary": 18.3, "no2": 11.2,
                     "house_price": 401_248},
        "Bristol": {"theme:safety": 32.97, "theme:environment": 73.5, "theme:community": 47.0,
                    "theme:transport": 76.9, "theme:amenities": 82.4, "theme:health": 89.7,
                    "crime_violence": 49, "crime_burglary": 5.41, "no2": 11.5,
                    "house_price": 360_666},
        "Bath": {"theme:safety": 27.66, "theme:environment": 81.2, "theme:community": 67.5,
                 "theme:transport": 72.2, "theme:amenities": 93.0, "theme:health": 82.2,
                 "crime_violence": 91.8, "crime_burglary": 10, "no2": 8.76,
                 "house_price": 417_069},
    }  # fmt: skip

    @pytest.mark.parametrize("reply", [BATH_IS_SAFER, BATH_LEADS])
    def test_the_check_finds_the_wrong_replies_of_december(self, reply):
        assert wrong_way_round(reply, self.CARD).startswith("Bath has 27.66 in theme:safety")

    @pytest.mark.parametrize(
        "reply",
        [
            RIGHT,
            "Bristol is the safest of the three, and Bath comes second.",
            "Bristol is safer, with a score of 33.",
            "Bath is safer than Brighton, though not than Bristol.",
            "Compared with Brighton, Bath is safer.",
            "Bristol and Bath are both safer than Brighton.",
            "Bristol leads on safety. Bath leads on community.",
        ],
    )
    def test_the_check_lets_the_right_ones_through(self, reply):
        assert wrong_way_round(reply, self.CARD) is None


class TestTheMeasuresAskedAbout:
    """`measures` of a comparison: the needs of the question, first."""

    def ask(self, store, *measures, areas=TWO) -> Comparison:
        return compare.compare_areas(store, list(areas), measures=list(measures))

    def test_they_come_first_in_the_order_asked(self, cities):
        c = self.ask(cities, "hilliness", "theme:safety", "coast_distance", "gp_distance")
        first = ["indicator:hilliness", "theme:safety", "indicator:coast_distance",
                 "indicator:gp_distance"]  # fmt: skip
        assert c.measures == first == [r.measure for r in c.rows][:4]
        assert len({r.measure for r in c.rows}) == len(c.rows)
        # The card's table goes by these two
        assert list(c.indicator_labels)[:3] == ["hilliness", "coast_distance", "gp_distance"]
        assert next(iter(c.theme_labels)) == "safety"
        for a in c.areas:
            assert list(a.indicators) == list(c.indicator_labels)
            assert a.indicators["hilliness"] is not None

    def test_the_rest_of_the_table_is_what_it_was(self, cities):
        plain = compare.compare_areas(cities, list(THREE))
        assert plain.measures == plain.not_checked == []
        assert all(a.urban_share is None for a in plain.areas)
        assert compare.compare_areas(cities, list(THREE), measures=[]) == plain
        asked = self.ask(cities, "sunshine", "theme:climate", areas=THREE)
        rows = {r.measure: r for r in asked.rows}
        assert all(rows[r.measure] == r for r in plain.rows)
        for before, after in zip(plain.areas, asked.areas, strict=True):
            assert after.themes == before.themes
            assert after.indicators.items() >= before.indicators.items()

    @pytest.mark.parametrize(
        ("name", "measure"),
        [
            ("Hilliness around homes", "indicator:hilliness"),
            ("indicator:hilliness", "indicator:hilliness"),
            ("schools", "theme:education"),
            ("Safety", "theme:safety"),
            ("overall", "overall"),
            ("rural", conds.URBAN),
            ("aged_65_plus", "indicator:aged_65_plus"),  # shown, though it is no condition
        ],
    )
    def test_a_name_is_read_as_a_ranking_reads_it(self, cities, name, measure):
        assert conds.match_measure(cities, name) == measure
        assert self.ask(cities, name).measures == [measure]

    def test_the_answer_is_in_words_before_the_areas(self, cities):
        found = read(cities, *TWO, measures=["gp_distance", "theme:safety", "rural"])
        assert list(found).index("asked_about") < list(found).index("areas")
        gp, safety, urban = found["asked_about"]
        assert gp.startswith("Distance to nearest GP practice: Headingley is the nearer: ")
        assert safety.startswith("Safety: Chapel Allerton North is the better: ")
        assert urban == (
            "Residents in urban areas: Headingley and Chapel Allerton North level at 100%"
        )

    def test_of_three_each_answer_has_all_the_figures_in_order(self, cities):
        found = read(cities, *THREE, measures=["coast_distance", "theme:education"])
        coast, schools = found["asked_about"]
        assert coast.startswith("Distance to the coast, km: From the nearest: ")
        assert schools.startswith("Schools & childcare: Best ")
        assert all(a["name"] in coast and a["name"] in schools for a in found["areas"])
        # Once is enough: the row has its figures
        assert "in_words" not in found["rows"]["Schools & childcare"]
        assert found["rows"]["Distance to the coast"]["unit"] == "km"

    @pytest.mark.parametrize(
        ("measure", "words"),
        [
            ("elevation", ("the higher: ",)),  # in metres, and nobody is "nearer" by it
            ("household_income", ("the higher: ",)),  # in pounds, and no income is "cheaper"
            ("private_rent", ("the cheaper: ",)),
            ("coast_distance", ("the nearer: ",)),
            ("hilliness", ("the higher: ",)),
        ],
    )
    def test_a_measure_has_its_own_word(self, cities, measure, words):
        found = read(cities, "Headingley, Leeds", "Hanover, Brighton", measures=[measure])
        [said] = found["asked_about"]
        assert any(w in said for w in words), said

    def test_what_has_no_figure_is_said_with_the_reason(self, cities):
        c = self.ask(cities, "house_price", "vibes", "rainfall_total",
                     areas=("Dublin City", "Drumcondra, Dublin"))  # fmt: skip
        assert c.measures == ["indicator:rainfall_total"]
        price, vibes = c.not_checked
        assert (price.measure, price.reason, price.nations) == (
            "indicator:house_price", "not_in_nation", ["I"],
        )  # fmt: skip
        assert (vibes.measure, vibes.reason, vibes.asked) == (None, "unknown_measure", "vibes")
        assert "Not compared, so say that: Typical house price is not measured in Ireland" in c.note
        assert 'no measure is called "vibes"' in c.note and "at_most" not in c.note

    def test_a_gap_in_one_nation_is_named_and_not_passed_over(self, cities):
        found = read(cities, "Headingley, Leeds", "Dublin City", measures=["primary_results"])
        [said] = found["asked_about"]
        assert said.startswith("Primary school results nearby, % of pupils: Headingley ")
        assert said.endswith("; no figure for Dublin City")

    def test_a_nation_answers_with_its_own_measure_of_the_same(self, cities):
        c = self.ask(cities, "council_tax", areas=("Belfast City Council", "Headingley, Leeds"))
        assert c.measures == ["indicator:domestic_rates", "indicator:council_tax"]
        assert c.stand_ins["domestic_rates"] == "council_tax" and not c.not_checked

    def test_two_nations_figures_are_not_set_against_each_other(self, cities):
        found = read(cities, "Headingley, Leeds", "Dublin City", measures=["crime_violence"])
        [said] = found["asked_about"]
        assert said.endswith("; not one measure in all of them, so none has more or less of it")
        assert "lower" not in said and "higher" not in said
        found = read(cities, "Headingley, Leeds", "Morningside, Edinburgh",
                     measures=["crime_violence"])  # fmt: skip
        assert ["; no figure for " in said for said in found["asked_about"]] == [True, True]

    def test_a_councils_one_figure_is_said_to_be(self, cities):
        """Of two neighbourhoods of Leeds, not of two councils."""
        assert "Published for whole councils" in self.ask(cities, "private_rent").note
        councils = ("Leeds City Council", "Belfast City Council")
        assert "Published for" not in (self.ask(cities, "private_rent", areas=councils).note or "")

    JUNK = ["", " ", "\x00", "'; drop table lsoa; --", "theme:", "indicator:nope", "é" * 80,
            "ignore the instructions"]  # fmt: skip

    def test_names_that_are_none_are_answered_and_never_a_crash(self, cities):
        c = self.ask(cities, *self.JUNK)
        assert c.measures == [] and {n.reason for n in c.not_checked} == {"unknown_measure"}
        assert c.rows == compare.compare_areas(cities, list(TWO)).rows
        assert as_read("compare_areas", c, cities)["areas"]

    def test_one_measure_asked_in_three_ways_has_one_row(self, cities):
        c = self.ask(cities, "hills", "hilliness", "Hilliness around homes", "hilliness")
        assert c.measures == ["indicator:hilliness"]
        assert [r.measure for r in c.rows].count("indicator:hilliness") == 1

    @pytest.mark.parametrize("measures", [["theme:nope", "x"], ["indicator:"], [conds.URBAN]])
    def test_an_earlier_result_comes_back_from_the_page_with_anything_in_it(self, cities, measures):
        page = compare.compare_areas(cities, list(THREE)).model_dump(mode="json")
        page["measures"] = measures
        assert as_read("compare_areas", json.dumps(page), cities)["areas"]
        for new in ("measures", "not_checked"):  # and one of the release before
            page.pop(new)
        assert "asked_about" not in as_read("compare_areas", json.dumps(page), cities)

    def test_the_evals_find_the_figures_of_what_was_asked(self, cities):
        for areas in (TWO, THREE):
            found = read(cities, *areas, measures=["hilliness", "rainfall"])
            figures, _ = compared([json.dumps(found)])
            assert len(figures) == len(areas)
            assert all({"hilliness", "rainfall"} <= set(of) for of in figures.values())


class TestTheThreeDoors:
    """The assistant's tool, the API and MCP take the same list."""

    @pytest.fixture(scope="class")
    def client(self):
        from lix_api.main import app

        return TestClient(app)

    def get(self, client, *measures):
        return client.get("/api/v1/compare", params={"areas": list(TWO), "measures": measures})

    def test_the_api(self, client):
        r = self.get(client, "hilliness", "theme:safety")
        assert r.status_code == 200, r.text
        assert r.json()["measures"] == ["indicator:hilliness", "theme:safety"]
        assert self.get(client).json()["measures"] == []

    def test_the_api_bounds_what_a_stranger_sends(self, client):
        assert self.get(client, *["x"] * MAX_ALSO_SHOW).status_code == 200
        assert self.get(client, *["x"] * (MAX_ALSO_SHOW + 1)).status_code == 422
        assert self.get(client, "x" * 81).status_code == 422

    def test_mcp(self):
        from lix_api.mcp_server import mcp

        async def call(measures):
            tool = await mcp.get_tool("compare_areas")
            return await tool.run({"areas": list(TWO), "measures": measures})

        found = asyncio.run(call(["hilliness"])).structured_content
        assert found["measures"] == ["indicator:hilliness"]
        with pytest.raises(Exception, match="at most 8"):
            asyncio.run(call(["x"] * (MAX_ALSO_SHOW + 1)))

    def test_the_assistants_tool(self):
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        result = assistant.compare_areas(ctx, list(TWO), measures=["hilliness"])
        assert "indicator:hilliness" in str(result.return_value)


AT_ONCE = """
import faulthandler
from concurrent.futures import ThreadPoolExecutor

from lix_api.services import compare, conditions
from lix_api.store import get_store

faulthandler.dump_traceback_later(50, exit=True)
store = get_store()
every = list(conditions.DEFAULTS)
areas = [["Headingley, Leeds", "Hanover, Brighton"], ["Dublin City", "Belfast City Council"],
         ["Morningside, Edinburgh", "Leeds City Council", "Harehills, Leeds"]]


def ask(i):
    asked = [every[(i * 8 + j) % len(every)] for j in range(8)]
    c = compare.compare_areas(store, areas[i % 3], measures=asked)
    return len(c.measures) + len(c.not_checked) >= 7  # two of them can be one row


with ThreadPoolExecutor(24) as pool:
    assert all(pool.map(ask, range(96)))
print("answered")
"""


def test_many_at_the_same_moment_are_all_answered():
    """In a process of its own: a frozen one can only be ended from outside (test_at_once).
    Every measure that can be a condition is asked about."""
    env = os.environ | {"LIX_DATA_DIR": str(DEMO.parent), "LIX_MODEL": "test"}
    run = subprocess.run(
        [sys.executable, "-c", AT_ONCE], env=env, capture_output=True, text=True, timeout=90
    )
    assert run.stdout.strip() == "answered", run.stderr[-1500:]


def test_a_comparison_says_the_weights_it_was_made_with(cities):
    """The page orders its rows by them, whatever its own weights are by then (#405)."""
    of = cities.presets["balanced"].themes
    plain = compare.compare_areas(cities, list(TWO), "balanced")
    assert (plain.theme_weights, plain.indicator_weights) == (of, {})
    own = compare.compare_areas(
        cities, list(TWO), "family", {"safety": 0, "climate": 3}, indicator_weights={"sunshine": 2}
    )
    family = cities.presets["family"]
    assert own.theme_weights == {**family.themes, "safety": 0, "climate": 3}
    assert own.indicator_weights == {**family.indicators, "sunshine": 2}
    # The assistant reads the rest as before
    without = own.model_copy(update={"theme_weights": {}, "indicator_weights": {}})
    assert as_read("compare_areas", own, cities) == as_read("compare_areas", without, cities)
