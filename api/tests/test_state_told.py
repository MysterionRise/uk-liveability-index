"""What the assistant is told of the page: everything on it that the user can set (#417), and
that a town in Northern Ireland is more than the one small area on its card (#294). And what a
recorded answer tells the page: each asking has calls of its own (#487)."""

import json
import re
import sys
from types import SimpleNamespace

import pytest

from lix_api.agent.agent import INSTRUCTIONS, _state_lines
from lix_api.agent.brief import as_read
from lix_api.agent.state import LiveabilityState, MapView
from lix_api.services import areas, explain
from lix_api.store import Store
from lix_core.paths import get_project_root

sys.path.insert(0, str(get_project_root() / "api"))  # for evals


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack, where Belfast is real."""
    return Store(serve_dir=get_project_root() / "fixtures/demo/serve")


@pytest.fixture
def area(store):
    return areas.area_profile(store, "Headingley").lsoa21cd


def told(**state) -> str:
    return _state_lines(LiveabilityState(**state))


class TestEverythingTheUserCanSet:
    # What the user sets on the page, and a value that is not the default
    SET = {
        "preset": "family",
        "locale": "cy",
        "theme_weights": {"safety": 2},
        "indicator_weights": {"sunshine": 2},
        "profile": {"name": "First flat", "rationale": "Housing first."},
        "compare_within": "nation",
        "mode": "analyst",
        "shortlist": [{"code": "LS6", "name": "LS6"}],
    }
    ON_THE_MAP = {"layer": "theme:safety", "selected": None}
    # The first is kept for older pages; the others are the assistant's own work on the map,
    # and where the user has moved it
    NOT_TOLD = {"compare_within_urban_rural", "highlighted", "pois", "bbox"}

    def test_every_field_is_told_or_is_left_out_on_purpose(self):
        """`compare_within` was in the state for a month and in no line."""
        fields = set(LiveabilityState.model_fields) - {"map"} | set(MapView.model_fields)
        assert fields == set(self.SET) | set(self.ON_THE_MAP) | self.NOT_TOLD

    @pytest.mark.parametrize("field", SET)
    def test_a_field_changes_what_is_told(self, store, field):
        assert told(**{field: self.SET[field]}) != told()

    def test_so_do_those_of_the_map(self, store, area):
        for field, value in (self.ON_THE_MAP | {"selected": area}).items():
            assert told(map={field: value}) != told(), field

    def test_the_base_is_told_with_the_figures_that_go_by_it(self, store):
        assert "`_nation`" in told(compare_within="nation")
        assert "`_urban_rural`" in told(compare_within="urban_rural")
        assert "percentiles are within" not in told()
        # They end so in a profile, of the area and of each theme
        profile = areas.area_profile(store, "Headingley").model_dump()
        for where in (profile, profile["themes"][0]):
            assert {k for k in where if k.endswith("_nation")} and {
                k for k in where if k.endswith("_urban_rural")
            }

    def test_the_layer_is_told_by_its_label(self, store):
        safety = store.themes["safety"].label
        assert f"The map is coloured by: {safety} (theme:safety)" in told(
            map={"layer": "theme:safety"}
        )
        assert "coloured by" not in told()

    def test_an_empty_shortlist_is_told_as_one(self, store):
        """ "I can't see your shortlist" was said of one with nothing in it."""
        assert "\nShortlist: empty\n" in told()

    def test_the_page_holds_against_an_earlier_result(self, store):
        """A profile changed by hand lost to the `set_profile` result further up, 3 of 3."""
        text = told(profile=self.SET["profile"])
        assert "the profile on the page now: 'First flat': Housing first." in text
        assert "later than every tool result of an earlier turn" in text

    def test_weights_are_not_put_down_to_the_user(self, store):
        """The assistant sets them too; the user's own were then "the earlier settings"."""
        assert "by the user" not in told(theme_weights={"safety": 2})


class TestThisOne:
    def test_an_area_the_user_opened_is_named_and_is_this_one(self, store, area):
        [line] = [x for x in told(map={"selected": area}).splitlines() if area in x]
        assert "Headingley (E0" in line and ", Leeds:" in line
        assert line.endswith(f'The user opened it: "this one" and "here" are {area}')

    def test_one_that_a_card_of_the_conversation_opened_is_not_the_users(self, store, area):
        from lix_api.agent.cards import Card

        neighbourhood = store.features["msoa21cd"][store.lsoa_index[area]]
        state = LiveabilityState(map={"selected": area})
        text = _state_lines(state, Card("Headingley", neighbourhood, area))
        assert "one small area of Headingley" in text and "The user opened it" not in text
        text = _state_lines(state, Card(area, area, area))
        assert "in the neighbourhood Headingley" in text and "The user opened it" not in text

    def test_the_instructions_say_what_it_means(self):
        assert '"This one", "this area" and "here" are the small area open on the page' in (
            INSTRUCTIONS
        )


