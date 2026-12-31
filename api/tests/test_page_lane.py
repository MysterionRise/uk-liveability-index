"""The wider area that the page has open. A row of a ranking is a neighbourhood or a council, and
"Open" on it keeps the row's own code (#405): the assistant's answer must leave it open, and the
assistant has to know what "this one" is then."""

import json

import pytest
from fastapi.testclient import TestClient

from lix_api.agent.agent import _state_lines
from lix_api.agent.state import LiveabilityState, MapView
from lix_api.main import app


@pytest.fixture
def client(store):
    return TestClient(app)


def told(code: str) -> str:
    """The line about the open area, or nothing."""
    lines = _state_lines(LiveabilityState(map={"selected": code})).splitlines()
    return next((line for line in lines if " open on the page: " in line), "")


@pytest.mark.parametrize("code", ["E02000001", "W02000384", "E08000035", "E01000001"])
def test_any_area_with_a_card_can_be_open(store, code):
    assert MapView(selected=code).selected == code


NO_CARD = [
    "E02999999", "LS6", "e02000001", "E12000003", "E92000001", "E02000001 ", ["E02000001"], {}, 7
]  # fmt: skip


@pytest.mark.parametrize("code", NO_CARD)
def test_an_area_without_a_card_cannot(store, code):
    """A region and a nation have none, and the rest is not in the pack."""
    assert MapView(selected=code).selected is None


def test_the_assistant_is_told_which_neighbourhood_is_open(store):
    assert told("E02000001") == (
        "Neighbourhood open on the page: Headingley (E02000001), Leeds. "
        'The user opened it: "this one" and "here" are E02000001'
    )


def test_the_assistant_is_told_which_council_is_open(store):
    assert told("E08000035") == (
        "Council open on the page: Leeds (E08000035). "
        'The user opened it: "this one" and "here" are E08000035'
    )


def open_after(client, tool: str, **args) -> set[str]:
    """What is open on the page after an answer that made this call, with Headingley open."""
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from lix_api.agent.agent import agent

    async def stream(messages, info):
        if len(messages) == 1:
            yield {0: DeltaToolCall(name=tool, json_args=json.dumps(args), tool_call_id="c")}
        else:
            yield "Done."

    body = {
        "threadId": "t", "runId": "r", "tools": [], "context": [], "forwardedProps": {},
        "state": {"preset": "balanced", "map": {"selected": "E02000001"}},
        "messages": [{"id": "1", "role": "user", "content": "And now?"}],
    }  # fmt: skip
    with agent.override(model=FunctionModel(stream_function=stream)):
        text = client.post("/agent", json=body).text
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    states = [e["snapshot"] for e in events if e["type"] == "STATE_SNAPSHOT"]
    assert states, text
    return {s["map"]["selected"] for s in states}


def test_an_answer_leaves_the_neighbourhood_open(client):
    """The page's state is what a tool sends back: with the code dropped, the next ranking of any
    kind closed the card."""
    assert open_after(client, "rank_areas", within="Leeds") == {"E02000001"}


@pytest.mark.parametrize("tool", ["get_area_profile", "explain_score"])
def test_a_card_about_the_open_neighbourhood_does_not_open_a_part_of_it(client, store, tool):
    """The small area of a card is opened, but for the one of the area that is open already."""
    assert open_after(client, tool, area="E02000001") == {"E02000001"}
    [other] = open_after(client, tool, area="Chapel Allerton")
    assert other in store.lsoa_index and other.startswith("E0100000")
    [part] = open_after(client, tool, area="E01000002")
    assert part == "E01000002"
