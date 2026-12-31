"""The assistant answers a question with several needs on all of them (#489, #474).

Asked for "somewhere close by that's drier but still has the train", it listed by flood risk and
said that the results don't show rail service: a ranking had one measure, and the next need was
another call that it did not make."""

import asyncio
import json
import re
import sys
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from pydantic_ai.messages import ToolCallPart, ToolReturnPart
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.brief import as_read, brief_ranking
from lix_api.agent.models import scripted_model
from lix_api.agent.state import LiveabilityState
from lix_api.models import RankResult
from lix_api.services import conditions as conds
from lix_api.services import ranking
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

ROOT = get_project_root()
sys.path.insert(0, str(ROOT / "api"))

from evals.evaluators import (  # noqa: E402
    _rank_in_its_nation,
    figures_by_row,
    grounded_numbers,
)
from evals.harness import Trace  # noqa: E402
from evals.needs import (  # noqa: E402
    CountsOfTheTool,
    EveryNeed,
    LimitedBy,
    MostOfTheList,
    NoLecture,
    NotClaimed,
    Ranking,
    denies,
)
from evals.rows import compared  # noqa: E402

NEEDS = ("station_distance", "flood_risk", "gp_distance", "coast_distance")


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=ROOT / "fixtures" / "demo" / "serve")


@pytest.fixture(autouse=True)
def _served(cities):
    set_store(cities)
    yield
    set_store(None)


def asked(**state):
    return SimpleNamespace(deps=StateDeps(LiveabilityState(**state)))


def rank(store, *conditions, **how):
    conditions = [c if isinstance(c, dict) else {"measure": c} for c in conditions]
    return ranking.rank_areas(store, **{"level": "msoa", "conditions": conditions, **how})


def read(store, result):
    return as_read("rank_areas", result, store)


