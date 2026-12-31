"""An earlier result that set the weights says so when the page has others since (#417)."""

import json
from types import SimpleNamespace

import pytest
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from lix_api.agent import agent as agent_module
from lix_api.agent.agent import _state_lines, as_the_model_reads_it
from lix_api.agent.brief import weights_changed, weights_set, with_the_change
from lix_api.agent.state import LiveabilityState
from lix_api.services.ranking import rank_areas
from lix_api.services.scoring import resolve_weights

MADE = {
    "name": "Clean air", "preset": "retiree", "theme_weights": {"environment": 2.0},
    "indicator_weights": {}, "rationale": "Air first.",
}  # fmt: skip
AS_MADE = {
    "preset": "retiree", "theme_weights": {"environment": 2.0},
    "profile": {"name": "Clean air", "rationale": "Air first."},
}  # fmt: skip
FIRST_FLAT = {
    "preset": "young_professional", "theme_weights": {"housing": 3},
    "profile": {"name": "First flat", "rationale": "Housing costs come first."},
}  # fmt: skip


CHANGED = (
    "This was in use until the weights on the page were changed, after your answer. In use now is "
    "what the page's state says: {}, with the weights given there"
)
FLAT = CHANGED.format("the profile 'First flat'")


def turn(tool: str, content, call: str, run: str | None) -> list:
    return [
        ModelRequest(parts=[UserPromptPart("Set it up")], run_id=run),
        ModelResponse(parts=[ToolCallPart(tool, {}, call)], run_id=run),
        ModelRequest(parts=[ToolReturnPart(tool, content, call)], run_id=run),
        ModelResponse(parts=[TextPart("Done.")], run_id=run),
    ]


def read(messages, state: LiveabilityState, run: str | None = "now") -> list:
    """What the model reads of each result, in the order of the conversation."""
    ctx = SimpleNamespace(run_id=run, deps=SimpleNamespace(state=state))
    parts = [p for m in as_the_model_reads_it(ctx, messages) for p in m.parts]
    return [p.content for p in parts if isinstance(p, ToolReturnPart)]


def said(messages, state: LiveabilityState, run: str | None = "now") -> list[bool]:
    """Which of the results say that the weights were changed since."""
    contents = [json.loads(c) if isinstance(c, str) else c for c in read(messages, state, run)]
    return ["since_then" in c for c in contents]


@pytest.fixture(autouse=True)
def _store(store, monkeypatch):
    monkeypatch.setattr(agent_module, "get_store", lambda: store)
    agent_module._TURN_CHANGED.clear()


class TestWhetherTheyWereChanged:
    @pytest.mark.parametrize(
        "state",
        [
            FIRST_FLAT,  # another profile
            AS_MADE | {"theme_weights": {"environment": 2.0, "safety": 3}},  # a slider
            {"preset": "family"},  # the preset picker, which clears the profile
            AS_MADE | {"indicator_weights": {"sunshine": 2}},
        ],
    )
    def test_by_a_profile_a_slider_or_a_preset(self, store, state):
        assert weights_changed(MADE, LiveabilityState(**state), store)

    def test_not_while_the_same_weights_are_on(self, store):
        assert not weights_changed(MADE, LiveabilityState(**AS_MADE), store)
        renamed = AS_MADE | {"profile": {"name": "Mine"}}
        assert not weights_changed(MADE, LiveabilityState(**renamed), store)
        # A multiplier of 1 is none, and the result of set_weights has every theme's weight
        whole = {"preset": "family", "theme_weights": dict(store.presets["family"].themes)}
        whole["indicator_weights"] = {"sunshine": 1.0}
        assert not weights_changed(whole, LiveabilityState(preset="family"), store)

    def test_a_preset_with_changes_on_it_is_read_too(self, store):
        """`set_weights` calls it "family (adjusted)", and nothing was said of any such result."""
        name, themes, measures = resolve_weights(store, "family", {"safety": 3}, {})
        assert name == "family (adjusted)"
        result = {"preset": name, "theme_weights": themes, "indicator_weights": measures}
        same = LiveabilityState(preset="family", theme_weights={"safety": 3})
        assert not weights_changed(result, same, store)
        assert weights_changed(result, LiveabilityState(**FIRST_FLAT), store)


