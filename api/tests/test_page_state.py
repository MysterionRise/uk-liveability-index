"""The state the page sends with each question: what the assistant keeps of it, and what
its tools and its instructions make of it (lix_api.agent.state)."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def limits(monkeypatch):
    """No question has been asked yet: the API's own limiter counts for the whole test run."""
    from lix_api import main
    from lix_api.agent.limits import Limits

    monkeypatch.setattr(main, "limits", Limits.from_env())


@pytest.fixture
def client(store):
    from lix_api.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def area(store) -> str:
    return next(iter(store.lsoa_index))


def _state(**fields):
    from lix_api.agent.state import LiveabilityState

    return LiveabilityState.model_validate(fields)


def _ask(client, state, question="What are the best areas in Leeds?", before=()):
    """A question put to /agent as the page puts it, after the messages ``before`` it."""
    body = {
        "threadId": "t", "runId": "r", "state": state,
        "messages": [*before, {"id": "u1", "role": "user", "content": question}],
        "tools": [], "context": [], "forwardedProps": {},
    }  # fmt: skip
    # As JSON.stringify does, half a character goes as an escape
    headers = {"accept": "text/event-stream", "content-type": "application/json"}
    return client.post("/agent", content=json.dumps(body), headers=headers)


def _run(client, state, *calls, **asked):
    """The same with a model that makes ``calls`` and then answers: the response, the
    reply's events, and what each request to the model showed it."""
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from lix_api.agent.agent import agent

    left, seen = list(calls), []

    async def stream(messages, info):
        read = [part.content for part in messages[-1].parts]
        seen.append({"instructions": info.instructions or "", "read": read})
        if left:
            name, args = left.pop(0)
            yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=name)}
        else:
            yield "Done."

    with agent.override(model=FunctionModel(stream_function=stream)):
        response = _ask(client, state, **asked)
    lines = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
    return response, [json.loads(line) for line in lines], seen


def _snapshots(events) -> list[dict]:
    return [e["snapshot"] for e in events if e["type"] == "STATE_SNAPSHOT"]


RANK = ("rank_areas", {"within": "Leeds"})
MARK = "zz_marker"

# One value each that no data pack has, in every field that takes one from a list
UNKNOWN = {
    "theme": {"theme_weights": {MARK: 3, "safety": 2}},
    "indicator": {"indicator_weights": {MARK: 2, "sunshine": 2}},
    "context measure": {"indicator_weights": {"radon_potential": 2, "sunshine": 2}},
    "preset": {"preset": MARK, "theme_weights": {"safety": 2}},
    "layer": {"map": {"layer": f"theme:{MARK}"}},
    "area": {"map": {"selected": MARK}},
    "shortlisted area": {"shortlist": [{"code": "E01999999", "name": MARK}]},
}


@pytest.mark.parametrize("fields", UNKNOWN.values(), ids=UNKNOWN)
def test_a_question_is_answered_whatever_the_page_has_that_the_pack_does_not(client, fields):
    response, events, seen = _run(client, fields, RANK)
    assert response.status_code == 200
    # The ranking worked: only a tool's result carries a snapshot, never its refusal
    assert len(seen) == 2 and _snapshots(events)
    if "shortlist" not in fields:  # the user's own list, which another pack may know
        assert MARK not in json.dumps(_snapshots(events))
    for request in seen:
        assert MARK not in request["instructions"]
        assert MARK not in str(request["read"])


def test_what_the_pack_knows_is_kept(store, area):
    given = {
        "preset": "family",
        "locale": "cy",
        "theme_weights": {"safety": 2, "climate": 0},
        "indicator_weights": {"sunshine": 2.5},
        "profile": {"name": "Teulu · Haul 🌞", "description": "dau o blant", "rationale": "Haul.",
                    "conditions": [{"measure": "indicator:private_rent", "at_most": 900,
                                    "at_least": None}]},
        "compare_within": "nation",
        "mode": "analyst",
        "map": {"bbox": [-1.6, 53.7, -1.4, 53.9], "layer": "indicator:radon_potential",
                "highlighted": [area, "E08000035"], "selected": area},
        "shortlist": [{"code": "E08000035", "name": "Leeds", "note": "near work",
                       "centre": {"lat": 53.8, "lon": -1.5}}],
    }  # fmt: skip
    kept = _state(**given).model_dump(mode="json")
    for name, value in given.items():
        if name == "map":
            assert {k: kept["map"][k] for k in value} == value
        else:
            assert kept[name] == value, name


