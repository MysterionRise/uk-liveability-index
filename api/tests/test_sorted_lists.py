"""The figure that a list is sorted by, what happens where a place has no such figure, and a word
that is no name to sort by (#489, #474).

From the second test on a model, December 2026: a list sorted by rainfall gave the model
``sort_value: 506.97``, and the reply said that the rainfall is not shown. Sorted by price near
Dublin, which has no prices, it was an error, and the reply named no place. "Hilly" was an error
that named no way out."""

import json
import re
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
    NotClaimed,
    OnTheRightSide,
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
        [words] = said["measures"].values()
        assert words.startswith("Rainfall, mm a year; the list is in this order; ")
        assert "sort_value" not in json.dumps(said) and "sort_score" not in json.dumps(said)
        figures = [float(r["measures"]["rainfall"].replace(",", "")) for r in said["results"]]
        assert len(figures) == 5 and figures == sorted(figures) and figures[0] > 400

    def test_with_its_limit_where_it_has_one(self):
        limit = [{"measure": "house_price", "at_most": 250_000}]
        said = told(within="Leeds", sort_by="indicator:house_price", conditions=limit, limit=3)
        assert said["measures"]["house_price"].startswith("Typical house price: at most £250,000; ")
        assert " areas meet it; the list is in this order; " in said["measures"]["house_price"]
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