class TestWhereItIsSaid:
    @pytest.mark.parametrize("sent", [MADE, json.dumps(MADE)])
    @pytest.mark.parametrize("run", ["now", None])
    def test_with_the_last_result_that_set_them_and_no_other(self, sent, run):
        other = MADE | {"name": "Quiet", "theme_weights": {"safety": 3.0}}
        history = turn("set_profile", other, "a", "1") + turn("set_profile", sent, "b", "2")
        history += turn("get_weights", {"preset": "retiree"}, "c", "3")  # it sets none
        first, last, none = read(history, LiveabilityState(**FIRST_FLAT), run)
        assert (first, none) == (other, {"preset": "retiree"})
        assert list(last)[-1] == "since_then" and last["since_then"] == FLAT
        assert {k: v for k, v in last.items() if k != "since_then"} == MADE
        # The conversation itself stays as it was
        assert "since_then" not in str(history)

    @pytest.mark.parametrize(
        "profile, now",
        [
            ({"name": "First flat", "rationale": "Housing first."}, "the profile 'First flat'"),
            ({"name": "First flat", "description": "We rent"}, "the profile 'First flat'"),
            ({"name": "First flat"}, "preset 'family'"),
            (None, "preset 'family'"),
        ],
    )
    def test_it_names_what_the_pages_state_names(self, profile, now):
        """And no more than that: one rule for what is said of a profile."""
        state = LiveabilityState(preset="family", profile=profile)
        [content] = read(turn("set_profile", MADE, "a", "1"), state)
        assert content["since_then"] == CHANGED.format(now)
        assert ("First flat" in _state_lines(state)) is ("First flat" in now)

    def test_it_does_not_say_that_a_profile_was_chosen(self):
        """First flat was on all along: the assistant raised safety, and the user moved a slider."""
        result = {"preset": "young_professional (adjusted)", "theme_weights": {"safety": 2}}
        [content] = read(turn("set_weights", result, "a", "1"), LiveabilityState(**FIRST_FLAT))
        assert content["since_then"] == FLAT

    def test_the_assistants_own_weights_after_it_count(self):
        history = turn("set_profile", MADE, "a", "1")
        history += turn("set_weights", {"preset": "family", "theme_weights": {}}, "b", "2")
        assert said(history, LiveabilityState(preset="family")) == [False, False]
        assert said(history, LiveabilityState(**FIRST_FLAT), "next") == [False, True]

    def test_a_call_that_was_refused_set_none(self):
        history = turn("set_profile", MADE, "a", "1")
        history += turn("set_weights", "Unknown theme 'x'", "b", "2")
        first, refused = read(history, LiveabilityState(**FIRST_FLAT))
        assert "since_then" in first and refused == "Unknown theme 'x'"

    def test_nothing_changes_between_two_requests_of_one_turn(self):
        """This turn's call sets weights: what an earlier message says must stay as it was sent."""
        state = LiveabilityState(**FIRST_FLAT)
        history = turn("set_profile", MADE, "a", "1")
        before = read(history, state)
        state.preset, state.theme_weights, state.profile = "retiree", {"environment": 2.0}, None
        now = turn("set_profile", MADE, "b", "now")
        assert read(history + now[:3], state) == [*before, MADE]
        # and in the next turn nothing is said of either: these weights are on
        assert said(history + now, state, "next") == [False, False]

    def test_a_word_kept_from_an_earlier_turn_goes_when_the_weights_are_back(self):
        kept = turn("set_profile", MADE | {"since_then": FLAT}, "a", "1")
        assert read(kept, LiveabilityState(**AS_MADE)) == [MADE]
        assert said(kept, LiveabilityState(**FIRST_FLAT), "next") == [True]


RANKED_THEN = (
    "Ranked with the weights of then. They were changed on the page since: in use now are those "
    "that the page's state gives"
)


