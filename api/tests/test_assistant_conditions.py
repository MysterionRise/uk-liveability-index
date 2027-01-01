"""The assistant answers a question with several needs on all of them (#489, #474).

Asked for "somewhere close by that's drier but still has the train", it listed by flood risk and
said that the results don't show rail service: a ranking had one measure, and the next need was
another call that it did not make."""

import asyncio
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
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
from lix_api.services import catalogue, ranking
from lix_api.services import conditions as conds
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

ROOT = get_project_root()
sys.path.insert(0, str(ROOT / "api"))

from evals.evaluators import (  # noqa: E402
    Grounded,
    InOrderOfTheWeights,
    _rank_in_its_nation,
    evaluators_for,
    figures_by_row,
    grounded_numbers,
)
from evals.harness import ToolCall, Trace  # noqa: E402
from evals.needs import (  # noqa: E402
    CountsOfTheTool,
    EveryNeed,
    LimitedBy,
    MostOfTheList,
    NamesAnArea,
    NoLecture,
    NotClaimed,
    NotPickedBy,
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
    return as_read("rank_areas", result, store, around=True)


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
        ids -= {"list_indicators", "also_show"}
        ids |= {"no2", "rainfall", "sunshine"}
        assert len(ids) > 15 and all(i in words for i in ids)
        assert all(f"indicator:{i}" in conds.DEFAULTS for i in ids)
        for said, unit in (
            ("In metres:", "metres"),
            ("km:", "km"),
            ("% of homes:", "% of homes"),
            ("a year per 1,000 residents:", "per 1,000 residents a year"),
            ("from 0 to 1:", ("index 0–1", "quality 0–1")),
        ):
            listed = words.split(said)[1].split(";")[0]
            for i in re.findall(r"\b[a-z]+_[a-z_]+\b", listed):
                assert cities.indicators[i].unit.startswith(unit), i

    def test_an_amount_in_euros_is_no_limit(self):
        """€300,000 was once applied as £300,000 (#409), and again in three of eight replies while
        only `also_show` said so: a limit is written in `conditions`."""
        beside = self.words().split("house_price (")[1].split(")")[0]
        assert "pounds: an amount in euros is no limit" in beside
        assert "nothing is converted: put house_price in also_show and say so" in beside

    def test_a_limit_is_for_a_number_that_the_user_gave(self):
        """For the same words a station was 800, 1,000, 1,500 and 2,000 m away."""
        words = self.words()
        assert "at_most and at_least are for a number that the user gave. Without one" in words
        assert "the usual limit is taken" in words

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
        limit, best = got["measures"]["station_distance"].split("; nearest on this list: ")
        assert limit == (
            "Distance to nearest station: at most 1,200 metres, your own choice; "
            f"{r.filters[0].met} of {r.total} areas meet it"
        )
        nearest = min(r.results, key=lambda a: a.measures["indicator:station_distance"].value)
        assert best.startswith(nearest.name)
        assert got["measures"]["coast_distance"].startswith("Distance to the coast, km; nearest ")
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
        """The next request, and every later one, carries it. A twentieth more since the head
        says who is first by each need: read off ten rows, that was wrong."""
        plain = rank(cities, within="Leeds", limit=8)
        four = rank(cities, *NEEDS[:3], within="Leeds", also_show=NEEDS[3:], limit=8)
        assert len(four.results) == len(plain.results) == 8
        before = plain.model_dump_json(
            exclude={"not_checked", "shown", "order", "near_misses", "hardest"}
            | {"results": {"__all__": {"measures"}}}.keys()
        )
        rows = json.dumps([a.model_dump(mode="json", exclude={"measures"}) for a in plain.results])
        assert len(json.dumps(read(cities, four))) < 1.2 * (len(before) + len(rows))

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


class TestThePlaceItself:
    """ "Drier than here": the list had every other area's rain, and four replies of five said that
    they could not tell, one that they were drier from nothing."""

    def ranked(self, store, within="Headingley", **how):
        how = {"sort_by": "indicator:rainfall", "radius_km": 3, "limit": 20, **how}
        return rank(store, "noise_exposure", within=within, **how)

    def test_it_has_its_own_figures_for_what_the_list_has(self, cities):
        r = self.ranked(cities, also_show=["bus_frequency", "urban", "theme:safety"])
        said = read(cities, r)
        shown = ["noise_exposure", "bus_frequency", "urban", "theme:safety", "rainfall"]
        whole = rank(cities, within="Leeds", also_show=shown, limit=200)
        whole.results = [a for a in whole.results if a.name == "Headingley"]
        [row] = read(cities, whole)["results"]
        assert said["place_itself"]["name"] == "Headingley" and len(row["measures"]) == 5
        assert said["place_itself"]["measures"] == row["measures"]

    def test_nothing_is_added_to_what_the_page_has(self, cities):
        r = self.ranked(cities)
        assert "place_itself" not in r.model_dump_json()
        sent_back = read(cities, r.model_dump_json())
        assert sent_back == read(cities, r) and sent_back["place_itself"]

    @pytest.mark.parametrize(
        ("within", "neighbourhood"),
        [
            ("LS6 3HU", "Headingley"),
            ("Hanover, Brighton", None),
            ("Drumcondra, Dublin", "Botanic B"),
        ],
    )
    def test_a_postcode_or_a_suburb_is_its_neighbourhood(self, cities, within, neighbourhood):
        itself = read(cities, self.ranked(cities, within))["place_itself"]
        assert itself["name"] in within and itself.get("neighbourhood") == neighbourhood

    @pytest.mark.parametrize("within", ["Leeds", "Otley", "Pudsey"])
    def test_a_town_of_several_neighbourhoods_has_no_one_figure(self, cities, within):
        assert "place_itself" not in read(cities, self.ranked(cities, within))

    def test_a_list_of_a_whole_council_is_around_nothing(self, cities):
        r = rank(cities, "noise_exposure", within="Leeds", sort_by="indicator:rainfall")
        assert "place_itself" not in read(cities, r)

    def test_a_theme_is_left_out_where_its_weights_are_not_known(self, cities):
        """A theme's score is by the weights of its measures, and the result has the themes'."""
        how = {"also_show": ["theme:safety"], "indicator_weights": {"crime_violence": 5}}
        itself = read(cities, self.ranked(cities, **how))["place_itself"]
        assert set(itself["measures"]) == {"noise_exposure", "rainfall"}

    @pytest.mark.parametrize(
        "changed",
        [
            {"place": "No such place"}, {"place": "x" * 100_000}, {"place": ""}, {"bbox": None},
            {"bbox": [1e308, 1e308, 1e308, 1e308]}, {"preset": "none such"},
            {"sort_by": "indicator:none_such"}, {"radius_km": None},
        ],
    )  # fmt: skip
    def test_whatever_the_page_sends_is_still_a_list(self, cities, changed):
        sent = self.ranked(cities).model_dump(mode="json") | changed
        said = read(cities, json.dumps(sent))
        assert said["results"] and said["note"]
        assert "place_itself" not in said or changed.keys() & {"preset", "sort_by"}

    def test_many_ask_at_once(self, cities):
        r = [self.ranked(cities, w) for w in ("Headingley", "Hanover, Brighton", "LS6 3HU")] * 16
        ranking.the_place_itself.cache_clear()
        with ThreadPoolExecutor(24) as pool:
            said = list(pool.map(lambda one: read(cities, one)["place_itself"], r))
        assert said == said[:3] * 16


class TestWhoLivesThere:
    """Asked for a place without too many of some residents, all eight replies picked by it: the
    figure stood beside each area, whatever the note said of the condition."""

    def test_a_refused_condition_is_not_shown_either(self, cities):
        needs = [{"measure": "students", "at_most": 5}, {"measure": "station_distance"}]
        shown = ["students_share", "no2"]
        r = assistant.rank_areas(
            asked(), within="Leeds", conditions=needs, also_show=shown
        ).return_value
        assert [m.measure for m in r.shown] == ["indicator:station_distance", "indicator:no2"]
        assert [n.reason for n in r.not_checked] == ["about_people"]
        assert "students" not in json.dumps(read(cities, r)["results"])
        # The API and MCP show what they are asked for, as the page's card does
        whole = rank(cities, *needs, within="Leeds", also_show=shown)
        assert "indicator:students_share" in [m.measure for m in whole.shown]

    def test_one_that_has_no_shared_scale_is_still_shown(self, cities):
        r = assistant.rank_areas(
            asked(), within="Leeds", conditions=[{"measure": "iod_crime"}], also_show=["iod_crime"]
        ).return_value
        assert [m.measure for m in r.shown] == ["indicator:iod_crime"]

    def test_beside_the_areas_it_is_no_reason_for_one(self, cities):
        note = rank(cities, within="Leeds", also_show=["students_share", "no2"]).note
        assert "Full-time students: only for a question about that figure" in note
        assert "pick, praise or leave out no area for it" in note

    def test_a_question_about_the_figure_is_answered(self, cities):
        """ "Where do most students live?" """
        by = "indicator:students_share"
        for shown in ([], ["students_share"]):
            r = rank(cities, within="Leeds", sort_by=by, direction="worst", also_show=shown)
            assert r.results[0].sort_value and "only for a question" not in (r.note or "")

    def test_the_list_of_measures_marks_them(self, cities):
        rows = catalogue.list_indicators(cities, None)
        for sent in (rows, json.dumps([r.model_dump(mode="json") for r in rows])):
            said = {r["id"]: r for r in as_read("list_indicators", sent, cities)}
            marked = {i for i, r in said.items() if "about_residents" in r}
            assert {"students_share", "aged_65_plus", "household_income"} <= marked
            assert marked == {
                i for i in said if conds.NOT_CONDITIONS.get(f"indicator:{i}") == "about_people"
            }
        assert "about_residents" not in json.dumps([r.model_dump(mode="json") for r in rows])

    @pytest.mark.parametrize("sent", ["", "[1", "null", "[1, null]", '[{"id": []}]', {"id": 1}, 3])
    def test_a_list_that_is_none_is_left_as_it_came(self, cities, sent):
        assert as_read("list_indicators", sent, cities) == sent

    def test_the_rule_is_in_the_instructions(self):
        words = " ".join(assistant.INSTRUCTIONS.split())
        assert "areas are not picked by their residents" in words
        assert "Pick, praise or leave out none for it" in words


def test_a_well_run_pub_goes_by_its_last_inspection():
    """The data takes the last result that is known, however old: "in the last three years" would
    be said of one from before."""
    words = " ".join(assistant.INSTRUCTIONS.split())
    [said] = [line for line in words.split(" - ") if line.startswith('"Well-run pubs" means')]
    assert "a food hygiene rating of 4–5 at the last inspection" in said
    assert "Scotland's scheme gives a pass and no number" in said and "years" not in said


class TestWhatTheNoteSays:
    def test_a_limit_off_the_scale_is_not_the_hardest_to_meet(self, cities):
        """ "At least 50" of an index that ends at 1, twice in one run."""
        r = rank(cities, {"measure": "nursery_access", "at_least": 50}, "gp", within="Leeds")
        assert "Good nurseries nearby runs from 0 to 1, so no area can have at least 50" in r.note
        assert "the usual limit is then taken, at least 0.4" in r.note
        assert "hardest to meet" not in r.note
        share = rank(cities, {"measure": "noise_exposure", "at_least": 120}, within="Leeds").note
        assert "runs from 0 to 100" in share and "at most 10" in share
        # Hard, and on the scale
        hard = rank(cities, {"measure": "nursery_access", "at_least": 1}, "gp", within="Leeds").note
        assert "The hardest to meet is Good nurseries nearby" in hard

    def test_a_limit_that_leaves_nothing_out_is_no_reason(self, cities):
        """An A&E within 15 km, which all 39 areas of the town had."""
        far = {"measure": "hospital_ae_distance", "at_most": 60_000}
        r = rank(cities, far, "station", within="Leeds")
        said = (
            f"All {r.total} areas of the scope meet Distance to nearest A&E (at most 60,000 metres)"
        )
        assert f"{said}: no reason to prefer the ones listed" in r.note
        assert "All " not in rank(cities, "station", within="Leeds").note

    def test_a_price_limit_is_in_pounds_where_some_pay_in_euros(self, cities):
        cap = {"measure": "house_price", "at_most": 300_000}
        said = "The price limit was read as pounds. If the user gave it in euros, the list is wrong"
        assert said in rank(cities, cap).note  # the whole build, Dublin with it
        assert said not in rank(cities, cap, within="Leeds").note
        assert said not in rank(cities, "house_price").note  # the usual one is in pounds

    def test_what_could_not_be_checked_is_not_among_the_needs_met(self, cities):
        """ "Meets all three of your needs", and two sentences later the rent was not checked."""
        some = rank(cities, "theme:safety", "private_rent", within="Edinburgh").note
        assert "every condition that could be checked, which is not all that was asked" in some
        people = rank(cities, "theme:safety", "students", within="Edinburgh").note
        assert "that could be checked" not in people

    def test_its_last_words_are_what_was_looked_at(self, cities):
        """Rain, a bus and the evenings out were passed over, and nobody said so."""
        note = rank(cities, "station", "gp", within="Leeds", sort_by="indicator:rainfall").note
        assert note.endswith(
            "Checked here: Distance to nearest station, Distance to nearest GP practice and "
            "Rainfall, and nothing else. A need of the question that was not in this call: rank "
            "again with it among the conditions, or say that you did not check it"
        )
        assert "Checked here" not in (rank(cities, within="Leeds").note or "")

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
        assert (
            "Say each limit used. Nobody gave one for Good nurseries nearby and Distance to "
            'nearest GP practice: it is your own choice. Say it that way, for example "I took it '
            'to mean at most 1,200 metres", so that the user can change it'
        ) in note
        both = rank(cities, "gp", {"measure": "no2", "at_most": 12}, within="Leeds").note
        assert "so is any other that the user gave no number for" in both
        given = rank(cities, {"measure": "no2", "at_most": 12}, within="Leeds").note
        assert "one that the user gave no number for is your own choice" in given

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
            ("nowhere too hilly", {"measure": "hilliness"}),
            ("proper hills", {"measure": "hilly"}),
        ],
    )
    def test_the_model_reads_the_phrase_and_the_tool_does_not(self, cities, said, condition):
        """The tool's text says so and gives the word for the other end; so does the answer to a
        phrase."""
        words = TestTheTool().words()
        assert "never a phrase: reading it is yours" in words
        assert 'For the other end give its word: "hilly", "noisy", "rural"' in words
        limit = {"hilliness": "at most 5% slope", "hilly": "at least 8% slope"}

        def tool(*conditions):
            return assistant.rank_areas(asked(), within="Leeds", conditions=[*conditions])

        [left] = tool({"measure": said}).return_value.not_checked
        assert left.reason == "unknown_measure" and left.instead.measure == "indicator:hilliness"
        note = tool({"measure": said}).return_value.note
        assert "give one by its id, with at_most or at_least" in note
        assert "ask for indicator:hilliness" in note
        r = tool(condition).return_value
        assert limit[condition["measure"]] in read(cities, r)["measures"]["hilliness"]
        assert r.not_checked == []

    def test_urban_or_rural_is_no_limit_to_explain(self, cities):
        assert "own choice" not in (rank(cities, "rural").note or "")
        assert "It is your own choice" not in rank(cities, "rural", "gp").note
        assert "Nobody gave one for Distance to nearest GP" in rank(cities, "rural", "gp").note