def test_a_weight_is_a_number_on_the_sliders():
    state = _state(
        theme_weights={"safety": 9, "health": -1, "climate": 10**400, "housing": "3",
                       "transport": None, "education": True, "amenities": {"a": 1}},
        indicator_weights={"sunshine": float("nan"), "no2": float("inf"), "pm25": 1.5},
    )  # fmt: skip
    assert state.theme_weights == {"safety": 3, "health": 0, "climate": 3}
    assert state.indicator_weights == {"pm25": 1.5}


WRONG = [None, 7, "text", [1, "a"], {"a": 1}, [[]], [{"code": 5}], {"name": 5}]


@pytest.mark.parametrize("wrong", WRONG, ids=repr)
def test_a_field_of_the_wrong_shape_takes_its_default(store, wrong):
    from lix_api.agent.state import LiveabilityState, MapView

    default = LiveabilityState()
    for name in LiveabilityState.model_fields:
        assert getattr(_state(**{name: wrong}), name) == getattr(default, name), name
    for name in MapView.model_fields:
        assert getattr(_state(map={name: wrong}).map, name) == getattr(default.map, name), name


# The same cases, with the same answers, as web/lib/state.test.ts: the two sides must keep
# one text, or the page takes its own profile for a new one when it comes back
ONE_LINE = [
    ("a" * 41, "a" * 40),
    ("a" * 39 + "🌞", "a" * 39 + "🌞"),
    ("a" * 40 + "🌞", "a" * 40),
    ("a" * 39 + "\ud83c", "a" * 39),
    ("\udf1e sun", "sun"),
    ("one\ntwo\r\nthree\u2028four\u0085five\tsix", "one two three four five six"),
    ("a\u200bb\u202ec\ufeffd\x00e\x7ff\u00adg", "abcdefg"),
    ("  Haul  a  glaw  ", "Haul a glaw"),
    ("a" * 39 + " b", "a" * 39),
    ("Teulu · Gàidhlig – Éire’s", "Teulu · Gàidhlig – Éire’s"),
    ("\u200b \n", ""),
]


@pytest.mark.parametrize("text, kept", ONE_LINE, ids=range(len(ONE_LINE)))
def test_text_is_one_line_of_whole_characters(text, kept):
    profile = _state(profile={"name": text, "description": "x"}).profile
    assert (profile.name if profile else "") == kept
    if profile:
        assert _state(profile=profile).profile.name == kept


def test_a_name_cut_inside_a_character_does_not_end_the_chat(client):
    """Half an emoji goes over the wire as an escape, which the request's own reader
    refuses before the state is looked at."""
    profile = {"name": "a" * 39 + "\ud83c", "description": "sun", "rationale": ""}
    response, events, seen = _run(client, {"profile": profile}, RANK)
    assert response.status_code == 200 and len(seen) == 2
    assert _snapshots(events)[-1]["profile"]["name"] == "a" * 39


def test_a_whole_character_written_as_escapes_is_kept(client):
    # json.dumps writes every emoji as a pair of escapes; only a half is dropped
    _, _, seen = _run(client, {}, question="🌞 areas in Leeds \ud83c")
    assert seen[0]["read"] == ["🌞 areas in Leeds "]


def test_a_list_has_a_most_and_each_code_once(store):
    codes = [f"E0{n}" for n in range(1000, 1150)]
    good = [{"code": c, "name": c} for c in codes]
    odd = [{"code": "e01"}, {"code": "E01 1"}, {"code": "E" * 13}, {"code": ""}, {"code": ["E01"]}]
    state = _state(shortlist=[*odd, good[0], {**good[0], "name": "again"}, *good[1:]])
    assert [(i.code, i.name) for i in state.shortlist] == [(c, c) for c in codes[:100]]
    assert _state(map={"highlighted": ["e01", *codes]}).map.highlighted == codes[:100]
    assert len(_state(map={"pois": [_marker(name=c) for c in codes]}).map.pois) == 100


def _marker(**fields) -> dict:
    texts = {"category": "pub", "name": "The Oak", "source": "OpenStreetMap", "licence": "ODbL"}
    return {**texts, "distance_m": 12.5, "point": {"lat": 53.8, "lon": -1.5}, "detail": {}} | fields