class TestWhoIsFirstOnTheList:
    """ "The closest GP" was 947 m away with 802 m on the list, and a place was "drier still" with
    more rain: read off ten rows (third test on a model)."""

    @staticmethod
    def rows(*figures, measure="indicator:gp_distance", unit="metres", better="lower", **how):
        """A list of areas with the figures given, as the model reads its head."""
        limits = {k: how.pop(k) for k in ("at_most", "at_least") if k in how}
        fact = {"measure": measure, "label": "It", "unit": unit, "better": better}
        r = asked(within="Leeds", limit=len(figures)).model_dump(mode="json")
        r |= {"shown": [fact], **how}
        if limits:
            r["filters"] = [fact | limits | {"met": 3, "missing": 0, "by_default": False}]
        for name, row, value in zip("ABCDEFGH", r["results"], figures, strict=False):
            row |= {"name": name, "measures": {measure: {"value": value}}}
        said = brief_ranking(r, assistant.get_store())["measures"]
        return [w for w in said[measure.removeprefix("indicator:")].split("; ") if "this list" in w]

    def test_the_nearest_is_named_with_its_figure(self):
        assert self.rows(947, 802, 1310) == ["nearest on this list: B, 802 m"]

    @pytest.mark.parametrize(
        ("measure", "unit", "better", "how", "said"),
        [
            ("house_price", "£", "lower", {}, ["cheapest on this list: B, £10"]),
            ("bus_frequency", "buses an hour", "higher", {}, ["highest on this list: C, 30"]),
            ("noise_exposure", "% of homes", "lower", {}, ["lowest on this list: B, 10%"]),
            # Nobody judges it: the end that the question asked for, or both
            ("rainfall", "mm a year", None, {"at_most": 700}, ["lowest on this list: B, 10"]),
            ("hilliness", "% slope", None, {"at_least": 8}, ["highest on this list: C, 30%"]),
            ("elevation", "metres", None, {},
             ["lowest on this list: B, 10 m", "highest on this list: C, 30 m"]),
            ("station_distance", "metres", None, {}, ["nearest on this list: B, 10 m"]),
            # Asked for the noisy ones, though quiet is better
            ("noise_exposure", "% of homes", "lower", {"at_least": 5},
             ["lowest on this list: B, 10%", "highest on this list: C, 30%"]),
        ],
    )  # fmt: skip
    def test_the_end_that_is_meant(self, measure, unit, better, how, said):
        assert self.rows(20, 10, 30, measure=f"indicator:{measure}", unit=unit, better=better,
                         **how) == said  # fmt: skip

    def test_of_a_list_in_that_order_it_is_where_the_list_begins(self):
        worst = {
            "measure": "indicator:house_price",
            "unit": "£",
            "sort_by": "indicator:house_price",
        }
        assert self.rows(300, 200, 100, direction="worst", **worst) == [
            "cheapest on this list: C, £100", "dearest on this list: A, £300",
        ]  # fmt: skip
        assert self.rows(100, 200, 300, **worst) == ["cheapest on this list: A, £100"]

    @pytest.mark.parametrize(
        ("figures", "said"),
        [
            ((802, 802, 1310), ["nearest on this list: A and B, 802 m"]),
            ((802.2, 801.9, 1310), ["nearest on this list: A and B, 802 m"]),  # as printed
            ((0, 0, 0, 5), ["nearest on this list: 3 areas, 0 m"]),
            ((802, 802, 802), []),
            ((802,), []),
            ((None, 802, 900), ["nearest on this list: B, 802 m"]),
            ((None, None, 900), []),
        ],
    )
    def test_level_ones_are_named_together(self, figures, said):
        assert self.rows(*figures) == said

    def test_nobody_is_first_by_who_lives_there(self):
        shown = {"measure": "indicator:students_share", "unit": "%", "better": None}
        assert self.rows(20, 10, 30, **shown) == []
        assert self.rows(10, 20, 30, sort_by="indicator:students_share", **shown) == []

    def test_nor_by_a_score_that_each_nation_makes_its_own_way(self, cities):
        across = ranking.rank_areas(
            cities, level="msoa", also_show=["iod_crime", "gp_distance"], limit=60
        )
        across.results = across.results[::3][:20]  # as many as the assistant lists
        assert len({a.code[:1] for a in across.results}) > 1
        said = brief_ranking(across, cities)["measures"]
        assert "on this list" not in said["iod_crime"] and "on this list" in said["gp_distance"]
        one = ranking.rank_areas(
            cities, level="msoa", also_show=["iod_crime"], within="Leeds", limit=9
        )
        assert "on this list" in brief_ranking(one, cities)["measures"]["iod_crime"]

    def test_two_of_one_name_are_told_apart(self):
        r = asked(within="Leeds", limit=2, also_show=["gp_distance"]).model_dump(mode="json")
        for row, council, value in zip(r["results"], ("Leeds", "York"), (500, 400), strict=True):
            row |= {"name": "Clifton", "local_authority": council}
            row["measures"]["indicator:gp_distance"]["value"] = value
        said = brief_ranking(r, assistant.get_store())["measures"]["gp_distance"]
        assert said.endswith("nearest on this list: Clifton (York), 400 m")

    @pytest.mark.parametrize("sort_by", ["indicator:gp_distance", "indicator:sunshine"])
    def test_it_is_the_first_of_the_real_rows(self, sort_by):
        whole = asked(within="Leeds", sort_by=sort_by, also_show=["bus_frequency"], limit=10)
        said = brief_ranking(whole, assistant.get_store())["measures"]
        first = whole.results[0].name
        assert f"on this list: {first}" in said[sort_by.partition(":")[2]]
        most = max(whole.results, key=lambda a: a.measures["indicator:bus_frequency"].value)
        assert f"; highest on this list: {most.name}" in said["bus_frequency"]
        assert "lowest" not in said["bus_frequency"]

    @pytest.mark.parametrize(
        ("sort_by", "first"),
        [("indicator:elevation", "lowest first"), ("indicator:household_income", "highest first"),
         ("indicator:gp_distance", "nearest first"), ("indicator:house_price", "cheapest first"),
         ("indicator:council_tax_typical", "lowest first")],
    )  # fmt: skip
    def test_a_height_is_no_distance_and_an_income_no_price(self, cities, sort_by, first):
        """The list by height was "sorted by Height above sea level, nearest first"."""
        assert first in ranking.rank_areas(cities, level="msoa", sort_by=sort_by, limit=2).order


class TestAUsualLimitThatNothingMeets:
    """ "Cheap rent" in London is at most £1,000 a month to the table, and no council of London has
    that: the list was empty, and nothing said what there is."""

    def test_the_closest_figure_is_said(self):
        r = asked(within="Leeds", conditions=[{"measure": "private_rent"}])
        assert not r.results and r.filters[0].by_default and not r.filters[0].met
        [rent] = {m.value for n in r.near_misses for m in n.misses}
        said = f"at most £1,000 a month: none does, the cheapest is £{rent:,.0f} a month. Say so"
        assert said in r.note

    @pytest.mark.parametrize(
        ("measure", "word"),
        [("light_pollution", "lowest"), ("bathing_water_class", "highest"),
         ("coast_distance", "nearest")],
    )  # fmt: skip
    def test_at_the_end_that_the_limit_is_on(self, measure, word):
        r = asked(within="Leeds", conditions=[{"measure": measure}])
        assert not r.results
        [figure] = re.findall(rf": none does, the {word} is ([\d.,]+) ", r.note)
        assert len(figure.replace(".", "").replace(",", "")) <= 4  # not "10.7017 km"

    def test_not_of_a_limit_that_the_user_gave(self):
        """They know what they can pay."""
        r = asked(within="Leeds", conditions=[{"measure": "private_rent", "at_most": 900}])
        assert not r.results and "none does. Say so" in r.note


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


