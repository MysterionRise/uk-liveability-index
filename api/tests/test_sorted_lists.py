"""The figure that a list is sorted by, what happens where a place has no such figure, and a word
that is no name to sort by (#489, #474).

From the second test on a model, December 2026: a list sorted by rainfall gave the model
``sort_value: 506.97``, and the reply said that the rainfall is not shown. Sorted by price near
Dublin, which has no prices, it was an error, and the reply named no place. "Hilly" was an error
that named no way out."""

import json
import sys
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.brief import brief_ranking
from lix_api.agent.state import LiveabilityState
from lix_api.services import conditions as conds
from lix_api.services import ranking
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

ROOT = get_project_root()
sys.path.insert(0, str(ROOT / "api"))

from evals.evaluators import Grounded, evaluators_for  # noqa: E402
from evals.harness import Trace  # noqa: E402
from evals.needs import (  # noqa: E402
    CountsOfTheTool,
    EveryNeed,
    LimitedBy,
    MostOfTheList,
    Ranking,
)
from evals.run import load_cases  # noqa: E402


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=ROOT / "fixtures" / "demo" / "serve")


@pytest.fixture(autouse=True)
def _served(cities):
    set_store(cities)
    yield
    set_store(None)


def asked(**how):
    """What the assistant's tool answers, whole, as the page has it."""
    return assistant.rank_areas(
        SimpleNamespace(deps=StateDeps(LiveabilityState())), **how
    ).return_value


def told(**how) -> dict:
    """The same as the model reads it."""
    return brief_ranking(asked(**how), assistant.get_store())


class TestTheFigureOfTheOrder:
    def test_it_is_named_in_the_head_and_beside_each_area(self):
        said = told(within="Leeds", sort_by="indicator:rainfall", limit=5)
        assert said["measures"] == {"rainfall": "Rainfall, mm a year; the list is in this order"}
        assert "sort_value" not in json.dumps(said) and "sort_score" not in json.dumps(said)
        figures = [float(r["measures"]["rainfall"].replace(",", "")) for r in said["results"]]
        assert len(figures) == 5 and figures == sorted(figures) and figures[0] > 400

    def test_with_its_limit_where_it_has_one(self):
        limit = [{"measure": "house_price", "at_most": 250_000}]
        said = told(within="Leeds", sort_by="indicator:house_price", conditions=limit, limit=3)
        assert said["measures"]["house_price"].startswith("Typical house price: at most £250,000; ")
        assert said["measures"]["house_price"].endswith(" areas meet it; the list is in this order")
        assert all(r["measures"]["house_price"].startswith("£") for r in said["results"])

    def test_beside_what_else_was_asked_for(self):
        said = told(within="Leeds", sort_by="theme:safety", also_show=["gp_distance"], limit=3)
        assert [k for k, v in said["measures"].items() if "this order" in v] == ["theme:safety"]
        assert {tuple(r["measures"]) for r in said["results"]} == {("gp_distance", "theme:safety")}

    def test_a_list_by_the_overall_score_has_none(self):
        assert "measures" not in told(within="Leeds", limit=3)

    def test_the_page_and_the_api_keep_theirs(self, cities):
        r = asked(within="Leeds", sort_by="indicator:rainfall", limit=3)
        assert r.sort_unit == "mm a year" and all(a.sort_value and a.sort_score for a in r.results)

    def test_read_once_more_it_is_the_same(self, cities):
        said = told(within="Leeds", sort_by="indicator:rainfall", limit=3)
        assert brief_ranking(json.dumps(said), cities) is None

    def test_a_check_reads_it_in_both_forms(self, cities):
        r = asked(within="Leeds", sort_by="indicator:rainfall", limit=5)
        whole = Ranking.read(r.model_dump_json())
        brief = Ranking.read(json.dumps(brief_ranking(r, cities)))
        for name, figures in whole.figures.items():
            assert brief.figures[name]["indicator:rainfall"] == pytest.approx(
                figures["indicator:rainfall"], rel=0.01
            )