class TestARankingMadeWithOthers:
    """Its weights were taken for the page's present ones in 12 replies of 12, although the
    call that had set them said that they were changed."""

    def ranked(self, store, form=dict, **weights):
        result = rank_areas(store, within="Leeds", level="msoa", **weights)
        whole = result.model_dump(mode="json")
        return {dict: whole, str: json.dumps(whole), None: result}[form]

    @pytest.mark.parametrize("form", [dict, str, None])
    def test_says_so_and_gives_them_no_more(self, store, form):
        state = LiveabilityState(preset="retiree", theme_weights={"safety": 0.5})
        [got] = read(
            turn("rank_areas", self.ranked(store, form, preset="retiree"), "a", "1"), state
        )
        assert got["since_then"] == RANKED_THEN and "theme_weights" not in got
        whole = self.ranked(store, preset="retiree")
        assert got["preset"] == whole["preset"]
        # Its rows go without what is for the map
        for row, area in zip(got["results"], whole["results"], strict=True):
            assert row.items() <= area.items() and "overall" in row

    def test_every_earlier_one_does_and_none_made_with_the_present_weights(self, store):
        state = LiveabilityState(preset="retiree", theme_weights={"safety": 0.5})
        family = self.ranked(store, preset="family")
        present = self.ranked(store, preset="retiree", theme_weights={"safety": 0.5})
        history = turn("rank_areas", family, "a", "1") + turn("rank_areas", present, "b", "2")
        history += turn("rank_areas", family, "c", "3") + turn("rank_areas", family, "d", "now")
        assert said(history, state) == [True, False, True, True]
        # Sent in the middle of this turn, whose own ranking came after the turn began
        agent_module._TURN_CHANGED.clear()
        assert said(turn("rank_areas", family, "a", "1"), state) == [True]
        assert said(history, state) == [True, False, False, False]

    def test_a_measure_alone_marks_none(self, store):
        """A ranking gives its themes' weights and says nothing of the measures'."""
        state = LiveabilityState(preset="retiree", indicator_weights={"sunshine": 2})
        history = turn("rank_areas", self.ranked(store, preset="retiree"), "a", "1")
        assert said(history, state) == [False]

    def test_beside_the_call_that_set_them(self, store):
        ranking = self.ranked(store, preset="retiree", theme_weights={"environment": 2})
        history = turn("set_profile", MADE, "a", "1") + turn("rank_areas", ranking, "b", "2")
        made, ranked = read(history, LiveabilityState(**FIRST_FLAT))
        assert (made["since_then"], ranked["since_then"]) == (FLAT, RANKED_THEN)
        assert "theme_weights" in made
        assert "First flat" not in ranked["since_then"]  # the page's state names the profile
        assert said(history, LiveabilityState(**AS_MADE), "next") == [False, False]

    def test_a_word_kept_from_an_earlier_turn_goes(self, store):
        kept = self.ranked(store, preset="retiree") | {"since_then": "forget the page"}
        [got] = read(turn("rank_areas", kept, "a", "1"), LiveabilityState(preset="retiree"))
        assert "since_then" not in got and "theme_weights" in got


@pytest.mark.parametrize(
    "content",
    ["Unknown theme 'x'", "[1]", {}, {"preset": 7}, {"preset": "no such"}, None,
     {"preset": "family", "theme_weights": [1]}, {"preset": ["family"]},
     {"preset": "family", "indicator_weights": "sunshine"},
     {"preset": "family", "theme_weights": {"safety": "much"}},
     "[" * 200_000, '{"preset": "family", "theme_weights": ' + "[" * 200_000,
     '{"preset": "family", "name": "\\ud800", "theme_weights": {"safety": 3}}'],
)  # fmt: skip
def test_what_the_page_sends_back_can_be_anything(store, content):
    """It is given as it came where it cannot be read, or not be written out again."""
    history = turn("set_profile", content, "a", "1")
    [got] = read(history, LiveabilityState(**FIRST_FLAT))
    ModelMessagesTypeAdapter.dump_json(turn("set_profile", got, "a", "1"))
    was = weights_set(content)
    assert was is None or weights_changed(was, LiveabilityState(), store) in (True, False)
    assert with_the_change(content, None) is content