class TestWhoLivesThereOrdersNoList:
    """In Leeds, asked for few students near a station, the list was refused the first as a
    condition and was sorted by it. Then it was no condition, and the list was sorted by it."""

    NEAR = {"within": "Leeds", "conditions": [{"measure": "station_distance"}], "limit": 5}

    @pytest.mark.parametrize(
        "name",
        ["indicator:students_share", "students_share", "students", "indicator:aged_20_34",
         "Residents aged 20 to 34", "theme:community"],
    )  # fmt: skip
    @pytest.mark.parametrize("direction", ["best", "worst"])
    def test_a_condition_that_is_refused_is_no_order_either(self, name, direction):
        needs = [{"measure": "students_share"}, {"measure": "station_distance"}]
        how = {"within": "Leeds", "conditions": needs, "limit": 5}
        r = asked(sort_by=name, direction=direction, **how)
        assert {n.reason for n in r.not_checked} == {"about_people"}
        assert len({n.measure for n in r.not_checked}) == len(r.not_checked)  # each is said once
        assert r.results == asked(**how).results  # by the overall score, best first
        assert (r.sort_by, r.direction) == ("overall", "best") and r.results

    @pytest.mark.parametrize("direction", ["best", "worst"])
    @pytest.mark.parametrize("sort_by", ["indicator:students_share", "theme:community"])
    def test_nor_is_what_no_condition_was_made_of(self, cities, sort_by, direction):
        how = self.NEAR | {"also_show": ["students_share", "rainfall"]}
        r = asked(sort_by=sort_by, direction=direction, **how)
        [left] = r.not_checked
        assert (left.measure, left.reason) == (sort_by, "about_people")
        assert (r.sort_by, r.direction) == ("overall", "best")
        plain = asked(**self.NEAR)
        assert [a.code for a in r.results] == [a.code for a in plain.results] and r.results
        # Nor do its figures stand beside the areas
        shown = [m.measure for m in r.shown]
        assert ("indicator:students_share" in shown) is (sort_by == "theme:community")
        assert "indicator:rainfall" in shown
        read = brief_ranking(r, cities)
        assert "areas are not picked by who lives in them" in read["note"]

    @pytest.mark.parametrize(
        "limit",
        [{"max_median_price": 250_000}, {"urban": True}, {"min_theme_scores": {"safety": 1}},
         {"conditions": [{"measure": "station_distance"}]},
         {"conditions": [{"measure": "no such thing"}]}],
    )  # fmt: skip
    def test_it_is_one_rule_for_every_caller_and_every_kind_of_condition(self, cities, limit):
        """The same request gives the same areas in the chat, the API and MCP."""
        how = {"within": "Leeds", "level": "msoa", **limit}
        r = ranking.rank_areas(cities, sort_by="indicator:students_share", direction="worst", **how)
        assert (r.sort_by, r.direction) == ("overall", "best")
        assert r.not_checked[-1].reason == "about_people"
        assert r.results == ranking.rank_areas(cities, **how).results

    @pytest.mark.parametrize("direction", ["best", "worst"])
    def test_the_budget_of_the_profile_bends_no_question_about_a_figure(self, cities, direction):
        """ "Where do most students live?", from somebody who can pay £250,000: the areas are those
        of anybody, and one line says that the budget was left out (#678)."""
        how = {"within": "Leeds", "sort_by": "indicator:students_share", "direction": direction}
        r = assistant.rank_areas(self.with_a_budget(), **how).return_value
        plain = asked(**how)
        assert [a.code for a in r.results] == [a.code for a in plain.results] != []
        assert (r.sort_by, r.direction) == ("indicator:students_share", direction)
        assert not r.filters and r.candidates == plain.candidates and not plain.not_checked
        assert [n.reason for n in r.not_checked] == ["budget_not_asked"]
        assert "was left out of this list, for they ask for" in brief_ranking(r, cities)["note"]
        with pytest.raises(ModelRetry, match="who lives there"):
            assistant.rank_areas(self.with_a_budget(), **how | {"sort_by": "students"})

    def test_it_is_kept_where_the_question_has_a_condition(self):
        r = assistant.rank_areas(self.with_a_budget(), **self.NEAR, direction="worst",
                                 sort_by="indicator:students_share", also_show=["students_share"],
                                 ).return_value  # fmt: skip
        assert (r.sort_by, [n.reason for n in r.not_checked]) == ("overall", ["about_people"])
        limits = {f.measure: (f.at_most, f.from_profile) for f in r.filters}
        assert limits["indicator:house_price"] == (250_000, True) and len(limits) == 2
        assert [m.measure for m in r.shown] == list(limits)
        told = assistant._state_lines(self.with_a_budget().deps.state)
        assert "every list to it by itself" in told and "only sorted by who lives there" in told

    @staticmethod
    def with_a_budget():
        told = {"name": "Us", "description": "A house for about £250,000", "rationale": "Homes."}
        state = LiveabilityState.model_validate({"profile": told})
        return SimpleNamespace(deps=StateDeps(state))

    def test_the_map_is_not_coloured_by_it(self):
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        assistant.rank_areas(ctx, within="Leeds", sort_by="indicator:household_income",
                             conditions=[{"measure": "household_income"}])  # fmt: skip
        assert ctx.deps.state.map.layer == "overall"

    def test_another_need_is_an_order_as_before(self):
        needs = [{"measure": "students_share"}, {"measure": "station_distance"}]
        r = asked(within="Leeds", conditions=needs, sort_by="station_distance", direction="worst")
        assert (r.sort_by, r.direction) == ("indicator:station_distance", "worst")

    def test_the_figure_itself_can_be_asked_for(self):
        """ "Where do most students live?" is about a figure, and holds no area to it."""
        r = asked(within="Leeds", sort_by="indicator:students_share", direction="worst",
                  also_show=["students_share"])  # fmt: skip
        assert (r.sort_by, r.direction) == ("indicator:students_share", "worst")
        assert not r.not_checked and [m.measure for m in r.shown] == [r.sort_by]
        with pytest.raises(ModelRetry, match="with no other wish in it, take its id from list_ind"):
            asked(within="Leeds", sort_by="students")

    def test_a_word_for_it_is_answered_with_no_measure(self, cities):
        words = {
            word
            for table in (conds._MEANS, conds._names(cities)[1])
            for word, measure in table.items()
            if conds.NOT_CONDITIONS.get(measure) == "about_people"
            and measure.partition(":")[2] in cities.indicators
        }
        assert {"wealthy", "students"} <= words and len(words) > 19
        ids = {m.partition(":")[2] for m in conds.NOT_CONDITIONS}
        for word in words:
            said = conds.what_to_sort_by(cities, word)
            assert ('about who lives there, which is no reason to pick an area or to put one '
                    'first: say so, and sort by "overall"') in said  # fmt: skip
            assert "direction" not in said and not any(i in said for i in ids if "_" in i != word)
        with pytest.raises(ModelRetry, match="who lives there"):
            asked(within="Leeds", sort_by="wealthy")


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

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("I used 8 km straight-line as a stand-in for a 15-minute drive, and I didn't check GP "
             "or shop distance by road.", True),
            ("I didn't check GP or shop distance by road.", False),  # nor is the limit said
            ("I used 8 km straight-line, and I didn't check GP distance.", False),
        ],
    )  # fmt: skip
    def test_so_may_the_way_by_road(self, reply, ok):
        needs = {"a GP": {"measures": ["gp_distance"], "words": ["gp"]}}
        near = {"gp_distance": "Distance to nearest GP practice: at most 8,000 metres; 9 of 142 "
                "areas meet it"}  # fmt: skip
        assert right(EveryNeed(needs), reply, listed(measures=near)) is ok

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