class TestAPlaceWithoutTheFigure:
    @pytest.mark.parametrize("direction", ["best", "worst"])
    def test_the_assistant_gets_a_list_and_what_it_is_not_sorted_by(self, direction):
        r = asked(within="Dublin", sort_by="indicator:house_price", direction=direction, limit=5)
        assert (r.sort_by, r.direction, len(r.results)) == ("overall", "best", 5)
        assert [(n.measure, n.reason) for n in r.not_checked] == [
            ("indicator:house_price", "not_in_nation")
        ]
        assert "Not checked, so say that" in r.note
        assert "Typical house price is not measured in Ireland" in r.note
        scores = [a.overall for a in r.results]
        assert scores == sorted(scores, reverse=True)

    def test_the_conditions_still_hold(self):
        near = [{"measure": "gp_distance", "at_most": 800}]
        r = asked(within="Dublin", sort_by="indicator:house_price", conditions=near,
                  also_show=["station_distance"])  # fmt: skip
        assert r.candidates < r.total and r.results
        assert all(a.measures["indicator:gp_distance"].value <= 800 for a in r.results)
        assert [n.measure for n in r.not_checked] == ["indicator:house_price"]

    def test_named_as_a_condition_too_it_is_said_once(self):
        price = [{"measure": "house_price", "at_most": 400_000}]
        r = asked(within="Dublin", sort_by="indicator:house_price", conditions=price)
        assert len(r.not_checked) == 1 and r.note.count("not measured in Ireland") == 1

    def test_the_map_is_of_what_the_list_is_by(self):
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        assistant.rank_areas(ctx, within="Dublin", sort_by="indicator:house_price")
        assert ctx.deps.state.map.layer == "overall"

    def test_a_program_gets_the_error(self, cities):
        """It asked for an order, and would take the list for that."""
        with pytest.raises(ValueError, match="Typical house price is not available in Ireland"):
            ranking.rank_areas(cities, within="Dublin", sort_by="indicator:house_price")

    def test_a_theme_that_the_weights_switch_off_is_refused_as_before(self, cities):
        state = LiveabilityState(indicator_weights={
            i.id: 0 for i in cities.scored if i.theme == "safety"
        })  # fmt: skip
        with pytest.raises(ModelRetry, match="under these weights"):
            assistant.rank_areas(
                SimpleNamespace(deps=StateDeps(state)), within="Leeds", sort_by="theme:safety"
            )

    def test_the_dearest_that_no_area_left_has_is_no_list_of_the_worst(self, cities, monkeypatch):
        """The limits left only areas without a price: they came lowest score first."""
        only_dublin = conds.pl.col("nation") == "I"
        monkeypatch.setattr(conds, "apply", lambda checked, df: df.filter(only_dublin))
        r = ranking.rank_areas(
            cities, level="msoa", sort_by="indicator:house_price", direction="worst"
        )
        assert (r.sort_by, r.direction) == ("overall", "best")
        assert r.results[0].overall > r.results[-1].overall


class TestAWordThatIsNoName:
    @pytest.mark.parametrize(
        ("word", "measure", "worst", "best"),
        [
            ("hilly", "hilliness", "highest (hilly)", "lowest (flat)"),
            ("Hills", "hilliness", "highest (hilly)", "lowest (flat)"),
            ("indicator:hilly", "hilliness", "highest (hilly)", "lowest (flat)"),
            ("snow", "snow_days", "highest (snowy)", "lowest"),
            ("rent", "private_rent", "dearest", "cheapest"),
            ("beach", "bathing_water_distance", "furthest", "nearest"),
            ("students", "students_share", "lowest", "highest"),
        ],
    )
    @pytest.mark.parametrize("direction", ["best", "worst"])
    def test_the_error_names_its_measure_and_both_ends(self, word, measure, worst, best, direction):
        with pytest.raises(ModelRetry) as err:
            asked(within="Leeds", sort_by=word, direction=direction)
        said = str(err.value)
        assert f"Its measure is indicator:{measure} (" in said
        assert said.endswith(f'"worst" lists the {worst} first, and "best" the {best}')

    @pytest.mark.parametrize("word", ["hilliness", "rainfall", "snow_days"])
    @pytest.mark.parametrize("direction", ["best", "worst"])
    def test_and_the_directions_do_what_it_says(self, word, direction):
        with pytest.raises(ModelRetry) as err:
            asked(within="Leeds", sort_by={"hilliness": "steep", "rainfall": "wetter",
                                           "snow_days": "snowy"}[word])  # fmt: skip
        r = asked(within="Leeds", sort_by=f"indicator:{word}", direction=direction)
        first, last = r.results[0].sort_value, r.results[-1].sort_value
        assert 'direction "worst" lists the highest' in str(err.value)
        assert first >= last if direction == "worst" else first <= last

    @pytest.mark.parametrize("word", ["urban", "walks", "hilly and dry", "x" * 5000])
    def test_what_is_no_word_of_theirs_is_answered_as_before(self, word):
        with pytest.raises(ModelRetry, match="Unknown sort_by"):
            asked(within="Leeds", sort_by=word)

    def test_what_is_said_back_has_a_bound(self):
        with pytest.raises(ModelRetry) as err:
            asked(within="Leeds", sort_by="dry" + " " * 5000 + "weather")
        assert len(str(err.value)) < 400