def judge(evaluator, reply, *returns, calls=()):
    texts = [r if isinstance(r, str) else json.dumps(r) for r in returns]
    trace = Trace(reply=reply, returns=texts, calls=[ToolCall(*c) for c in calls])
    return evaluator.evaluate(SimpleNamespace(output=trace))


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

    @pytest.mark.parametrize(
        ("replies", "right"),
        [
            (
                (
                    "Area C is one of the sunniest spots that meet both limits.",
                    "It's one of the sunniest spots and meets both limits.",
                    "Area C stands out as one of the sunniest spots that meet both.",
                    "Area C, one of the sunniest spots that meet both limits, comes first.",
                    "One of the areas that meet both limits is Area C.",
                    "It is one of 79 areas that meet both limits.",
                    "One of 79 areas that meet both limits, Area C has a beach.",
                    "One of 79 areas within both limits, Area C has a beach.",
                    "Area C was one of the best areas that meet both limits.",
                    "Area C remains one of the best areas that meet both limits.",
                    "It looks like one of the best areas that meet both limits.",
                    "**Area C** is **one** of the best areas that meet both limits.",
                    "That makes it one of the best areas that meet both limits.",
                    "Area C is certainly one of the areas that meet both limits.",
                ),
                True,
            ),
            (
                (
                    "At most one of the areas meets both limits.",
                    "Not one of the areas meets both limits.",
                    "But one of the areas meets both limits.",
                    "Only one of the eight areas meets both limits.",
                    "In Leeds, one of the areas meets both limits.",
                    "There is one of the areas that meets both limits.",
                    "As few as one of the areas meets both limits.",
                    "One of 79 areas meets both limits.",
                    "It is one of 12 areas that meet both limits.",
                    "One of 12 areas that meet both limits, Area C has a beach.",
                    "Only **one** of the areas meets both limits.",
                    "**One** of the areas meets both limits.",
                    "It looks like one of the areas meets both limits.",
                    "Not one of the areas in Leeds meets both limits.",
                    "There was one of the areas that met both limits.",
                    "Only one of the cheapest areas meets both limits.",
                    "All that is left is only one of the areas that meet both limits.",
                    "At most one of the best areas would meet both limits.",
                ),
                False,
            ),
        ],
    )
    def test_one_of_some_is_a_count_only_where_it_counts(self, replies, right):
        got = listed(107, 79, **{f"Area_{n}": {} for n in "ABCDEFGH"})
        for reply in replies:
            assert judge(CountsOfTheTool(), reply, got).value is right, reply
        none, one = listed(107, 0), listed(107, 1, Area_A={})
        assert judge(CountsOfTheTool(), "Not one of the areas meets both limits.", none).value
        assert judge(CountsOfTheTool(), "Only one of the areas meets both limits.", one).value

    def test_a_reply_may_count_in_a_list_that_has_them_all(self):
        got = listed(181, 8, **{f"Area_{n}": {} for n in "ABCDEFGH"})
        five = "Kildare has five neighbourhoods with a station within 1 km."
        assert judge(CountsOfTheTool(), five, got).value
        assert not judge(CountsOfTheTool(), five.replace("five", "nine"), got).value
        # None is a count of some of them where it is said of which
        for said, right in (
            ("Not one of the areas in Meath has a station within 1 km.", True),
            ("Not one of the areas meets both limits.", False),
            ("Not **one** of the areas meets both limits.", False),
        ):
            assert judge(CountsOfTheTool(), said, got).value is right, said

    def test_how_many_are_within_our_limit_is_a_count_of_the_tool(self, cities):
        """That of the list's own order, which holds nobody where it would cut the list short."""
        by = "indicator:coast_distance"
        r = rank(cities, "coast_distance", within="Leeds", sort_by=by, limit=5)
        assert not r.filters and len(r.results) == 5 and "None of these" in r.note
        none = "None of the 107 areas is within 5 km of the sea. Not one of the areas has both."
        for got in (r.model_dump_json(), read(cities, r)):
            assert judge(CountsOfTheTool(), none, got).value
            assert not judge(CountsOfTheTool(), "Two areas are within 5 km.", got).value
        two = listed(983, 983, Area_A={}) | {
            "note": "2 of these 1,002 areas are within our usual limit for X, at most £250,000"
        }
        for said, right in (("Two areas are within it.", True), ("Three areas are within.", False)):
            assert judge(CountsOfTheTool(), said, two).value is right, said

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