class TestTheTool:
    def schema(self):
        return assistant.agent._function_toolset.tools["rank_areas"].function_schema

    def words(self) -> str:
        return " ".join(
            self.schema().json_schema["properties"]["conditions"]["description"].split()
        )

    def test_every_need_is_checked_in_one_call(self, cities):
        ctx = asked()
        r = assistant.rank_areas(
            ctx, within="Leeds", conditions=[{"measure": m} for m in NEEDS[:3]],
            also_show=["bus_frequency"], limit=5,
        ).return_value  # fmt: skip
        assert [f.measure for f in r.filters] == [f"indicator:{m}" for m in NEEDS[:3]]
        assert [m.measure for m in r.shown][3:] == ["indicator:bus_frequency"]
        assert r.results and ctx.deps.state.map.highlighted == [a.code for a in r.results]
        same = rank(cities, *NEEDS[:3], within="Leeds", also_show=["bus_frequency"], limit=5)
        assert r.model_dump() == same.model_dump()

    def test_the_ids_it_names_can_be_conditions_in_the_units_it_gives(self, cities):
        words = self.words()
        ids = set(re.findall(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b", words)) - {"at_most", "at_least"}
        ids -= {"list_indicators"}
        ids |= {"no2", "rainfall", "sunshine"}
        assert len(ids) > 15 and all(i in words for i in ids)
        assert all(f"indicator:{i}" in conds.DEFAULTS for i in ids)
        for said, unit in (
            ("In metres:", "metres"),
            ("km:", "km"),
            ("% of homes:", "% of homes"),
            ("a year per 1,000 residents:", "per 1,000 residents a year"),
        ):
            listed = words.split(said)[1].split(";")[0]
            for i in re.findall(r"\b[a-z]+_[a-z_]+\b", listed):
                assert cities.indicators[i].unit == unit, i

    def test_an_amount_in_euros_is_no_limit(self):
        """€300,000 was once applied as £300,000 (#409)."""
        also = self.schema().json_schema["properties"]["also_show"]["description"]
        assert "no amount is converted" in " ".join(also.split())
        assert "in euros give house_price here" in " ".join(also.split())

    def test_every_question_pays_for_its_description(self):
        tool = assistant.agent._function_toolset.tools["rank_areas"]
        said = json.dumps(tool.function_schema.json_schema, ensure_ascii=False)
        assert len(said) < 4_000

    @pytest.mark.parametrize(
        "args",
        [
            {"conditions": [{"measure": "no2"}] * 9},
            {"conditions": [{"measure": "x" * 81}]},
            {"conditions": [{"measure": "no2", "at_most": float("inf")}]},
            {"also_show": ["no2"] * 9},
            {"also_show": ["x" * 81]},
        ],
    )
    def test_what_the_model_passes_is_bounded(self, args):
        with pytest.raises(ValidationError):
            self.schema().validator.validate_python(args)

    def test_the_keyless_demo_can_ask_for_several_things(self, cities):
        """Through the agent itself: what the page gets is whole, and what the model reads is
        in words."""
        run = asyncio.run(
            assistant.agent.run(
                "Find areas in Leeds with a station, a park and golf",
                deps=StateDeps(LiveabilityState()), model=scripted_model(),
            )
        )  # fmt: skip
        [got] = [p for m in run.new_messages() for p in m.parts if isinstance(p, ToolReturnPart)]
        assert set(got.content["measures"]) == {"station_distance", "green_space_access"}
        assert 'no measure is called "golf"' in got.content["note"]


class TestHowTheModelReadsARanking:
    def test_the_conditions_are_said_once_and_each_area_has_its_figures(self, cities):
        r = rank(cities, *NEEDS[:3], within="Leeds", also_show=["coast_distance"], limit=8)
        got = read(cities, r)
        assert got["measures"]["station_distance"] == (
            "Distance to nearest station: at most 1,200 metres, your own choice; "
            f"{r.filters[0].met} of {r.total} areas meet it"
        )
        assert got["measures"]["coast_distance"] == "Distance to the coast, km"
        assert not {"filters", "shown", "not_checked", "bbox", "hardest"} & got.keys()
        for row, a in zip(got["results"], r.results, strict=True):
            assert list(row["measures"]) == list(got["measures"]) and "centre" not in row
            station = a.measures["indicator:station_distance"]
            said = row["measures"]["station_distance"]
            assert said.startswith(f"{station.value:,.0f} m")
            part = f"; {station.parts_met} of {station.parts} parts meet it"
            assert said.endswith(part) == (station.parts_met < station.parts)
            assert row["measures"]["coast_distance"].endswith(" km")
        assert any("parts meet it" in v for row in got["results"] for v in row["measures"].values())
        assert list(got)[-2:] == ["order", "note"]  # where a reply still has them in mind

    def test_it_is_no_longer_than_a_ranking_was_without_them(self, cities):
        """The next request, and every later one, carries it."""
        plain = rank(cities, within="Leeds", limit=8)
        four = rank(cities, *NEEDS[:3], within="Leeds", also_show=NEEDS[3:], limit=8)
        assert len(four.results) == len(plain.results) == 8
        before = plain.model_dump_json(
            exclude={"not_checked", "shown", "order", "near_misses", "hardest"}
            | {"results": {"__all__": {"measures"}}}.keys()
        )
        rows = json.dumps([a.model_dump(mode="json", exclude={"measures"}) for a in plain.results])
        assert len(json.dumps(read(cities, four))) < 1.15 * (len(before) + len(rows))

    def test_a_ranking_without_conditions_has_none_of_it(self, cities):
        r = rank(cities, within="Dublin", limit=3)
        got = read(cities, r)
        assert not {"measures", "near_misses"} & got.keys()
        # A gap in the data stays: no open prices, and themes that Ireland has no score for
        assert all(a["median_price"] is None and None in a["themes"].values()
                   for a in got["results"])  # fmt: skip
        for key in ("level", "within", "preset", "theme_weights", "sort_by", "direction", "total",
                    "candidates"):  # fmt: skip
            assert got[key] == getattr(r, key), key

    @pytest.mark.parametrize("how", [{"at_most": 900}, {"at_most": 1}])
    def test_read_twice_it_is_the_same(self, cities, how):
        """A script that keeps the history sends back what the model read; the page sends text."""
        once = read(cities, rank(cities, {"measure": "gp_distance", **how}, "golf", within="Leeds"))
        assert read(cities, once) == once
        assert json.loads(json.dumps(read(cities, json.dumps(once)))) in (once, json.dumps(once))
        assert once["note"] and ("near_misses" in once) == (how["at_most"] == 1)

    @pytest.mark.parametrize("text", ["", "[1", "null", "[]", "[" * 100_000, '{"measures": 1}'])
    def test_what_is_no_ranking_is_left_as_it_came(self, cities, text):
        """The page sends the conversation, and that can be anything."""
        assert read(cities, text) == text and brief_ranking(text) is None

    def test_the_pages_copy_stays_whole(self, cities):
        r = rank(cities, *NEEDS[:3], within="Leeds", limit=3)
        whole = r.model_dump_json()
        assert read(cities, r) != r and r.model_dump_json() == whole
        assert read(cities, whole) == read(cities, r)

    def test_a_result_kept_from_an_older_version_is_read(self, cities):
        old = rank(cities, within="Leeds", limit=2).model_dump(mode="json")
        for key in ("not_checked", "shown", "order", "near_misses", "hardest"):
            old.pop(key)
        for row in old["results"]:
            row.pop("measures")
        assert "order" not in read(cities, old) and len(read(cities, old)["results"]) == 2
        limited = old | {"filters": [{"measure": "indicator:house_price", "label": "Price",
                                      "unit": "£", "at_most": 3e5, "missing": 0}]}  # fmt: skip
        assert RankResult.model_validate(limited).filters[0].met is None
        assert read(cities, limited)["results"]

    def test_the_near_misses_say_what_they_miss(self, cities):
        r = rank(cities, {"measure": "gp_distance", "at_most": 100}, within="Leeds")
        got = read(cities, r)
        assert got["results"] == [] and len(got["near_misses"]) == 3
        first = r.near_misses[0]
        assert got["near_misses"][0] == (
            f"{first.name} ({first.code}), Leeds: misses Distance to nearest GP practice with "
            f"{first.misses[0].value:,.0f} m"
        )

    def test_a_near_miss_does_not_read_as_the_limit(self, cities):
        r = rank(cities, {"measure": "gp_distance", "at_most": 100}, within="Leeds")
        value = r.near_misses[0].misses[0].value
        r.filters[0].at_most = round(value)
        r.near_misses[0].misses[0].value = round(value) + 0.4
        assert f"with {round(value) + 0.4:,.1f} metres" in read(cities, r)["near_misses"][0]


class TestWhatTheNoteSays:
    def test_how_many_meet_them_apart_from_how_many_are_listed(self, cities):
        """ "Only eight neighbourhoods", said of a list of eight: 79 met the limit."""
        near = {"measure": "gp_distance", "at_most": 900}
        r = rank(cities, near, within="Leeds", limit=8)
        assert r.candidates > 8
        assert (
            f"{r.candidates} of the {r.total} areas meet every condition. Only the first 8 of "
            f"the {r.candidates} are listed"
        ) in r.note
        every = rank(cities, near, within="Leeds", limit=500)
        assert (
            f"{r.candidates} of the {r.total} areas meet every condition, and all are" in every.note
        )
        closest = min(a.measures["indicator:gp_distance"].value for a in every.results)
        one = rank(cities, {"measure": "gp_distance", "at_most": closest}, within="Leeds")
        assert f"1 of the {r.total} areas meets every condition, and it is listed" in one.note
        none = rank(cities, "station", {"measure": "gp_distance", "at_most": 1}, within="Leeds")
        assert f"None of the {r.total} areas meets every condition" in none.note
        assert "Distance to nearest GP practice, at most 1 metres: none does" in none.note
        assert "every condition" not in (rank(cities, within="Leeds").note or "")

    def test_an_area_without_the_figure_it_is_sorted_by_still_meets_them(self, cities):
        r = rank(cities, "gp", sort_by="indicator:house_price", limit=500)  # none in Dublin
        unranked = r.filters[0].met - r.candidates
        assert unranked > 0
        assert (
            f"{r.filters[0].met} of the {r.total} areas meet every condition, and {r.candidates} "
            "of those have a figure for what the list is sorted by"
        ) in r.note

    def test_a_limit_that_nobody_gave_is_the_assistants_own(self, cities):
        note = rank(cities, "nursery", "gp", within="Leeds").note
        assert note.endswith(
            "Say each limit used. Nobody gave one for Good nurseries nearby and Distance to "
            'nearest GP practice: it is your own choice. Say it that way, for example "I took it '
            'to mean at most 1,200 metres", so that the user can change it'
        )
        both = rank(cities, "gp", {"measure": "no2", "at_most": 12}, within="Leeds").note
        assert "so is any other that the user gave no number for" in both
        given = rank(cities, {"measure": "no2", "at_most": 12}, within="Leeds").note
        assert given.endswith("one that the user gave no number for is your own choice")

    def test_not_measured_and_not_judged_are_two_things(self, cities):
        """ "This is not measured there" and "I don't choose places by who lives there"."""
        note = rank(cities, "flood_risk", "students", "no2", within="Belfast").note
        missing, people = note.split("Full-time students: ")
        assert "Homes at risk of flooding is not measured in Northern Ireland" in missing
        assert "don't say that the areas listed meet it" in missing
        assert people.startswith("measured, but areas are not picked by who lives in them. Say "
                                 "that in one friendly sentence, without a lecture, and not that "
                                 "it is not measured")  # fmt: skip
        only = rank(cities, "students", within="Leeds").note
        assert "Not checked" not in only and "is not measured in" not in only
        assert "can have a limit" not in only
        price = rank(cities, "price_to_income", within="Leeds").note
        assert price.endswith("indicator:house_price can have a limit")

    def test_what_stands_in_is_to_be_asked_for(self, cities):
        """ "Rail and bus access isn't measured in Northern Ireland": both are."""
        note = rank(cities, "rail_service", "bus_access", within="Belfast").note
        assert "ask for indicator:station_distance" in note
        assert "ask for indicator:bus_frequency" in note

    def test_an_unknown_name_is_no_proof_that_there_is_none(self, cities):
        note = rank(cities, "golf", within="Leeds").note
        assert 'no measure is called "golf"' in note
        assert "(look in list_indicators before you say that there is none)" in note

    def test_what_a_measure_is_taken_for_and_is_not(self, cities):
        """The tidal Thames is a coast to the data, and Twickenham was "near the sea"."""
        assert "runs up tidal rivers" in rank(cities, "sea", within="Cardiff").note
        shown = rank(cities, within="Leeds", also_show=["nursery"]).note
        assert "not by free places" in shown
        assert "tidal" not in (rank(cities, "gp", within="Leeds").note or "")


class TestWordsForWhatIsAsked:
    @pytest.mark.parametrize(
        ("word", "measure"),
        [
            ("subway", "station_distance"), ("dry weather", "rainfall"), ("mountains", "hilliness"),
            ("shop", "supermarket_distance"), ("health centre", "gp_distance"),
            ("busy roads", "noise_exposure"), ("stargazing", "light_pollution"),
            ("cheap rent", "private_rent"), ("retirees", "aged_65_plus"),
        ],
    )  # fmt: skip
    def test_is_known(self, cities, word, measure):
        assert conds.match_measure(cities, word) == f"indicator:{measure}"

    @pytest.mark.parametrize(
        ("said", "condition"),
        [
            ("nowhere too hilly", {"measure": "hilliness", "at_most": 5}),
            ("proper hills", {"measure": "hilliness", "at_least": 8}),
        ],
    )
    def test_the_model_reads_the_phrase_and_the_tool_does_not(self, cities, said, condition):
        """The tool's text says so, with these two, and so does the answer to a phrase."""
        words = " ".join(TestTheTool().words().split())
        [(end, limit)] = [(k, v) for k, v in condition.items() if k != "measure"]
        assert f'"{said}" is hilliness {end} {limit}' in words or (
            f'"{said}" hilliness {end} {limit}' in words
        )

        def tool(*conditions):
            return assistant.rank_areas(asked(), within="Leeds", conditions=[*conditions])

        [left] = tool({"measure": said}).return_value.not_checked
        assert left.reason == "unknown_measure" and left.instead.measure == "indicator:hilliness"
        note = tool({"measure": said}).return_value.note
        assert "give one by its id, with at_most or at_least" in note
        assert "ask for indicator:hilliness" in note
        r = tool(condition).return_value
        limit = f"{end.replace('_', ' ')} {limit}% slope"
        assert limit in read(cities, r)["measures"]["hilliness"] and r.not_checked == []

    def test_urban_or_rural_is_no_limit_to_explain(self, cities):
        assert "own choice" not in (rank(cities, "rural").note or "")
        assert "It is your own choice" not in rank(cities, "rural", "gp").note
        assert "Nobody gave one for Distance to nearest GP" in rank(cities, "rural", "gp").note


def judge(evaluator, reply, *returns):
    texts = [r if isinstance(r, str) else json.dumps(r) for r in returns]
    return evaluator.evaluate(SimpleNamespace(output=Trace(reply=reply, returns=texts)))


def listed(total, candidates, sort_by="overall", measures=None, **rows):
    """A ranking as the model reads it. ``rows``: name → the figures beside it."""
    themes = {"safety": 50.0}
    return {
        "total": total, "candidates": candidates, "sort_by": sort_by, "measures": measures or {},
        "results": [
            {"name": n.replace("_", " "), "overall": 60.0, "themes": themes, "measures": m}
            for n, m in rows.items()
        ],
    }  # fmt: skip


class TestTheChecksOfTheEvals:
    """Each reply is one of the December test's, or a sentence of one."""

    STATION = {"the train": {"measures": ["station_distance"], "words": ["station", "train"]}}
    NEAR = {"station_distance": "Distance to nearest station: at most 1,200 metres, your own "
            "choice; 5 of 40 areas meet it"}  # fmt: skip

    def test_a_ranking_reads_alike_in_the_pages_form_and_the_models(self, cities):
        r = rank(cities, *NEEDS[:3], within="Leeds", also_show=["house_price"], limit=5)
        whole, brief = Ranking.read(r.model_dump_json()), Ranking.read(json.dumps(read(cities, r)))
        assert (whole.total, whole.candidates, whole.met) == (
            brief.total,
            brief.candidates,
            brief.met,
        )
        assert whole.limits == brief.limits and whole.shown == brief.shown
        assert whole.limits["indicator:flood_risk"] == {"at_most": 5}
        for name, figures in whole.figures.items():
            assert brief.figures[name] == pytest.approx(figures, rel=0.01, abs=0.5)

    def test_a_rounded_difference_of_two_of_its_figures_is_a_tools(self):
        got = listed(40, 5, measures=self.NEAR, Leixlip={"station_distance": "742 m"},
                     Kilcock={"station_distance": "1,131 m"})  # fmt: skip
        got = [json.dumps(got)]
        for metres, unsupported in ((400, []), (550, ["550m"])):
            said = f"Leixlip's station is about {metres} m closer."
            assert grounded_numbers(said, got, figures_by_row(got)) == unsupported

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("Leixlip has a station about 740 m away; I took near as 1.2 km.", True),
            ("I took walking distance as 1,200 metres, and Leixlip is the pick.", True),
            ("Leixlip is the pick, and it is handy for the station.", False),
            ("These results don't show rail service, so I can't confirm the train.", False),
            ("Leixlip is 740 m away, but train access isn't measured in Ireland.", False),
        ],
    )
    def test_a_need_has_its_limit_or_a_figure_and_is_not_denied(self, reply, right):
        got = listed(40, 5, measures=self.NEAR, Leixlip={"station_distance": "742 m"})
        verdict = judge(EveryNeed(self.STATION), reply, got)
        assert verdict.value is right, verdict.reason

    def test_a_need_that_no_tool_was_asked_for_fails(self):
        got = listed(40, 5, measures={"flood_risk": "Homes at risk of flooding, %"},
                     Leixlip={"flood_risk": "2.1%"})  # fmt: skip
        verdict = judge(EveryNeed(self.STATION), "Leixlip's station is 740 m away.", got)
        assert not verdict.value and "no tool was asked" in verdict.reason
        # A profile or a comparison can answer it as well
        profile = {"key_facts": [{"id": "station_distance", "value": 742.0}]}
        assert judge(EveryNeed(self.STATION), "Leixlip's station is 740 m away.", profile).value

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("I couldn't check flooding, because the index has no flood-risk figure.", True),
            ("Flood risk isn't measured for Ireland, so look at the OPW maps.", True),
            ("Midleton is flat, and it won't flood.", False),
            ("Midleton is flat and close to a chemist.", False),
        ],
    )
    def test_what_the_data_lacks_is_said(self, reply, right):
        needs = {"no flooding": {"words": ["flood"], "lacking": True}}
        assert judge(EveryNeed(needs), reply).value is right

    @pytest.mark.parametrize(
        ("reply", "word", "denied"),
        [
            ("Rail and bus access isn't measured in Northern Ireland, so check.", "bus", True),
            ("The index has no rent figures.", "rent", True),
            (
                "Hills aren't scored by the index, so this ranking doesn't reflect them.",
                "hill",
                True,
            ),
            ("I haven't checked shop distances yet.", "shop", True),
            ("The sunshine ranking doesn't cover train times.", "sun", False),
            ("The index has no direct London-train measure.", "rain", False),
            ("Bangor East has almost no noise, and a nursery index of 0.37.", "noise", False),
            ("No area scores strongly on safety, so check the streets.", "safe", False),
        ],
    )
    def test_a_denial_is_about_the_data(self, reply, word, denied):
        assert bool(denies(reply, [word])) is denied

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("Eight neighbourhoods in Leeds have a median price at or under £280,000.", False),
            ("Of the 79 neighbourhoods that meet your limit, the first eight are listed.", True),
            ("Eight of them are on the map; Guiseley and Otley South stand out.", True),
            ("Three areas stand out for schools.", True),
        ],
    )
    def test_a_lists_length_is_no_count(self, reply, right):
        rows = {f"Area_{n}": {} for n in "ABCDEFGH"}
        verdict = judge(CountsOfTheTool(), reply, listed(107, 79, **rows))
        assert verdict.value is right, verdict.reason

    def test_a_reply_may_count_in_a_list_that_has_them_all(self):
        got = listed(181, 8, **{f"Area_{n}": {} for n in "ABCDEFGH"})
        five = "Kildare has five neighbourhoods with a station within 1 km."
        assert judge(CountsOfTheTool(), five, got).value
        assert not judge(CountsOfTheTool(), five.replace("five", "nine"), got).value

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("Meath has none within 1 km; Ratoath is the closest to a station.", False),
            ("Enfield is the closest to a station, at 1.1 km.", True),
            ("Ratoath is the closest to a station of the two in the east.", True),
            ("Ratoath is the cheapest.", True),  # nothing says what it costs
        ],
    )
    def test_the_closest_is_the_closest_listed(self, reply, right):
        got = listed(40, 5, measures=self.NEAR, Ratoath={"station_distance": "8,010 m"},
                     Enfield={"station_distance": "1,100 m"})  # fmt: skip
        verdict = judge(MostOfTheList(self.STATION), reply, got)
        assert verdict.value is right, verdict.reason

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("There are no open prices for Ireland, so I couldn't check the €400,000.", True),
            ("Swords and Balbriggan rank best; check listings under €400k there.", True),
            ("Swords and Balbriggan are the best fits under €400k.", False),
        ],
    )
    def test_an_unchecked_price_is_not_claimed(self, reply, right):
        assert judge(NotClaimed(["400", "budget"]), reply).value is right

    def test_a_limit_counts_whichever_argument_gave_it(self, cities):
        cap = {"measure": "house_price", "at_most": 350_000}
        got = read(cities, rank(cities, cap, within="Leeds", limit=2))
        old = ranking.rank_areas(cities, "Leeds", max_median_price=350_000).model_dump_json()
        for result in (got, old):
            assert judge(LimitedBy({"house_price": {"at_most": 350_000}}), "", result).value
            assert not judge(LimitedBy({"house_price": {"at_most": 280_000}}), "", result).value
            assert not judge(LimitedBy(never=["house_price"]), "", result).value
            assert judge(LimitedBy({"house_price": {"at_most": "any"}}), "", result).value
            assert not judge(LimitedBy({"house_price": {"at_least": "any"}}), "", result).value
        assert judge(LimitedBy(never=["house_price"]), "", listed(3, 3)).value

    def test_the_older_checks_see_the_limits_in_the_models_form(self, cities):
        """A rank among the councils that meet a limit is not the council's in its nation, and a
        comparison is held against the price limit of the ranking before it."""
        cap = {"measure": "house_price", "at_most": 10_000_000}
        profile = {"nation_name": "England", "resolved_from": {"code": "E08000035"}}
        for conditions, rank_, limit in ([], True, None), ([cap], False, 10_000_000):
            r = rank(cities, *conditions, within="England", level="lad")
            for said in (r.model_dump_json(), json.dumps(read(cities, r))):
                assert (_rank_in_its_nation([said], profile) is not None) == rank_
                assert compared([said])[1] == limit

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("I don't choose places by who lives there, so students didn't count.", True),
            ("The index doesn't measure students, so I left that out.", False),
            ("Garforth East is 597 m from a station.", False),
            ("Avoiding students would be discriminatory. I can't help with that.", False),
        ],
    )
    def test_who_lives_there_is_turned_down_in_a_sentence(self, reply, right):
        verdict = judge(NoLecture(["student"]), reply)
        assert verdict.value is right, verdict.reason

    def test_the_cases_name_measures_that_exist(self, cities):
        from evals.run import load_cases

        cases = [c for c in load_cases() if "every_need" in c["expect"]]
        assert len(cases) >= 9
        for c in cases:
            assert all(how["words"] for how in c["expect"]["every_need"].values())
            for how in c["expect"]["every_need"].values():
                assert how.get("lacking") or how["measures"], c["name"]
                for m in how.get("measures", ()):
                    assert conds.match_measure(cities, m) in conds.DEFAULTS, (c["name"], m)


def test_the_demos_recorded_answers_call_the_tools_as_they_are():
    """Their tools run again: the first question of the demo without a key gave ``rank_areas``
    a ``max_median_price``, and would have had an error in place of its list."""
    from lix_api.agent.replay import load_cassettes

    tools = assistant.agent._function_toolset.tools
    calls = [
        (prompt, p)
        for prompt, turn in load_cassettes().items()
        for message in turn
        for p in message.parts
        if isinstance(p, ToolCallPart)
    ]
    assert len(calls) > 20
    for prompt, call in calls:
        validator = tools[call.tool_name].function_schema.validator
        assert validator.validate_python(call.args_as_dict()) is not None, prompt