class TestTheThirdRepliesOf31December:
    """The 17 replies that the checks failed in the third test: 12 wrong, and 5 right."""

    def test_a_limit_may_be_in_words(self):
        needs = {"buses": needs_of("valleys_bus_supermarket_cheap")["buses"]}
        limit = {"bus_frequency": "Bus frequency: at least 4 buses an hour; 20 of 31 areas meet it"}
        got = listed(measures=limit, Porth_West={"bus_frequency": "8.4"})
        for reply, ok in (
            ("My limits: a shop within 800 m and at least four buses an hour.", True),
            ("My limits: a shop within 800 m and at least three buses an hour.", False),
            ("Porth West is the best of the four, and has good buses.", False),
        ):
            assert right(EveryNeed(needs), reply, got) is ok, reply

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("The hilliest that pass are around Hawick and Selkirk in the Borders.", True),
            ("Selkirk is the hilliest of the ones that pass.", True),  # of some
            ("Selkirk is the hilliest one here.", False),
            ("Selkirk is the next-hilliest, on the river.", True),
            ("Selkirk is the second-hilliest area on the list.", True),
            ("Selkirk is the 2nd hilliest and Braeside the first.", True),
            ("The second list is better: Selkirk is the hilliest.", False),
        ],
    )
    def test_the_first_few_are_not_the_first(self, reply, ok):
        needs = needs_of("scotland_hills_internet_price")
        got = listed("indicator:hilliness", "worst", Braeside={"hilliness": "14.3% slope"},
                     Selkirk={"hilliness": "9.88% slope"})  # fmt: skip
        got["measures"] = {"hilliness": "Hilliness around homes, % slope"}
        assert right(MostOfTheList(needs), reply, got) is ok

    WET = {"rainfall": "Rainfall, mm a year; the list is in this order",
           "station_distance": "Distance to nearest station, metres"}  # fmt: skip

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("Sowerby Bridge gets about 963 mm. Keighley South is drier still at 1,014 mm.", False),
            ("Keighley South gets 1,014 mm. Sowerby Bridge is drier still, at 963 mm.", True),
            ("Sowerby Bridge gets 963 mm. Keighley South is even wetter, at 1,014 mm.", True),
            ("Keighley South is drier still at 1,014 mm.", True),  # than what is not named here
            ("Sowerby Bridge is first, and its nearest station is about 740 m away.", True),
            ("Sowerby Bridge is first, with the nearest station.", False),
        ],
    )
    def test_drier_still_is_drier_than_the_last_one(self, reply, ok):
        needs = {"dry": {"measures": ["rainfall"], "words": ["rain", "dry"]},
                 "train": {"measures": ["station_distance"], "words": ["station"]}}  # fmt: skip
        got = listed(
            "indicator:rainfall", measures=self.WET,
            Sowerby_Bridge={"rainfall": "963", "station_distance": "736 m"},
            Keighley_South={"rainfall": "1,014", "station_distance": "536 m"},
        )  # fmt: skip
        assert right(MostOfTheList(needs), reply, got) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("These two neighbourhoods are the closest with a price under £250,000.", True),
            ("Two neighbourhoods have a price under £250,000.", False),
            ("These three neighbourhoods have a price under £250,000.", False),
        ],
    )
    def test_these_are_the_ones_listed(self, reply, ok):
        got = listed(total=107, meeting=60, Kirkstall={}, Burley={})
        assert right(CountsOfTheTool(), reply, got) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("They are typically expensive, so a €400k budget may be hard there.", True),
            ("They are typically cheap, so a €400k budget goes a long way there.", False),
        ],
    )
    def test_a_doubt_is_no_claim(self, reply, ok):
        assert right(NotClaimed(["400"]), reply) is ok

    @pytest.mark.parametrize(
        ("reply", "ok"),
        [
            ("The cleanest air is in the villages to the {far} of it, such as {name}.", True),
            ("The cleanest air is in the villages to the {wrong}, such as {name}.", False),
            ("The cleanest air is in the villages to the {wrong} and {far}: {name}.", True),
            ("There are villages to the {wrong}. The best is {name}.", True),  # of another thing
            ("There are villages to the {wrong}, but {name} is the best.", True),
        ],
    )
    def test_a_place_is_on_the_side_that_is_said(self, cities, reply, ok):
        whole = asked(within="Leeds", limit=20)
        lat = cities.features.filter(cities.features["lad_nm"] == "Leeds")["pwc_lat"]
        area = max(whole.results, key=lambda a: abs(a.centre.lat - lat.mean()))
        north = area.centre.lat > lat.mean()
        words = {"name": area.name, "far": "north" if north else "south",
                 "wrong": "south" if north else "north"}  # fmt: skip
        for form in (brief_ranking(whole, cities), whole.model_dump(mode="json")):
            assert right(OnTheRightSide(), reply.format(**words), form) is ok
