"""The wider area that the page has open. A row of a ranking is a neighbourhood or a council, and
"Open" on it keeps the row's own code (#405): the assistant's answer must leave it open, and the
assistant has to know what "this one" is then."""

import json
import shutil
from collections import deque

import polars as pl
import pytest
from fastapi.testclient import TestClient

from lix_api.agent.agent import _state_lines
from lix_api.agent.state import LiveabilityState, MapView
from lix_api.main import app, limits
from lix_api.services.areas import area_profile
from lix_api.store import Store, set_store


@pytest.fixture
def client(store, monkeypatch):
    # These questions are not taken from the 20 a minute that the other files' tests share
    monkeypatch.setattr(limits, "recent", deque())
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


@pytest.mark.parametrize("place", ["osgb4000000074574457", "osm:24905097"])
def test_the_place_an_area_was_opened_for_is_kept(place):
    given = {"code": "E02002373", "place": place}
    assert MapView(selected_for=given).selected_for.model_dump() == given


@pytest.mark.parametrize(
    "given",
    [
        "osgb4000000074574457", 7, [], {}, {"code": "E02002373"},
        {"code": "E02002373", "place": None}, {"code": "E02002373", "place": "x" * 41},
        {"code": "E02002373", "place": "a place\nby name"}, {"code": {}, "place": "osm:1"},
        {"code": "e" * 400, "place": "osm:1"},
    ],
)  # fmt: skip
def test_what_is_no_place_is_dropped(given):
    """The page's state is text from anywhere, and a shared link can hold it."""
    assert MapView(selected="E01011435", selected_for=given).selected_for is None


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


def states_after(client, selected: str, *calls: tuple[str, dict]) -> list[dict]:
    """The page's state after each of these calls of one answer, with ``selected`` open."""
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from lix_api.agent.agent import agent

    async def stream(messages, info):
        done = len(messages) // 2
        if done < len(calls):
            tool, args = calls[done]
            yield {0: DeltaToolCall(name=tool, json_args=json.dumps(args), tool_call_id=f"c{done}")}
        else:
            yield "Done."

    body = {
        "threadId": "t", "runId": "r", "tools": [], "context": [], "forwardedProps": {},
        "state": {"preset": "balanced", "map": {"selected": selected}},
        "messages": [{"id": "1", "role": "user", "content": "And now?"}],
    }  # fmt: skip
    with agent.override(model=FunctionModel(stream_function=stream)):
        text = client.post("/agent", json=body).text
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    states = [e["snapshot"] for e in events if e["type"] == "STATE_SNAPSHOT"]
    assert len(states) >= len(calls), text
    return states


def open_after(client, tool: str, **args) -> set[str]:
    """What is open on the page after an answer that made this call, with Headingley open."""
    return {s["map"]["selected"] for s in states_after(client, "E02000001", (tool, args))}


def test_an_answer_leaves_the_neighbourhood_open(client):
    """The page's state is what a tool sends back: with the code dropped, the next ranking of any
    kind closed the card."""
    assert open_after(client, "rank_areas", within="Leeds") == {"E02000001"}


@pytest.mark.parametrize("tool", ["get_area_profile", "explain_score"])
def test_a_card_about_the_open_neighbourhood_does_not_open_a_part_of_it(client, store, tool):
    """The area of a card is opened, but for a part of the council that is open already."""
    assert open_after(client, tool, area="E02000001") == {"E02000001"}
    assert open_after(client, tool, area="Chapel Allerton") == {"E02000002"}
    [centre] = open_after(client, tool, area="Leeds")
    assert centre in store.lsoa_index
    [part] = open_after(client, tool, area="E01000002")
    assert part == "E01000002"


def saved_after(client, selected: str, asked: str, ref: str) -> list[tuple[str, str]]:
    """The Shortlist after a card of ``asked`` and "save this one", taken as ``ref``."""
    calls = ("get_area_profile", {"area": asked}), ("add_to_shortlist", {"area": ref})
    last = states_after(client, selected, *calls)[-1]
    return [(item["code"], item["name"]) for item in last["shortlist"]]


def test_a_search_names_the_neighbourhood_that_a_place_is_opened_as(client, store):
    """The page worked it out from the scores: a town searched before they had loaded was opened
    as one small area, and stayed so (#653)."""
    found = client.get("/api/v1/search", params={"q": "Headingley", "limit": 20}).json()
    places = [p for p in found if p["kind"] == "place"]
    assert places
    for p in places:
        assert p["neighbourhood"] == store.features["msoa21cd"][store.lsoa_index[p["lsoa21cd"]]]
    others = client.get("/api/v1/search", params={"q": "LS6 3HN"}).json()
    others += [p for p in found if p["kind"] != "place"]
    assert others and all(p["neighbourhood"] is None for p in others)


@pytest.mark.parametrize("code, name", [("E02000001", "Headingley"), ("E08000035", "Leeds")])
def test_what_is_open_is_what_the_assistant_saves(client, code, name):
    """With York open and a card of it, "save this one" saved York City Centre, a small area, and
    the open card's star still offered to save York."""
    assert saved_after(client, code, code, code) == [(code, name)]
    # Also where the card was asked for by name, and the model takes that name for it
    assert saved_after(client, code, name, code) == [(code, name)]
    assert saved_after(client, code, name, name) == [(code, name)]


def test_the_small_area_in_an_open_neighbourhood_is_saved_by_its_own_code(client, store):
    whole, elsewhere = "E02000001", "E01000001"
    part = area_profile(store, whole).centre_part.code
    assert [code for code, _ in saved_after(client, whole, whole, part)] == [part]
    # By the neighbourhood's it is the neighbourhood, whatever was open before its card (#256)
    for open_before in (whole, elsewhere):
        assert saved_after(client, open_before, whole, whole) == [(whole, "Headingley")]


def test_the_small_area_of_a_councils_card_is_saved_by_either_code(client, store):
    card = states_after(client, "E01000001", ("get_area_profile", {"area": "E08000035"}))[-1]
    part = card["map"]["selected"]
    assert part in store.lsoa_index
    for ref in (part, "E08000035"):
        assert [code for code, _ in saved_after(client, "E01000001", "E08000035", ref)] == [part]


def test_another_place_in_the_open_neighbourhood_is_not_that_neighbourhood(
    client, store, serve_dir, tmp_path
):
    """Heptonstall is in the neighbourhood of Hebden Bridge: with that one open and a card of
    each, "save it" for Heptonstall saved Hebden Bridge."""
    pack = tmp_path / "serve"
    shutil.copytree(serve_dir, pack)
    places = pl.read_parquet(pack / "places.parquet")
    village = places.head(1).with_columns(
        place_id=pl.lit("p99"), name=pl.lit("Heptonstall"), lsoa21cd=pl.lit("E01000002")
    )
    pl.concat([places, village]).write_parquet(pack / "places.parquet")
    set_store(Store(serve_dir=pack))
    try:
        # The place itself, as with nothing open: the neighbourhood that its card is of (#256)
        assert saved_after(client, "E02000001", "Heptonstall", "Heptonstall") == [
            ("E02000001", "Heptonstall")
        ]
        assert saved_after(client, "E02000001", "Heptonstall", "E02000001") == [
            ("E02000001", "Headingley")
        ]
    finally:
        set_store(store)