def test_the_text_of_a_marker_is_one_line_of_a_set_length(store):
    long = "a\nb" + "x" * 100_000
    cut = "a b" + "x" * 252
    detail = {"cuisine": long, long: "pizza", "well_run": True, "rating": 5, "tags": {"a": long}}
    full = _marker(category=long, name=long, source=long, licence=long, detail=detail)
    (marker,) = _state(map={"pois": [full]}).map.pois
    for text in (marker.category, marker.name, marker.source, marker.licence):
        assert text == cut
    assert marker.detail == {"cuisine": cut, cut: "pizza", "well_run": True, "rating": 5}
    many = _marker(detail={f"k{i}": 1 for i in range(5_000)})
    assert len(_state(map={"pois": [many]}).map.pois[0].detail) == 40
    # A real one, as the pack has it, stays as it is
    real = _marker(name=None, detail={"opening_hours": "Mo-Su 12:00-23:00", "rating": 4.5})
    assert _state(map={"pois": [real]}).map.pois[0].model_dump() == real


def test_what_a_tool_sets_follows_the_same_rules(store, area):
    state = _state()
    state.map.highlighted = [area] + [MARK]
    state.map.layer = "theme:" + MARK
    state.map.bbox = (0, 0, float("nan"), 1)
    state.theme_weights = {"safety": 9, MARK: 1}
    state.shortlist = [{"code": "LS6", "name": "a\nb"}, {"code": "LS6", "name": "again"}]
    state.shortlist[0].note = "x" * 5_000
    assert state.map == _state(map={"highlighted": [area]}).map
    assert state.theme_weights == {"safety": 3}
    assert [(i.code, i.name, len(i.note)) for i in state.shortlist] == [("LS6", "a b", 200)]


def test_the_state_has_an_upper_size(store, area):
    from lix_api.agent.agent import _state_lines

    long, many = "x" * 100_000, {f"k{i}": 1 for i in range(5_000)}
    full = {
        "preset": long,
        "theme_weights": {long: 1} | many | dict.fromkeys(store.themes, 2),
        "indicator_weights": many | {i.id: 2 for i in store.scored},
        "profile": {"name": long, "description": long, "rationale": long},
        "map": {"layer": long, "selected": long, "highlighted": [area] * 5_000 + [long]},
        "shortlist": [{"code": c, "name": long, "note": long} for c in store.lsoa_index],
    }  # fmt: skip
    state = _state(**full)
    assert len(state.theme_weights) == len(store.themes)
    assert len(state.indicator_weights) == len(store.scored)
    assert len(state.model_dump_json()) < 60_000
    assert len(_state_lines(state)) < 10_000


def test_a_state_of_the_wrong_shape_is_an_empty_one(client, monkeypatch):
    from lix_api.agent.limits import MAX_USER_MESSAGE_CHARS

    monkeypatch.setenv("LIX_MODEL", "test")
    for state in ({}, ["x"], "x", 5):
        reply = _ask(client, state, question="x" * (MAX_USER_MESSAGE_CHARS + 1))
        assert reply.status_code == 200 and f"{MAX_USER_MESSAGE_CHARS:,}" in reply.text, state


@pytest.mark.parametrize("deep", [250, 5_000])
def test_a_request_the_reader_cannot_follow_is_answered_as_malformed(client, deep):
    body = (
        '{"threadId":"t","runId":"r","state":{"map":%s},"messages":[{"id":"u1","role":"user",'
        '"content":"hi"}],"tools":[],"context":[],"forwardedProps":{}}' % ("[" * deep + "]" * deep)
    )
    headers = {"content-type": "application/json"}
    assert client.post("/agent", content=body, headers=headers).status_code == 422


def _kinds() -> list[dict]:
    """A message of every kind there is, the library's kinds of activity included."""
    from pydantic_ai.ui.ag_ui import _utils

    text = "an earlier question " * 100
    said = {"content": text, "messages": [{"id": "m0", "role": "user", "content": text}]}
    activities = {v for k, v in vars(_utils).items() if k.endswith("_ACTIVITY_TYPE")}
    assert activities
    return [{"role": role, "content": text} for role in ("user", "assistant", "reasoning")] + [
        {"role": "activity", "activityType": kind, "content": said}
        for kind in sorted({"progress"} | activities)
    ]