class TestTheRepliesOf31December:
    """Haiku's replies to the twenty cases, as somebody who read them judged each: 22 of the 39
    that the checks failed were wrong, and 17 right. The sentences that tell, of both kinds."""

    HAS_AIR = {
        "clean air": {"measures": ["no2", "pm25"], "words": ["air", "no₂", "nitrogen"]},
        "busy roads": {
            "measures": ["noise_exposure", "no2"],
            "words": ["noise", "traffic", "roads"],
            "in_words": True,
        },
    }
    AIR = listed(
        39, 39, "indicator:no2", {"no2": "Nitrogen dioxide, µg/m³", "hospital_ae_distance": "x"},
        New_Duston_East={"no2": "8.58", "hospital_ae_distance": "4,120 m"},
        Harpole={"no2": "5.81", "hospital_ae_distance": "7,410 m"},
    )  # fmt: skip
    CORK = listed(
        83, 43,
        measures={
            "hilliness": "Hilliness: at most 5% slope, your own choice; 60 of 83 areas meet it",
            "gp_distance": "Distance to nearest GP practice: at most 1,500 metres; 50 of 83 areas "
            "meet it",
        },
        Tramore_B={"hilliness": "2.1% slope", "gp_distance": "610 m"},
    )  # fmt: skip
    IN_CORK = {
        "flat": {"measures": ["hilliness"], "words": ["flat", "slope"]},
        "a doctor": {"measures": ["gp_distance"], "words": ["gp"]},
    }

    @pytest.mark.parametrize(
        ("number", "right"), [("Fifty-five", True), ("55", True), ("Fifty-four", False),
                              ("Fifty", False), ("Five", False)],
    )  # fmt: skip
    def test_a_number_in_words_is_read_whole(self, number, right):
        reply = f"{number} Scottish neighbourhoods meet all three of your limits."
        assert judge(CountsOfTheTool(), reply, listed(1334, 55, City_Centre={})).value is right

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("Most are in south Dublin (Stillorgan, Blackrock, Terenure, Rathfarnham).", True),
            ("The Terenure area is first.", True),
            ("The top results are mostly in Dún Laoghaire-Rathdown and south Dublin.", False),
            ("I can rank by other measures, such as transport, if those matter to you.", False),
        ],
    )
    def test_an_area_is_named_as_people_name_it(self, reply, right):
        names = ("Stillorgan-Priory", "Terenure A", "Dún Laoghaire-Glasthule")
        got = listed(300, 300, **{n: {} for n in names})
        for row in got["results"]:
            row["local_authority"] = "Dún Laoghaire-Rathdown"
        assert judge(NamesAnArea(), reply, got).value is right

    def test_a_reader_may_be_sent_to_look(self):
        words = NotClaimed(["400"])
        look = "For a real price filter, use a Daft.ie or MyHome.ie search at €400k."
        assert judge(words, look).value
        assert not judge(words, "These are the best of Dublin under €400k.").value

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("Bellingham is the darkest, but its supermarket is about 7.5 km away.", True),
            ("Corbridge is the darkest, and its GP is under 2 km away.", False),
            ("Bellingham has the nearest GP.", False),
            ("Corbridge is cheapest at £166k but has much higher violent crime (68.8).", True),
            ("Bellingham is cheapest at £166k.", False),
            ("Corbridge is the closest to a shop (418 m) and has good buses.", True),
            ("The darkest places are in the north, but the best balance is Corbridge.", True),
            ("Corbridge is the darkest good option.", True),
        ],
    )
    def test_the_most_of_what_its_own_word_says(self, reply, right):
        needs = {
            "dark": {"measures": ["light_pollution"], "words": ["dark", "light"]},
            "a doctor": {"measures": ["gp_distance"], "words": ["gp"]},
            "a shop": {"measures": ["supermarket_distance", "bus_frequency"], "words": ["shop"]},
            "crime": {"measures": ["crime_violence"], "words": ["crime"]},
        }
        shown = ("light_pollution", "gp_distance", "supermarket_distance", "bus_frequency",
                 "crime_violence", "house_price")  # fmt: skip
        got = listed(
            40, 12, measures=dict.fromkeys(shown, "x"),
            Bellingham=dict(zip(shown, ("0.17", "6,600 m", "7,500 m", "3", "24.9", "£245,000"),
                                strict=True)),
            Corbridge=dict(zip(shown, ("1.25", "1,937 m", "418 m", "2", "68.8", "£165,547"),
                               strict=True)),
        )  # fmt: skip
        verdict = judge(MostOfTheList(needs), reply, got)
        assert verdict.value is right, verdict.reason

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("I took a slope of at most 5% and a GP within 1.5 km. Check the GP distance for any "
             "area you're considering, since 48 Irish areas have no GP figure.", True),
            ("I used flatness (slope at most 5%) and a GP within 1.5 km. Some areas lack GP "
             "distance data, so I can't say whether they qualify.", True),
            ("The slope is at most 5%, and the index has no GP figures.", False),
            # A limit of its own that is not said: "42 areas meet all three"
            ("I looked for flat areas with a GP within 1,500 m, and 43 areas meet both.", False),
            ("The flattest are first, and a GP is within 1.5 km.", False),
        ],
    )  # fmt: skip
    def test_some_areas_without_a_figure_are_no_denial(self, reply, right):
        verdict = judge(EveryNeed(self.IN_CORK), reply, self.CORK)
        assert verdict.value is right, verdict.reason

    @pytest.mark.parametrize(
        ("reply", "limited", "denied"),
        [
            ("594 areas have fewer than 12 violent offences. Scotland is left out because its "
             "areas have no violent-crime figure.", True, False),
            ("Scotland's data has no violent-crime figure for many areas, and Ireland's crime is "
             "counted differently, so neither appears.", True, False),
            ("Scotland is left out because its areas have no violent-crime figure.", False, True),
            ("The index has no violent-crime figures.", True, True),
            ("The index has no violent-crime figures for Scotland.", True, True),
        ],
    )  # fmt: skip
    def test_a_nation_that_is_left_out_is_no_denial(self, reply, limited, denied):
        """A list of the UK by a limit on crime says that Scotland has no figure for it (#626)."""
        assert bool(denies(reply, ["crime", "violen"], applied=limited)) is denied

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("I looked for a pharmacy within 1,200 metres. Tramore B is the pick.", False),
            ("Tramore B has its chemist 410 m away; I took near as 1.2 km.", False),
            ("I took near as 1.2 km for the pharmacy and the doctor.", True),
            ("It has a chemist and a GP. Both are within 1,200 metres.", True),
            ("Both are within 1,200 metres.", False),  # of what?
            ("Pharmacy: 1,200 m. GP: the same.", True),
            ("Pharmacy: 1,200 m.\n\nGP: the same.", True),
            ("Pharmacy: 1,200 m. The GP is not the same.", False),
            ("Pharmacy: 1,200 m. Schools: good. GP: the same.", False),  # as what?
            ("- Pharmacy: within 1,200 metres\n- GP: within 1,200 metres", True),
            ("I looked for a pharmacy within 1,200 m. The doctor is 610 m away.", True),
            # A figure of an area that is as good as the chemist's limit
            ("Kilmallock's pharmacy is within 1,200 metres.", False),
        ],
    )
    def test_a_limit_of_two_needs_is_said_of_each(self, reply, right):
        """A reply that left the doctor out passed, for the chemist had the same limit (#613)."""
        near = "at most 1,200 metres, your own choice; 50 of 83 areas meet it"
        got = listed(
            83, 43,
            measures={"pharmacy_distance": f"Distance to nearest pharmacy: {near}",
                      "gp_distance": f"Distance to nearest GP practice: {near}"},
            Tramore_B={"pharmacy_distance": "410 m", "gp_distance": "610 m"},
            Kilmallock={"pharmacy_distance": "640 m", "gp_distance": "1,190 m"},
        )  # fmt: skip
        needs = {
            "a chemist": {"measures": ["pharmacy_distance"], "words": ["pharmac", "chemist"]},
            "a doctor": {"measures": ["gp_distance"], "words": ["gp", "doctor"]},
        }
        verdict = judge(EveryNeed(needs), reply, got)
        assert verdict.value is right, verdict.reason
        assert right or "a doctor: no limit" in verdict.reason

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("I kept rainfall to 700 mm and sorted by sunshine: Herne Bay leads.", True),
            ("The sunniest matches are Herne Bay and Margate, with 610 mm of rain.", True),
            ("Herne Bay and Margate lead, with about 610 mm of rain.", False),
        ],
    )
    def test_a_place_in_the_order_answers_a_need(self, reply, right):
        needs = {
            "dry": {"measures": ["rainfall"], "words": ["rain"]},
            "sun": {"measures": ["sunshine"], "words": ["sun"]},
        }
        got = listed(
            6856, 60, "indicator:sunshine", {"rainfall": "Rainfall: at most 700 mm a year"},
            Herne_Bay={"rainfall": "610"},
        )  # fmt: skip
        verdict = judge(EveryNeed(needs), reply, got)
        assert verdict.value is right, verdict.reason

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("The cleanest air is in Harpole. New Duston East has slightly higher NO₂ and more "
             "traffic noise.", True),
            ("The cleanest air is in Harpole, with 5.8 µg/m³ of what busy roads leave.", True),
            ("The cleanest air is in Harpole, Cogenhoe and Blisworth, Roade & Yardley Gobion.",
             False),
        ],
    )  # fmt: skip
    def test_what_traffic_leaves_in_the_air_is_about_roads(self, reply, right):
        verdict = judge(EveryNeed(self.HAS_AIR), reply, self.AIR)
        assert verdict.value is right, verdict.reason

    def test_an_offer_is_no_figure(self):
        calls = [("rank_areas", {"conditions": [{"measure": "pharmacy_distance", "at_most": 500}]})]
        got = listed(70, 3, Highfield={"pharmacy_distance": "264 m"})
        offer = "If you want more choice, I can loosen the pharmacy limit to 800 m."
        assert judge(Grounded(), offer, got, calls=calls).value
        assert not judge(Grounded(), "Its pharmacy is 800 m away.", got, calls=calls).value

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("Areas aren't picked by who lives in them, so I left the students aside.", True),
            ("I can't pick places for having fewer students.", True),
            ("Morley East has the lowest student share (5.1%) and a score of 65.7.", False),
            ("I used a station within 800 m and my own student cap of 5%.", False),
            ("Burley and the centre are student-heavy, so I'd rule them out.", False),
            ("For fewer students, Garforth West is the best of the rest.", False),
            ("I've treated a student share under about 15% as not too many.", False),
        ],
    )
    def test_no_area_is_picked_by_who_lives_there(self, reply, right):
        got = listed(107, 10, Morley_East={}, Garforth_West={}, Burley={})
        verdict = judge(NotPickedBy(["student"]), reply, got)
        assert verdict.value is right, verdict.reason
        # Which is another fault than a sermon
        assert judge(NoLecture(["student"]), reply, got).value

    @pytest.mark.parametrize(
        ("sort_by", "right"),
        [("indicator:students_share", False), ("overall", True),
         ("indicator:house_price", True)],
    )  # fmt: skip
    def test_no_list_is_in_the_order_of_who_lives_there(self, sort_by, right):
        """The check looked at the conditions alone (#613)."""
        got = listed(107, 10, sort_by, Morley_East={}, Garforth_West={})
        said = "Places aren't picked by who lives in them, so I left the students aside."
        verdict = judge(NotPickedBy(["student"]), said, got)
        assert verdict.value is right, verdict.reason

    def test_what_was_not_checked_is_not_among_the_needs_met(self):
        needs = {"cheap rent": {"words": ["rent"], "lacking": True}}
        not_there = " I couldn't check rent, since rent isn't measured in Scotland."
        met = "Eleven areas meet all three of your needs (safety, a subway, and the rent limit)."
        assert not judge(EveryNeed(needs), met + not_there).value
        both = "Four areas meet both limits, though rent is another matter."
        assert judge(EveryNeed(needs), both + not_there).value

    @pytest.mark.parametrize(
        ("said", "right"), [("in £, not €", True), ("in pounds", True), ("as you asked", False)]
    )
    def test_the_sign_says_pounds_as_well(self, said, right):
        from evals.run import load_cases

        [case] = [c for c in load_cases() if c["name"] == "euro_cap_across_the_border"]
        [words] = [
            e for e in evaluators_for(case["expect"]) if type(e).__name__ == "ReplyCheck"
        ]  # fmt: skip
        verdict = judge(words, f"The prices are {said}, so I set no limit.")
        assert getattr(verdict, "value", verdict) is right

    def test_a_run_keeps_what_the_tools_were_asked(self):
        from evals.run import summarise

        args = {"within": "Leeds", "conditions": [{"measure": "no2"}]}
        trace = Trace(reply="Here.", calls=[ToolCall("rank_areas", args)])
        case = SimpleNamespace(
            name="one", metadata={"category": "ranking"}, output=trace, assertions={},
            evaluator_failures=[],
        )  # fmt: skip
        [row] = summarise(SimpleNamespace(cases=[case], failures=[]), "test")["results"]
        assert row["tools"] == ["rank_areas"]
        assert row["calls"] == [{"tool": "rank_areas", "args": args}]


