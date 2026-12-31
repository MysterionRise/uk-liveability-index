"""How much work an earlier ranking is: one that has more of anything than rank_areas gives is no
ranking of ours and is given as it came, and the place that a list is around is looked up again
for the last rankings."""

import json
from types import SimpleNamespace

import pytest
from pydantic_ai import RunUsage
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.ui import StateDeps
from pydantic_core import to_json

from lix_api.agent import agent as assistant
from lix_api.agent import brief, limits
from lix_api.agent.state import LiveabilityState
from lix_api.services import ranking
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

LONG = "n" * 5_000


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


@pytest.fixture(autouse=True)
def _served(cities):
    set_store(cities)
    yield
    set_store(None)


@pytest.fixture(scope="module")
def around_headingley(cities) -> dict:
    """A list around a place, as the page has it."""
    return ranking.rank_areas(
        cities, within="Headingley", radius_km=3, level="msoa", limit=2,
        conditions=[{"measure": "rainfall"}],
    ).model_dump(mode="json")  # fmt: skip


@pytest.fixture
def looked_up(monkeypatch):
    """The places that were looked up again."""
    asked = []

    def itself(store, name, *point_and_measures):
        asked.append(name)

    monkeypatch.setattr(brief, "the_place_itself", itself)
    return asked


class TestThePlaceItself:
    def test_it_is_looked_up_for_the_last_rankings(self, around_headingley, looked_up):
        lists = [json.dumps(around_headingley | {"place": f"Place {i}"}) for i in range(12)]
        # Each with the same call id, which is the page's to give
        parts = [ToolReturnPart("rank_areas", text, "one") for text in lists]
        ctx = SimpleNamespace(
            deps=StateDeps(LiveabilityState()), run_id=None, usage=RunUsage(), messages=[]
        )
        read = assistant.as_the_model_reads_it(ctx, [ModelRequest(parts=[p]) for p in parts])
        assert looked_up == ["Place 9", "Place 10", "Place 11"]
        assert all("bbox" not in m.parts[0].content for m in read)  # each in its short form

    def test_it_is_not_looked_up_to_count_a_conversation(self, around_headingley, looked_up):
        text, messages = json.dumps(around_headingley), []
        for i in range(5):
            call = {"id": str(i), "function": {"name": "rank_areas", "arguments": "{}"}}
            messages.append({"role": "assistant", "toolCalls": [call]})
            messages.append({"role": "tool", "toolCallId": str(i), "content": text})
        counted = limits.conversation_chars({"state": {}, "messages": messages})
        assert 0 < counted < 5 * len(text)
        assert looked_up == []


def longer(r: dict) -> dict[str, dict]:
    """Rankings with more of one thing than a call gives, each by what it has more of."""
    row, shown = r["results"][0], r["shown"][0]
    missed = {"code": "E1", "name": "A", "local_authority": "B"}
    miss = {"measure": shown["measure"], "value": 1.0}
    return {
        "areas listed": {"results": [row] * 21},
        "measures shown": {"shown": [shown] * 25},
        "filters": {"filters": r["filters"] * 25},
        "near misses": {"near_misses": [missed | {"misses": [miss]}] * 4},
        "misses": {"near_misses": [missed | {"misses": [miss] * 25}]},
        "an area's name": {"results": [row | {"name": LONG}]},
        "a measure's label": {"shown": [shown | {"label": LONG}]},
        "the order's label": {"sort_label": LONG},
    }


# By name, for each to be a test of its own
MORE_OF = [
    "areas listed", "measures shown", "filters", "near misses", "misses", "an area's name",
    "a measure's label", "the order's label",
]  # fmt: skip


@pytest.mark.parametrize("what", MORE_OF)
def test_a_ranking_with_more_than_a_call_gives_is_given_as_it_came(cities, around_headingley, what):
    assert [*longer(around_headingley)] == MORE_OF
    ours = json.dumps(around_headingley)
    text = json.dumps(around_headingley | longer(around_headingley)[what])
    assert brief.as_read("rank_areas", ours, cities) != ours
    assert brief.as_read("rank_areas", text, cities) is text


def test_a_ranking_with_all_that_a_call_can_ask_for_is_read_in_short(cities):
    asked = ["sunshine", "rainfall", "hilliness", "coast_distance", "gp_distance", "no2"]
    more = ["house_price", "elevation", "students_share", "private_rent", "wet_days", "no_car"]
    whole = ranking.rank_areas(
        cities, level="msoa", limit=20, sort_by="indicator:station_distance",
        conditions=[{"measure": m, "at_least": 0} for m in [*asked, "theme:safety", "urban"]],
        also_show=[*more, "light_pollution", "degree_share"],
    )  # fmt: skip
    text = whole.model_dump_json()
    assert len(to_json(brief.as_read("rank_areas", text, cities))) < len(text)