def test_a_conversation_is_measured_as_the_model_reads_it(client):
    from pydantic_ai.models.function import FunctionModel

    from lix_api.agent.agent import agent
    from lix_api.agent.limits import conversation_chars, user_turns

    read = []

    async def stream(messages, info):
        read.append([part for m in messages for part in m.parts])
        yield "Done."

    for kind in _kinds():
        before = {"id": "m1", **kind}
        with agent.override(model=FunctionModel(stream_function=stream)):
            assert _ask(client, {}, question="hi", before=[before]).status_code == 200
        body = {"messages": [before, {"role": "user", "content": "hi"}]}
        assert user_turns(body) == sum(p.part_kind == "user-prompt" for p in read[-1]), kind
        texts = [p.content for p in read[-1] if isinstance(getattr(p, "content", None), str)]
        assert conversation_chars(body) >= sum(map(len, texts)), kind


# --- the instructions ---------------------------------------------------------------------


def test_the_instructions_name_a_shortlisted_area_as_the_pack_does(store, area):
    from lix_api.agent.agent import _state_lines

    text = _state_lines(
        _state(
            map={"selected": area},
            shortlist=[{"code": area, "name": MARK, "note": MARK}, {"code": "LS6", "name": MARK}],
        )
    )
    assert f"Shortlist: Headingley, Leeds ({area}), LS6\n" in text
    assert f"Small area open on the page: {area}, in the neighbourhood Headingley (E0" in text
    assert MARK not in text


def test_the_instructions_name_a_shortlisted_postcode_as_the_page_does(store):
    from lix_api.agent.agent import _state_lines

    state = _state()
    for saved in ("LS6 3HN", "LS7 4", "LS6", "Leeds"):
        _call("add_to_shortlist", state, area=saved)
    code = {i.name: i.code for i in state.shortlist}
    line = (
        f"Shortlist: LS6 3HN ({code['LS6 3HN']}), LS7 4 ({code['LS7 4']}), LS6, Leeds (E08000035)\n"
    )
    assert line in _state_lines(state)
    # A list saved before v0.7.4 has a sector without its space
    assert "Shortlist: LS7 4\n" in _state_lines(
        _state(shortlist=[{"code": "LS74", "name": "LS7 4"}])
    )


def test_a_profile_is_given_with_its_description():
    from lix_api.agent.agent import _state_lines

    described = {"name": "Sunny parent", "description": "two kids", "rationale": "Sun."}
    assert "Sunny parent" in _state_lines(_state(profile=described))
    text = _state_lines(_state(profile={"name": "Ann"}, theme_weights={"safety": 2}))
    assert "'safety': 2" in text
    assert "\n  the weights are a profile's, shared or saved without a description\n" in text


# --- the tools that write the state ---------------------------------------------------------


def _call(tool: str, state, **args):
    from pydantic_ai.ui import StateDeps

    from lix_api.agent import agent

    return getattr(agent, tool)(SimpleNamespace(deps=StateDeps(state)), **args)


def test_the_map_is_coloured_by_a_layer_there_is(store):
    from pydantic_ai import ModelRetry

    state = _state()
    _call("show_on_map", state, layer="theme:schools")
    assert state.map.layer == "theme:education"
    _call("show_on_map", state, layer="indicator:radon_potential")
    assert state.map.layer == "indicator:radon_potential"
    before = state.model_dump()
    for layer in (f"theme:{MARK}", MARK, "indicator:"):
        with pytest.raises(ModelRetry, match="layer"):
            _call("show_on_map", state, area="Leeds", layer=layer)
        assert state.model_dump() == before


def test_a_note_on_the_shortlist_is_one_line(store):
    state = _state()
    _call("add_to_shortlist", state, area="Leeds", note="near\nwork " + "x" * 5_000)
    assert state.shortlist[0].note.startswith("near work x")
    assert len(state.shortlist[0].note) == 200


def test_a_full_shortlist_says_so(store):
    from pydantic_ai import ModelRetry

    state = _state(shortlist=[{"code": f"E0{n}", "name": "x"} for n in range(100)])
    with pytest.raises(ModelRetry, match="shortlist is full"):
        _call("add_to_shortlist", state, area="Leeds")
    assert len(state.shortlist) == 100


def test_a_refused_change_leaves_nothing_for_the_next_tool_to_send(client):
    """The names of a refused set_weights went out with the next tool's snapshot."""
    _, events, _ = _run(
        client,
        {"theme_weights": {"safety": 2}},
        ("set_weights", {"preset": "family", "theme_weights": {MARK: 3}}),
        ("show_on_map", {"layer": "theme:safety"}),
    )
    (last,) = _snapshots(events)
    assert last["theme_weights"] == {"safety": 2} and last["preset"] == "balanced"
    assert MARK not in json.dumps(last)