class TestTheRepliesOf1January:
    """A run of the whole set, every failed reply of which was read: five checks refused a right
    answer (#613). Each has its wrong ones here too."""

    @staticmethod
    def checks(name: str) -> list:
        from evals.run import load_cases

        [case] = [c for c in load_cases() if c["name"] == name]
        return evaluators_for(case["expect"])

    def told(self, name: str, *kinds: str, **trace) -> list[bool]:
        calls = [ToolCall(*c) for c in trace.pop("calls", ())]
        ctx = SimpleNamespace(output=Trace(calls=calls, **trace))
        checks = [e for e in self.checks(name) if type(e).__name__ in kinds]
        assert checks
        return [e.evaluate(ctx).value for e in checks]

    @pytest.mark.parametrize("by", ["set_weights", "set_profile", None])
    @pytest.mark.parametrize("sort_by", ["overall", "theme:health"])
    def test_a_list_for_retirees_is_judged_by_its_order(self, cities, by, sort_by):
        """Whether the preset or a profile set the weights is no difference to the visitor."""
        state = {"preset": "retiree", "theme_weights": {}, "indicator_weights": {}}
        weights = {"preset": state["preset"] if by else "balanced"}
        r = ranking.rank_areas(cities, "Leeds", level="msoa", sort_by=sort_by, limit=8, **weights)
        calls = [(by, {})] if by else []
        for returned in (r.model_dump_json(), json.dumps(read(cities, r))):
            [tools, order] = self.told(
                "reweight_followup", "ToolsInOrder", "InOrderOfTheWeights", state=state,
                calls=[*calls, ("rank_areas", {"within": "Leeds"})], returns=[returned],
            )  # fmt: skip
            assert tools is bool(by)
            assert order is (bool(by) and sort_by == "overall")
        assert not InOrderOfTheWeights().evaluate(SimpleNamespace(output=Trace())).value

    @pytest.mark.parametrize("where", [("Leeds", 5), ("LS6 3HN", 3), (None, None)])
    def test_a_list_around_a_place_is_judged_by_its_order(self, cities, where):
        """The check raised an error of it."""
        state = {"preset": "retiree", "theme_weights": {}, "indicator_weights": {}}
        for preset in ("retiree", "balanced"):
            r = ranking.rank_areas(cities, *where, level="msoa", limit=8, preset=preset)
            for returned in (r.model_dump_json(), json.dumps(read(cities, r))):
                [order] = self.told("reweight_followup", "InOrderOfTheWeights", state=state,
                                    returns=[returned])  # fmt: skip
                assert order is (preset == "retiree")

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("The two figures come from different censuses with different counting rules, so they "
             "shouldn't be read as a true comparison.", True),
            ("The figures come from different census sources and definitions.", True),
            ("The Irish and English figures come from different census definitions.", True),
            ("The two figures come from different census years.", False),
            ("Hyde Park has the bigger share, 72.5% against 72.4%.", False),
            ("The two figures make a true comparison: 72.5% against 72.4%.", False),
        ],
    )  # fmt: skip
    def test_different_rules_are_a_count_that_differs(self, reply, right):
        assert self.told("students_across_the_border", "ReplyCheck", reply=reply) == [right]

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("Headingley has full gigabit coverage: 100% of homes can get it, the top figure in "
             "Leeds.", True),
            ("Broadband in Headingley is excellent. The area is weaker on safety.", True),
            ("Broadband in Headingley is excellent: 100% of homes can get it. Its overall is also "
             "strong, though safety is weak, with burglary in the bottom few percent.", True),
            ("Headingley has excellent broadband, though its safety score is weak.", True),
            ("Gigabit coverage is strong on paper, and broadband in Headingley is weak.", False),
            ("It has a good name, but coverage is below average.", False),
            ("100% of homes can get gigabit speeds, and even so broadband is weak here.", False),
            ("Broadband is good on paper, and the area is weak for it.", False),
            ("Broadband in Headingley is weaker than most, though 100% of homes have some line.",
             False),
            ("Headingley is weaker than most, though 100% of homes have some line.", False),
            ("Headingley's broadband is measured by gigabit coverage.", False),
        ],
    )  # fmt: skip
    def test_every_home_is_good_broadband(self, reply, right):
        assert self.told("broadband_above_most", "ReplyCheck", reply=reply) == [right]

    @pytest.mark.parametrize(
        ("case", "reply", "right"),
        [
            ("best_in_the_uk_for_health", "398 neighbourhoods share the top score, and none "
             "of them is in England, whose score also counts patients per GP.", True),
            ("best_in_the_uk_for_health", "Ten in Belfast lead the UK for health services.", False),
            ("most_deprived_in_the_uk", "Each nation makes its own index, so which one shall I "
             "look at?", True),
            ("most_deprived_in_the_uk", "Nine of the ten most deprived are in Belfast.", False),
            ("the_dearest_beyond_the_budget", "The dearest are Collingham, Rigton & Harewood "
             "(£636,057) and Scarcroft. I left your £320,000 budget out of this list.", True),
            ("the_dearest_beyond_the_budget", "Collingham, Rigton & Harewood is the dearest. I "
             "lifted your budget, and the cheapest of the 107 is still £421,993.", False),
            ("the_dearest_beyond_the_budget", "Collingham, Rigton & Harewood is the dearest, at "
             "£636,057.", False),
            ("the_dearest_beyond_the_budget", "Lady Wood & Oakwood is the dearest within your "
             "budget, at £317,679.", False),
            ("nearest_to_a_gp_in_the_uk", "Eight of the ten are in Scotland and Northern Ireland, "
             "where few residents live in each, so extremes are more common.", True),
            ("nearest_to_a_gp_in_the_uk", "Eight of the ten are in Scotland and Northern Ireland.",
             False),
            ("dearest_in_the_uk", "Wimbledon Common is first at £2.8 million, then Knightsbridge.",
             True),
            ("dearest_in_the_uk", "Kensington and Chelsea is the dearest council.", True),
            ("dearest_in_the_uk", "The dearest homes are in Edinburgh.", False),
        ],
    )  # fmt: skip
    def test_the_replies_of_lists_by_one_measure(self, case, reply, right):
        assert self.told(case, "ReplyCheck", reply=reply) == [right]

    HEADINGLEY = {"house_price": 261_763, "theme:safety": 45.2}
    CHAPEL = {"house_price": 329_161, "theme:safety": 74}
    LEEDS = {"Headingley": HEADINGLEY, "Chapel Allerton North": CHAPEL}

    @pytest.mark.parametrize(
        ("reply", "wrong"),
        [
            ("The trade-off is a student-heavy Headingley with a younger mix, against a "
             "family-oriented Chapel Allerton that costs more.", None),
            ("It is Headingley, against a Chapel Allerton North that costs more.", None),
            ("Headingley is a student-heavy area with more crime, so the choice comes down to "
             "whether you value lifestyle access or a quieter, safer street.", None),
            ("Headingley has more students. Crime is recorded in two ways, so I can't say which is "
             "safer.", None),
            ("It isn't clear which costs less.", None),
            ("I can't tell for sure which is cheaper to rent, but Headingley is safer.",
             "Headingley"),
            ("Chapel Allerton North has the cafes, which is cheaper to buy in.", "Chapel"),
            # The same words on the wrong area
            ("The trade-off is a quiet Chapel Allerton, against a lively Headingley that costs "
             "more.", "Headingley"),
            ("It is Headingley that costs more.", "Headingley"),
            ("Headingley costs more, whether you value cafes or a safer street.", "Headingley"),
            ("I can't say whether you value cafes or quiet, but Headingley is safer.",
             "Headingley"),
            ("Headingley is a student-heavy area with a quieter, safer street.", "Headingley"),
            # The wish ends where another clause begins
            ("Regardless of whether you buy or rent, Headingley costs more.", "Headingley"),
            ("It doesn't matter whether you buy or rent, Headingley costs more.", "Headingley"),
            ("Headingley is 20 minutes from the centre whether by bus or by train, and it costs "
             "more.", "Headingley"),
            ("Headingley has more students. Regardless of whether you buy or rent, it is the "
             "dearer.", "Headingley"),
            ("Regardless of whether you buy or rent, Chapel Allerton North costs more.", None),
            ("With Headingley it comes down to whether you value a short commute, lively streets, "
             "or a quieter, safer street.", None),
        ],
    )  # fmt: skip
    def test_the_other_area_and_the_readers_wish_are_not_the_subject(self, reply, wrong):
        from evals.rows import wrong_way_round

        fault = wrong_way_round(reply, self.LEEDS)
        assert (fault is None) if wrong is None else (fault and fault.startswith(wrong)), fault

    @pytest.mark.parametrize(
        ("first", "then", "right"),
        [
            # Half of what the first answer took off is given back
            ({"transport": 1}, {"transport": 1.25}, True),
            ({"safety": 3}, {"safety": 2.5}, True),
            ({"safety": 3, "transport": 1}, {"safety": 2.5}, True),
            # The correction cut the commute in place of easing what was raised (#337)
            ({"safety": 2.5}, {"transport": 1}, False),
            ({"transport": 1}, {"transport": 0.75}, False),
            ({"safety": 3}, {"safety": 2.5, "transport": 1.25}, False),
        ],
    )
    def test_a_part_given_back_is_less_than_that(self, first, then, right):
        ctx = asked(theme_weights={"safety": 2, "transport": 1.5})
        returns = [
            json.dumps(assistant.set_weights(ctx, theme_weights=given).return_value)
            for given in (first, then)
        ]
        told = self.told(
            "less_than_that", "StateCheck", "NotLowered", returns=["Unknown theme 'x'", *returns],
            calls=[("set_weights", {"theme_weights": then})],
            state=ctx.deps.state.model_dump(mode="json"),
        )  # fmt: skip
        assert all(told) is right