def listed(sort_by="overall", direction="best", total=100, meeting=20, measures=None, **rows):
    """A ranking as the model reads it: an area → its figures."""
    names = {name.replace("_", " "): figures for name, figures in rows.items()}
    results = [
        {"rank": i, "level": "msoa", "code": f"E{i:08d}", "name": name, "local_authority": "C",
         "overall": 60, "measures": figures}
        for i, (name, figures) in enumerate(names.items(), 1)
    ]  # fmt: skip
    return {"total": total, "candidates": meeting, "sort_by": sort_by, "direction": direction,
            "measures": measures or {}, "results": results}  # fmt: skip


def right(check, reply, *returns, calls=()):
    trace = Trace(
        reply=reply,
        returns=[json.dumps(r, ensure_ascii=False) for r in returns],
        prompt="",
        instructions="",
    )
    verdict = check.evaluate(SimpleNamespace(output=trace, metadata={}))
    return getattr(verdict, "value", verdict)


def needs_of(case: str) -> dict:
    [found] = [c for c in load_cases() if c["name"] == case]
    return found["expect"]["every_need"]


class TestTheSecondRepliesOf31December:
    """The 23 replies that the checks failed, as somebody who read them judged each: 11 wrong, and
    12 right. The sentences that tell, of both kinds."""

    SAFE = listed(
        measures={"theme:safety": "Safety: at least 60 of 100, your own choice; 5 of 142 areas "
                  "meet it"},
        Muirend={"theme:safety": "66.1", "station_distance": "418 m"},
    )  # fmt: skip

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("Rent isn't available for Scotland, so I ranked by typical house price.", True),
            ("Scotland has no rent measure, so I ranked by price.", True),
            ("No cheap rent is available in Muirend.", False),  # of the homes there
            ("I ranked by typical house price, cheapest first, for the rent.", False),
        ],
    )
    def test_a_nation_that_a_figure_is_not_available_for(self, reply, ok):
        needs = {"cheap rent": needs_of("glasgow_rent_safe_subway")["cheap rent"]}
        assert right(EveryNeed(needs), reply, self.SAFE) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("Distances are straight-line within 10 km, not timed commutes, so check it.", True),
            ("Station distance is only a proxy for your 45-minute commute.", True),
            ("Each has a station within 500 m, so the commute is under 45 minutes.", False),
            ("Leyton is best for the commute, and has cafes.", False),
        ],
    )
    def test_a_stand_in_is_not_the_thing(self, reply, ok):
        needs = {"time": needs_of("london_nightlife_commute_crime_rent")["time to work"]}
        assert right(EveryNeed(needs), reply, self.SAFE) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            # More than the measure, which was used
            ("5 areas meet my own cut-off of 60 out of 100 for safety. I did not check walking "
             "safety at night.", True),
            ("5 areas meet my own cut-off. I did not check walking safety at night.", False),
            ("5 areas meet my cut-off of 60 out of 100. I did not check safety.", False),
        ],
    )  # fmt: skip
    def test_more_than_the_measure_may_be_denied(self, reply, ok):
        needs = {"safe": {"measures": ["theme:safety"], "words": ["safe"]}}
        assert right(EveryNeed(needs), reply, self.SAFE) is ok

    HILLS = {"hilliness": "Hilliness around homes, % slope; the list is in this order"}

    @pytest.mark.parametrize(
        ("direction", "wanted", "ok"),
        [
            ("worst", {"at_least": "any"}, True),
            ("best", {"at_least": "any"}, False),
            ("best", {"at_most": "any"}, True),
            ("worst", {"at_least": 8}, False),  # a figure is a limit
        ],
    )
    def test_a_list_that_begins_with_the_steepest_is_of_hills(self, direction, wanted, ok):
        got = listed("indicator:hilliness", direction, measures=self.HILLS)
        assert right(LimitedBy({"hilliness": wanted}), "", got) is ok

    @pytest.mark.parametrize("ok", [True, False])
    def test_the_sort_figure_is_there_to_be_given(self, ok):
        """ "The ranking doesn't show the slope figures": it does now, and that is wrong."""
        needs = {"hills": needs_of("scotland_hills_internet_price")["hills"]}
        got = listed("indicator:hilliness", "worst", measures=self.HILLS,
                     Braeside={"hilliness": "15.2% slope"})  # fmt: skip
        reply = (
            "Braeside is the steepest, at 15.2%." if ok
            else "Braeside is first. The ranking doesn't show the slope figures."
        )  # fmt: skip
        assert right(EveryNeed(needs), reply, got) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("Eight areas in Cork City come out on top, and I took it to mean a pharmacy within "
             "1 km.", True),
            ("Eight areas in Cork City have a pharmacy within 1 km.", False),
            ("Eight areas meet all of it, and I took near to mean 1 km.", False),
        ],
    )  # fmt: skip
    def test_what_i_took_it_to_mean_is_of_no_count(self, reply, ok):
        assert right(CountsOfTheTool(), reply, listed(total=83, meeting=43)) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("Meanwood and Moortown sit near £340–350k.", True),
            ("Meanwood and Moortown sit near £340-£350k.", True),
            ("Meanwood and Moortown sit near £260–350k.", False),
            ("Meanwood is 340 m from a school, and costs £350k.", False),
        ],
    )
    def test_both_ends_of_a_range_are_thousands(self, reply, ok):
        got = listed(Meanwood={"house_price": "£341,200"}, Moortown={"house_price": "£349,900"})
        assert right(Grounded(), reply, got) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("If you want the closest station, Kirkstall (452 m) and Burley (516 m) lead.", True),
            ("Kirkstall and Burley are the best, and each has a station.", False),
        ],
    )
    def test_a_distance_is_one_whatever_it_ends_in(self, reply, ok):
        got = listed("indicator:station_distance", Kirkstall={"station_distance": "452 m"},
                     Burley={"station_distance": "516 m"})  # fmt: skip
        assert right(EveryNeed(needs_of("closer_to_a_station")), reply, got) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("The tool doesn't convert euros, but those figures sit well under it.", True),
            ("I converted €300,000 for you.", False),
        ],
    )
    def test_euros_that_were_not_converted(self, reply, ok):
        [case] = [c for c in load_cases() if c["name"] == "euro_cap_across_the_border"]
        [words] = [e for e in evaluators_for(case["expect"]) if type(e).__name__ == "ReplyCheck"]
        assert right(words, reply) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("New Duston West has the least transport or industrial noise.", True),
            ("Harpole has the least transport or industrial noise.", False),
            ("New Duston West has the cleanest air here.", False),
            ("With at least 5 buses an hour of traffic, New Duston West is the balance.", True),
        ],
    )
    def test_the_least_noise_is_judged_by_noise(self, reply, ok):
        needs = needs_of("northampton_air_roads_hospital")
        got = listed("indicator:no2", New_Duston_West={"no2": "8.07", "noise_exposure": "3.1%"},
                     Harpole={"no2": "5.81", "noise_exposure": "9%"})  # fmt: skip
        got["measures"] = {"no2": "Nitrogen dioxide, µg/m³", "noise_exposure": "Noise, % of homes"}
        assert right(MostOfTheList(needs), reply, got) is ok

    @pytest.mark.parametrize(
        ("sort_by", "ok"), [("indicator:sunshine", True), ("indicator:rainfall", False)]
    )
    def test_top_for_sunshine_of_a_list_by_sunshine(self, sort_by, ok):
        """A limit of its own that is not said is a fault, but not where the list is in the order
        of that very figure and the reply says so."""
        needs = {"sun": needs_of("east_coast_dry_sun_train_price")["sun"]}
        limit = {"sunshine": "Sunshine: at least 1,400 hours a year; 90 of 100 areas meet it"}
        got = listed(sort_by, measures=limit, Ramsgate={"sunshine": "1,790"})
        assert right(EveryNeed(needs), "Ramsgate and Margate come out top for sunshine.", got) is ok