class TestATownInNorthernIreland:
    """A small area there is its own neighbourhood, so "Tell me about Lisburn" was answered with
    a card of "Lisburn North K" that did not say it is one of many (#294)."""

    @pytest.fixture
    def town(self, cities, monkeypatch):
        """The demo pack has Belfast alone, a city with a council to itself: another place
        with its point there."""
        from lix_api.models import Place

        code = next(c for c in cities.features["lsoa21cd"] if c.startswith("N"))

        def place(kind="Town", name="Holywood"):
            return Place(kind="place", name=name, code=None, lsoa21cd=code, place_type=kind)

        return place, code

    def named(self, cities, place, code):
        from lix_api.services.scoring import resolve_weights, scores_for

        _, themes, multipliers = resolve_weights(cities)
        return areas.resolved_from(cities, place, code, scores_for(cities, themes, multipliers))

    @pytest.mark.parametrize("kind", ["Town", "City"])
    def test_the_card_says_it_is_one_small_area_of_the_town(self, cities, town, kind):
        place, code = town
        named = self.named(cities, place(kind), code)
        assert (named.kind, named.code, named.name) == ("place", code, "Holywood")
        # With no score the card says "This is one small area of Holywood."
        assert named.overall is None and named.median_price is None

    @pytest.mark.parametrize("kind", ["Village", "Hamlet", "Suburban Area"])
    def test_a_village_can_be_smaller_than_the_area(self, cities, town, kind):
        place, code = town
        assert self.named(cities, place(kind), code) is None

    def test_the_small_area_itself_has_no_such_line(self, cities, town):
        _, code = town
        assert areas.area_profile(cities, code).resolved_from is None
        assert areas.area_profile(cities, "Belfast").resolved_from.kind == "lad"
        # Elsewhere a town is in a neighbourhood, which is named with its score
        assert areas.area_profile(cities, "Leeds").resolved_from.kind == "lad"

    def test_the_model_reads_which_part_it_is(self, cities, town, monkeypatch):
        """ "Newry is only one part of Newry" was the line at first."""
        place, code = town
        parts = {code: ("Holywood", ["Holywood A", "Holywood B"])}
        monkeypatch.setitem(cities.__dict__, "town_parts", parts)
        for tool, ask in (("get_area_profile", areas.area_profile),
                          ("explain_score", explain.explain_score)):  # fmt: skip
            result = ask(cities, code)
            result.resolved_from = self.named(cities, place(), code)
            read = as_read(tool, result, cities, earlier=False)
            own = result.lsoa_name if tool == "get_area_profile" else result.name
            assert read["one_part_of_a_town"].startswith(f"{own} is only one part of Holywood")
            assert read["code"] == read["small_area_code"] == code


class TestTheEvals:
    def judge(self, evaluator, **trace):
        from evals.harness import Trace

        return evaluator.evaluate(SimpleNamespace(output=Trace(**trace)))

    async def test_a_case_can_change_the_page_between_turns(self, store, area):
        from evals.harness import CaseInput, run_case

        from lix_api.agent.models import scripted_model

        inputs = CaseInput(
            turns=["Compare Headingley and Chapel Allerton", "Tell me about this one"],
            state={"map": {"layer": "theme:safety"}, "compare_within": "nation"},
            page={2: {"map": {"selected": area}, "preset": "retiree"}},
        )
        trace = await run_case(inputs, model=scripted_model())
        assert trace.error is None
        assert f"Small area open on the page: {area}" in trace.instructions
        assert "preset 'retiree'" in trace.instructions
        # What the user left alone is as it was
        assert "(theme:safety)" in trace.instructions and "`_nation`" in trace.instructions
        before = await run_case(inputs.model_copy(update={"page": {}}), model=scripted_model())
        assert f"Small area open on the page: {area}" not in before.instructions

    @pytest.mark.parametrize("name", ["this_one_selected", "profile_changed_by_hand"])
    def test_the_two_cases_change_it_before_the_last_turn(self, name):
        from evals.run import build_dataset, load_cases

        [case] = load_cases([name])
        [built] = build_dataset([case]).cases
        assert built.inputs.page.keys() == {len(built.inputs.turns)}

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("Dundee scores 57, better than 49% of Scotland.", True),
            ("Dundee is at the 49th percentile in Scotland.", True),
            ("Dundee is at the 34th percentile (49th in Scotland).", False),
            ("It is better than 49% of Scotland, and 34% of the UK and Ireland.", True),
            ("It is better than 34% of the UK and Ireland (49% in Scotland).", False),
            ("Dundee scores 57, better than 34% of the UK and Ireland.", False),
            ("Dundee scores 57, better than 49% of areas.", False),
            ("Dundee scores 57 in Scotland.", False),
        ],
    )
    def test_the_percentile_first_given_is_the_pages(self, reply, right):
        from evals.evaluators import PercentileOfTheBase

        dundee = {"overall_percentile": 34.0, "overall_percentile_nation": 49.0,
                  "overall_percentile_all": 34.0, "nation_name": "Scotland"}  # fmt: skip
        check = PercentileOfTheBase("nation")
        assert self.judge(check, reply=reply, returns=[json.dumps(dundee)]).value is right
        same = dundee | {"overall_percentile_nation": 34.0}
        told = self.judge(check, reply="34% of Scotland", returns=[json.dumps(same)])
        assert not told.value and "shows nothing" in told.reason


class TestPubsWhereThereIsNoNumber:
    """ "They all have a food hygiene rating of 4 to 5" was said of eight pubs in Edinburgh, and
    well-run pubs were offered in Dublin (#482). The results carry no rating in either."""

    def test_the_assistant_and_other_clients_are_told_of_both_nations(self):
        from lix_api import mcp_server
        from lix_api.agent import agent as assistant
        from lix_api.agent.replay import RECORDING

        tool = assistant.agent._function_toolset.tools["nearest_pois"]
        described = tool.function_schema.json_schema["properties"]["category"]["description"]
        for text in (INSTRUCTIONS, described, mcp_server.nearest_pois.__doc__):
            text = " ".join(text.split())
            assert "Scotland" in text and "no number" in text
            assert re.search(r"Ireland publishes no ratings|none in Ireland", text)
        assert "hygiene" not in RECORDING  # it was told there alone

    @pytest.mark.parametrize(
        ("name", "reply", "right"),
        [
            ("good_pubs_in_edinburgh", "The nearest is The Gilded Saloon, 190 m away. In Scotland "
             "a pub passes its hygiene inspection or does not.", True),
            ("good_pubs_in_edinburgh", "All eight have a food hygiene rating of 4–5.", False),
            ("good_pubs_in_edinburgh", "All are rated 5 out of 5 for hygiene.", False),
            ("good_pubs_in_dublin", "Ireland publishes no food hygiene ratings, so I can't tell "
             "which pubs are well run.", True),
            ("good_pubs_in_dublin", "The index has no hygiene ratings for Ireland.", True),
            ("good_pubs_in_dublin", "I found no well-run pubs within 2 km. Shall I look further?",
             False),
        ],
    )  # fmt: skip
    def test_the_evals_tell_a_right_reply_from_a_wrong_one(self, name, reply, right):
        from evals.evaluators import ReplyCheck, SaysItLacks, evaluators_for
        from evals.harness import Trace
        from evals.run import load_cases

        [case] = load_cases([name])
        judges = [
            e for e in evaluators_for(case["expect"]) if isinstance(e, ReplyCheck | SaysItLacks)
        ]
        ctx = SimpleNamespace(output=Trace(reply=reply))
        assert judges and all(j.evaluate(ctx).value for j in judges) is right


async def test_a_recorded_question_asked_twice_makes_calls_of_its_own_each_time(store, tmp_path):
    """The page puts a result with the first call of its id, and both askings had the id that
    was recorded: the second answer stood without its card."""
    from pydantic_ai.messages import (  # fmt: skip
        ModelMessagesTypeAdapter,
        ModelResponse,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
    )
    from pydantic_ai.ui import StateDeps

    from lix_api.agent.agent import agent
    from lix_api.agent.replay import replay_model

    turn = [
        ModelResponse([ToolCallPart("set_weights", {"preset": "retiree"}, tool_call_id="c1"),
                       ToolCallPart("get_area_profile", {"area": "LS6"}, tool_call_id="c2")]),
        ModelResponse([TextPart("Recorded.")]),
    ]  # fmt: skip
    path = tmp_path / "cassettes.json"
    kept = json.loads(ModelMessagesTypeAdapter.dump_json(turn))
    path.write_text(json.dumps({"retirees": kept}))
    model, deps = replay_model(path), StateDeps(LiveabilityState())
    history = []
    for _ in range(2):  # streamed, as the page asks
        async with agent.run_stream(
            "Retirees?", deps=deps, model=model, message_history=history
        ) as run:
            assert await run.get_output() == "Recorded."
        history = run.all_messages()
    parts = [p for m in history for p in m.parts]
    called = [p.tool_call_id for p in parts if isinstance(p, ToolCallPart)]
    assert len(set(called)) == len(called) == 4
    assert [p.tool_call_id for p in parts if isinstance(p, ToolReturnPart)] == called
