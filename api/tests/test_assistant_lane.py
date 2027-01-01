"""The assistant and what surrounds it (v0.7.3): its caps and refusals (#339, #340)
and its weights (#337, #378)."""

import json
import logging
import re
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))  # for evals


@pytest.fixture
def client(store):
    from lix_api.main import app

    with TestClient(app) as c:
        yield c


# --- #339: what .env.example documents takes effect in Docker ---------------------------

# Settings of the template that the containers must not be given: the images set their own
LOCAL_ONLY = {"LIX_DATA_DIR"}
# Read by the pipeline service through its env_file
PIPELINE_KEYS = {"LOGAINM_API_KEY", "OCM_API_KEY"}
PER_QUESTION = {
    "LIX_REQUEST_LIMIT": "requests",
    "LIX_TOOL_CALL_LIMIT": "tool_calls",
    "LIX_TOKEN_LIMIT": "tokens",
    "LIX_COST_LIMIT": "cost",
    "LIX_MODEL_TIMEOUT": "request_seconds",
}


def _documented() -> dict[str, str]:
    """Each setting .env.example lists, commented out or not, with the value it shows."""
    lines = (ROOT / ".env.example").read_text().splitlines()
    found = (re.match(r"(?:# ?)?([A-Z][A-Z_]+)=(\S*)", line) for line in lines)
    return {m[1]: m[2] for m in found if m}


def _api_environment() -> dict[str, str]:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    return compose["services"]["api"]["environment"]


def test_every_documented_setting_reaches_the_docker_app():
    compose = (ROOT / "docker-compose.yml").read_text()
    passed = set(re.findall(r"\$\{([A-Z_]+)", compose))
    missing = set(_documented()) - passed - LOCAL_ONLY - PIPELINE_KEYS
    assert not missing, f"documented in .env.example and passed to no service: {sorted(missing)}"


def test_the_caps_given_to_the_container_are_the_codes_own_defaults(client, monkeypatch):
    for name in PER_QUESTION:
        monkeypatch.delenv(name, raising=False)
    shown = client.get("/health").json()["assistant"]["limits"]["per_question"]
    assert set(shown) == set(PER_QUESTION.values())
    environment = _api_environment()
    for name, key in PER_QUESTION.items():
        default = re.fullmatch(r"\$\{" + name + r":-(.*)\}", str(environment[name]))[1]
        # Every cap but the cost has a default; an unset cost must arrive empty, not as "0"
        assert (float(default) if default else None) == shown[key], name
        monkeypatch.setenv(name, default)  # what the container then reads
    assert client.get("/health").json()["assistant"]["limits"]["per_question"] == shown


def test_health_shows_the_per_question_caps_in_force(client, monkeypatch):
    monkeypatch.setenv("LIX_TOKEN_LIMIT", "99000")
    monkeypatch.setenv("LIX_COST_LIMIT", "0.05")
    shown = client.get("/health").json()["assistant"]["limits"]["per_question"]
    assert shown["tokens"] == 99_000 and shown["cost"] == 0.05


def _dry_run(folder: Path, target: str, dotenv: str) -> str:
    """The commands ``make target`` would run in a checkout with this .env."""
    shutil.copy(ROOT / "Makefile", folder)
    (folder / ".env").write_text(dotenv)
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/usr/local/bin"}
    run = subprocess.run(
        ["make", "-n", "-C", str(folder), target], env=env, capture_output=True, text=True
    )
    return run.stdout


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_a_build_reads_one_data_folder_throughout(tmp_path):
    """LIX_DATA_DIR in .env moved the downloads and left every later step on ./data."""
    steps = [line for line in _dry_run(tmp_path, "build-data", "LIX_DATA_DIR=/x\n").splitlines()
             if line.startswith("uv run")]  # fmt: skip
    assert len(steps) >= 6
    assert [s for s in steps if "--env-file" not in s] == []


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_make_up_looks_where_the_env_file_points_docker(tmp_path):
    """Compose read the port and the pack's folder from .env and the checks around it did
    not: the app came up on 3010 and was looked for on 3000."""
    commands = _dry_run(tmp_path, "up", 'LIX_PORT=3010\nLIX_SERVE_DIR="/x/serve"\n')
    assert "http://localhost:3010/health" in commands and "localhost:3000" not in commands
    assert "test -f /x/serve/manifest.json" in commands
    plain = _dry_run(tmp_path, "up", "# LIX_PORT=3010\n")
    assert "http://localhost:3000/health" in plain and "test -f data/serve/manifest.json" in plain


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
@pytest.mark.parametrize(
    "written",
    ['"{}"', "'{}'", "{}", "{}   # the big disk", "{} # see issue #326"],
    ids=["double", "single", "bare", "note", "two marks"],
)
def test_make_up_takes_a_folder_with_a_space(tmp_path, written):
    pack = tmp_path / "My R&D Disk (1)" / "serve"
    pack.mkdir(parents=True)
    (pack / "manifest.json").write_text('{\n  "schema_version": 1\n}\n')
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    _dry_run(checkout, "up", f"LIX_SERVE_DIR={written.format(pack)}\n")
    # For real: it stops at the pack's schema, before Docker, having found the pack
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text("#!/bin/sh\nexit 1\n")
    docker.chmod(0o755)
    env = {"PATH": f"{docker.parent}:/usr/bin:/bin:/usr/sbin"}
    run = subprocess.run(
        ["make", "-C", str(checkout), "up", "SCHEMA=6"], env=env, capture_output=True, text=True
    )
    assert run.returncode != 0
    assert "has serve schema 1, older than this release reads (6)" in run.stdout


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_make_up_says_how_to_fill_a_folder_of_your_own(tmp_path):
    """make data-download and make quickstart fill ./data/serve, whatever LIX_SERVE_DIR
    says: on their own they left the same message on the next make up."""
    own = _dry_run(tmp_path, "up", "LIX_SERVE_DIR=/x/serve\n")
    assert own.count("copy ./data/serve to /x/serve") == 2
    for plain in ("", "LIX_SERVE_DIR=./data/serve\n"):
        assert "copy ./data/serve" not in _dry_run(tmp_path, "up", plain)


BAD_CAPS = {
    "LIX_TOKEN_LIMIT": ("150k", "tokens", 150_000),
    "LIX_REQUEST_LIMIT": ("", "requests", 8),
    "LIX_TOOL_CALL_LIMIT": ("-1", "tool_calls", 12),
    "LIX_MODEL_TIMEOUT": ("60s", "request_seconds", 60),
    "LIX_COST_LIMIT": ("$0.25", "cost", 0.10),  # never off because of a typo
}


@pytest.mark.parametrize("name", BAD_CAPS)
def test_a_cap_that_is_no_number_leaves_the_app_up(client, monkeypatch, caplog, name):
    """Docker waits for /health before it starts the map: a typo in a cap must not stop it."""
    from lix_api.agent.limits import token_limit

    value, key, default = BAD_CAPS[name]
    monkeypatch.setenv(name, value)
    with caplog.at_level(logging.WARNING):
        reply = client.get("/health")
    assert reply.status_code == 200
    assert reply.json()["assistant"]["limits"]["per_question"][key] == default
    assert token_limit() == 150_000
    # An empty setting is an unset one, and says nothing
    assert (name in caplog.text) == bool(value)


def test_a_session_or_budget_that_is_no_number_does_not_stop_the_start(monkeypatch):
    from lix_api.agent.limits import Limits

    monkeypatch.setenv("LIX_MODEL", "anthropic:claude-haiku-5-5")  # a free model has no budget
    monkeypatch.setenv("LIX_SESSION_TURNS", "thirty")
    monkeypatch.setenv("LIX_RATE_PER_MINUTE", "")
    monkeypatch.setenv("LIX_DAILY_BUDGET", "two")
    made = Limits.from_env()
    assert (made.session_turns, made.rate_per_minute, made.daily_budget) == (30, 20, 1.0)


# --- #340: a refused question leaves a trace ---------------------------------------------


def _ask(client, text: str, turns: int = 1) -> list[dict]:
    """The AG-UI events of one question, the ``turns``-th of its conversation."""
    earlier = [{"id": f"u{i}", "role": "user", "content": "Hello"} for i in range(turns - 1)]
    body = {
        "threadId": "t", "runId": "r", "state": {"preset": "balanced"},
        "messages": [*earlier, {"id": "q", "role": "user", "content": text}],
        "tools": [], "context": [], "forwardedProps": {},
    }  # fmt: skip
    events = []
    with client.stream("POST", "/agent", json=body, headers={"accept": "text/event-stream"}) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    return events


SECRET = "somewhere quiet near Otley"
REFUSALS = [
    # reason, the limits it takes, the question, its turn, a figure the line must give
    ("budget", {"daily_budget": 1.0, "spent": 1.5}, SECRET, 1, "1.5000 of 1.00"),
    ("budget_short", {"daily_budget": 1.0, "spent": 0.93, "input_price": 5e-6},
     SECRET + " x" * 1_900, 1, "of 1.00"),
    ("budget_nearly", {"daily_budget": 1.0, "spent": 0.99, "input_price": 5e-6},
     SECRET, 1, "of 1.00"),
    ("rate", {"rate_per_minute": 0}, SECRET, 1, "limit is 0"),
    ("session_limit", {"session_turns": 3}, SECRET, 4, "question 4"),
    ("message_too_long", {}, SECRET + "x" * 4_000, 1, "4,026 characters"),
]  # fmt: skip


@pytest.mark.parametrize(
    "reason, settings, question, turn, figure", REFUSALS, ids=[r[0] for r in REFUSALS]
)
def test_a_refusal_is_logged_and_counted(
    client, monkeypatch, caplog, reason, settings, question, turn, figure
):
    from lix_api import main
    from lix_api.agent.limits import Limits

    limits = Limits(daily_budget=0)
    for name, value in settings.items():
        setattr(limits, name, value)
    monkeypatch.setattr(main, "limits", limits)
    assert client.get("/health").json()["assistant"]["limits"]["refused_today"] == {}
    with caplog.at_level(logging.INFO, logger="lix"):
        events = _ask(client, question, turn)
    assert events[-1]["type"] == "RUN_FINISHED"
    lines = [r.getMessage() for r in caplog.records if "Refused a question" in r.getMessage()]
    assert len(lines) == 1
    assert f"({reason})" in lines[0] and figure in lines[0]
    assert "Otley" not in caplog.text  # never the question
    assert client.get("/health").json()["assistant"]["limits"]["refused_today"] == {reason: 1}


def test_a_refused_profile_request_is_counted_too_and_a_new_day_starts_at_none():
    from lix_api.agent.limits import Limits

    day = ["2026-12-22"]
    limits = Limits(rate_per_minute=0, today=lambda: day[0])
    assert limits.admit(1) and limits.admit(1)
    assert limits.status()["refused_today"] == {"rate": 2}
    day[0] = "2026-12-23"
    assert limits.status()["refused_today"] == {}


# --- #337, #378: set_weights -------------------------------------------------------------


def _set_weights(state, **args):
    """The tool as a run calls it; the result the model gets, as a dictionary."""
    from pydantic_ai.ui import StateDeps

    from lix_api.agent.agent import set_weights

    return set_weights(SimpleNamespace(deps=StateDeps(state)), **args).return_value


def _sliders():
    from lix_api.agent.state import LiveabilityState, ProfileRef

    return LiveabilityState(
        preset="commuter",
        theme_weights={"safety": 2.5, "amenities": 0.25},
        indicator_weights={"sunshine": 2},
        profile=ProfileRef(name="Sunny commuter", rationale="Sun and trains."),
    )


REFUSED = [
    {"theme_weights": {"vibes": 2, "safety": 1}},
    {"indicator_weights": {"vibes": 2}},
    {"indicator_weights": {"radon_potential": 2}},  # a context measure: it has no weight
    {"theme_weights": {"safety": float("nan")}},
]


@pytest.mark.parametrize("preset", [None, "family"])
@pytest.mark.parametrize("args", REFUSED, ids=["theme", "indicator", "context", "not a number"])
def test_a_refused_call_changes_nothing_and_the_corrected_one_works(store, args, preset):
    from pydantic_ai import ModelRetry

    state = _sliders()
    before = state.model_dump()
    with pytest.raises(ModelRetry):
        _set_weights(state, preset=preset, **args)
    assert state.model_dump() == before
    result = _set_weights(state, preset=preset, theme_weights={"safety": 1})
    assert result["theme_weights"]["safety"] == 1 and state.theme_weights["safety"] == 1


def test_a_weight_past_the_sliders_is_taken_as_their_end_and_the_model_is_told(client):
    state = _sliders()
    result = _set_weights(
        state,
        theme_weights={"safety": 4, "transport": 1.5, "crime": 10, "climate": -1},
        indicator_weights={"broadband": 5},
    )
    assert state.theme_weights == {"safety": 3, "amenities": 0.25, "transport": 1.5, "climate": 0}
    assert state.indicator_weights == {"sunshine": 2, "gigabit_broadband": 3}
    assert result["theme_weights"]["safety"] == 3
    assert "0 to 3" in result["note"]
    assert "safety" in result["note"] and "gigabit_broadband" in result["note"]
    assert "transport" not in result["note"]
    # What the Area tab then asks for, with the weights the state holds
    area = client.get(
        "/api/v1/areas/LS6 3HN",
        params={
            "preset": state.preset,
            "theme_weights": json.dumps(state.theme_weights),
            "indicator_weights": json.dumps(state.indicator_weights),
        },
    )
    assert area.status_code == 200
    assert "note" not in _set_weights(state, theme_weights={"safety": 2})


def test_a_preset_replaces_the_profile_and_a_slider_leaves_it(store):
    """After "go back to balanced weights" the state said "balanced" under the profile's
    name and sentence, and the model was given both."""
    from lix_api.agent.agent import _state_lines

    state = _sliders()
    _set_weights(state, theme_weights={"safety": 3})
    assert state.profile is not None  # the profile, adjusted
    _set_weights(state, preset="balanced")
    assert state.profile is None
    assert (state.preset, state.theme_weights, state.indicator_weights) == ("balanced", {}, {})
    assert "Sunny commuter" not in _state_lines(state)


def test_a_changed_weight_is_given_with_what_it_was(store):
    """After "no, less than that" the assistant took its own right answer back: "safety was
    already at 3 before I changed anything", for the page said 3 and the result no more (#632)."""
    state = _sliders()
    assert _set_weights(state, theme_weights={"safety": 3})["changed"] == {
        "safety": "2.5 before this call, 3 now"
    }
    # Of one measure as well, which counts once where nobody has said how much
    result = _set_weights(state, theme_weights={"safety": 3}, indicator_weights={"broadband": 2})
    assert result["changed"] == {"gigabit_broadband": "1 before this call, 2 now"}
    assert "changed" not in _set_weights(state, theme_weights={"safety": 3})
    # A preset takes the place of all the sliders
    changed = _set_weights(state, preset="balanced")["changed"]
    assert changed["safety"] == "3 before this call, 1 now"
    assert changed["sunshine"] == "2 before this call, 1 now"


def test_which_of_two_places_is_cheaper_is_a_comparison(store):
    """ "Is it cheaper to rent in Manchester or in Salford?" was ranked in half of the runs. The
    case ``rent_between_two_councils`` asks the model."""
    from lix_api.agent.agent import agent

    text = agent._function_toolset.tools["compare_areas"].description
    assert "is A cheaper" in text and "never ranked" in text


def test_set_weights_lists_the_themes_and_their_range(store):
    from lix_api.agent.agent import agent

    schema = agent._function_toolset.tools["set_weights"].function_schema.json_schema
    text = schema["properties"]["theme_weights"]["description"]
    assert [t for t in store.themes if t not in text] == []
    assert "0 to 3" in text


@pytest.mark.parametrize(
    "key, theme",
    [("schools_childcare", "education"), ("Schools and childcare", "education"),
     ("health_services", "health"), ("amenities_nightlife", "amenities"),
     ("house_prices", "housing"), ("vibes", None), ("and", None), ("", None)],
)  # fmt: skip
def test_a_label_in_snake_case_is_still_the_label(store, key, theme):
    from lix_api.services.scoring import match_theme

    assert match_theme(store, key) == theme


# --- #336: what a model is given of an explanation ----------------------------------------

# One area in each nation of the committed demo pack, by the way a person would name it
NATIONS = {
    "E": "Headingley, Leeds",
    "W": "Cathays, Cardiff",
    "S": "Leith, Edinburgh",
    "N": "Ballyhackamore, Belfast",
    "I": "Ranelagh, Dublin",
}
MODEL_READS_AT_MOST = 12_000


@pytest.fixture(scope="module")
def demo_store():
    from lix_api.store import Store

    return Store(serve_dir=ROOT / "fixtures" / "demo" / "serve")


@pytest.fixture
def demo(demo_store):
    """The demo pack, whose explanations are as long as the full build's."""
    from lix_api.main import app
    from lix_api.store import set_store

    set_store(demo_store)
    with TestClient(app) as c:
        yield c


class Scripted:
    """A model that makes the calls it is given, one a request, then answers; it keeps
    what each request showed it and reports the tokens that would have been."""

    def __init__(self, *calls: tuple[str, dict]):
        from pydantic_ai.models.function import FunctionModel

        self.calls = list(calls)
        self.read: list[list[str]] = []  # per request: each tool result as the model reads it
        self.tokens = 0
        self.model = FunctionModel(self.reply, stream_function=self.stream)

    def _next(self, messages):
        from pydantic_ai.messages import ToolReturnPart

        from lix_api.agent.limits import CHARS_PER_TOKEN, PREFIX_TOKENS

        shown = [p.model_response_str() for m in messages for p in m.parts
                 if isinstance(p, ToolReturnPart)]  # fmt: skip
        self.read.append(shown)
        used = round(PREFIX_TOKENS + sum(map(len, shown)) / CHARS_PER_TOKEN)
        self.tokens += used
        return (self.calls.pop(0) if self.calls else None), used

    def reply(self, messages, info):
        from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
        from pydantic_ai.usage import RequestUsage

        call, used = self._next(messages)
        part = ToolCallPart(*call) if call else TextPart("Done.")
        return ModelResponse(parts=[part], usage=RequestUsage(input_tokens=used))

    async def stream(self, messages, info):
        from pydantic_ai.models.function import DeltaToolCall

        call, _ = self._next(messages)
        if call:
            yield {0: DeltaToolCall(name=call[0], json_args=json.dumps(call[1]))}
        else:
            yield "Done."


@pytest.mark.parametrize("nation", NATIONS)
def test_the_page_gets_the_whole_explanation_and_the_model_a_short_one(demo, nation):
    """The same result in full to the browser, in brief to the model: in the turn that
    asked for it, and in the next, when the page sends its own copy back as text."""
    from lix_api.agent.agent import agent

    model = Scripted(("explain_score", {"area": NATIONS[nation]}))
    with agent.override(model=model.model):
        events = _ask(demo, "Why does it score so well?")
    page = next(e for e in events if e["type"] == "TOOL_CALL_RESULT")
    full = json.loads(page["content"])
    rows = [v for c in full["contributions"] for v in c["indicators"]]
    assert len(page["content"]) > 50_000 and len(rows) > 100
    assert full["sources"] and full["caveats"] and any(v["caveats"] for v in rows)

    [_, [read]] = model.read
    assert len(read) < MODEL_READS_AT_MOST
    brief = json.loads(read)
    assert (brief["name"], brief["overall"]) == (full["name"], full["overall"])
    assert len(brief["contributions"]) == len(full["contributions"]) == 9
    given = {v["id"]: v for c in brief["contributions"] for v in c["indicators"]}
    assert {v["id"] for v in rows if v["role"] == "scored"} <= set(given)
    for v in rows:
        if v["id"] in given and v["quality"] not in ("ok", "not_available", "missing"):
            assert given[v["id"]]["caveats"] == v["caveats"]  # an estimate still says so
    assert "with a theme" in brief["note"]

    call = next(e for e in events if e["type"] == "TOOL_CALL_START")
    again = Scripted()
    body = {
        "threadId": "t", "runId": "r2", "state": {"preset": "balanced"},
        "messages": [
            {"id": "u1", "role": "user", "content": "Why does it score so well?"},
            {"id": "a1", "role": "assistant", "content": "", "toolCalls": [
                {"id": call["toolCallId"], "type": "function",
                 "function": {"name": "explain_score", "arguments": "{}"}}]},
            {"id": "t1", "role": "tool", "content": page["content"],
             "toolCallId": call["toolCallId"]},
            {"id": "r1", "role": "assistant", "content": "Done."},
            {"id": "u2", "role": "user", "content": "And the safest?"},
        ],
        "tools": [], "context": [], "forwardedProps": {},
    }  # fmt: skip
    with agent.override(model=again.model):
        demo.post("/agent", json=body, headers={"accept": "text/event-stream"})
    assert again.read == [[read]]


def test_one_themes_explanation_is_whole_in_its_turn_and_brief_afterwards(demo):
    from pydantic_ai.ui import StateDeps

    from lix_api.agent.agent import agent
    from lix_api.agent.state import LiveabilityState

    deps = StateDeps(LiveabilityState())
    asked = Scripted(("explain_score", {"area": "Headingley, Leeds", "theme": "environment"}))
    first = agent.run_sync("Why is the air so clean?", model=asked.model, deps=deps)
    whole = json.loads(asked.read[1][0])
    assert whole["sources"] and whole["caveats"]
    later = Scripted()
    agent.run_sync("Thanks", model=later.model, deps=deps, message_history=first.all_messages())
    assert len(later.read[0][0]) < 3_000 and "sources" not in json.loads(later.read[0][0])


def test_a_question_of_two_steps_after_a_why_stays_under_the_token_limit(demo):
    """ "Why does Headingley score so well?" put 41,000 tokens into every later request,
    and the next question that took two steps ended on the run's 150,000."""
    from pydantic_ai.ui import StateDeps

    from lix_api.agent.agent import agent
    from lix_api.agent.runlog import usage_limits
    from lix_api.agent.state import LiveabilityState

    deps = StateDeps(LiveabilityState())
    place = {"area": "Headingley, Leeds"}
    why = Scripted(("get_area_profile", place), ("explain_score", place))
    first = agent.run_sync("Why does Headingley in Leeds score so well?", model=why.model,
                           deps=deps, usage_limits=usage_limits())  # fmt: skip
    safest = Scripted(
        ("rank_areas", {"within": "Leeds", "sort_by": "theme:safety"}),
        ("get_area_profile", {"area": "Chapel Allerton, Leeds"}),
    )
    agent.run_sync(
        "Which neighbourhood in Leeds is the safest? Tell me about it.",
        model=safest.model, deps=deps, message_history=first.all_messages(),
        usage_limits=usage_limits(),
    )  # fmt: skip
    assert len(safest.read) == 3 and safest.tokens < 60_000


def test_the_budget_counts_an_explanation_as_the_model_reads_it(demo):
    """The estimate made before a run still weighed the page's 87,000 characters: after one
    "why" a $1 budget refused the next question of a new conversation as "too long"."""
    from lix_api.agent.agent import agent
    from lix_api.agent.limits import Limits, conversation_chars

    model = Scripted(("explain_score", {"area": "Headingley, Leeds"}))
    with agent.override(model=model.model):
        events = _ask(demo, "Why does it score so well?")
    page = next(e for e in events if e["type"] == "TOOL_CALL_RESULT")["content"]

    def body(tool: str) -> dict:
        call = {"id": "c", "type": "function", "function": {"name": tool, "arguments": "{}"}}
        return {"messages": [
            {"role": "user", "content": "Why?"},
            {"role": "assistant", "content": "", "toolCalls": [call]},
            {"role": "tool", "content": page, "toolCallId": "c"},
            {"role": "user", "content": "And the safest?"},
        ]}  # fmt: skip

    asked = len("Why?") + len("And the safest?")
    [_, [read]] = model.read
    assert conversation_chars(body("explain_score")) == asked + len(read)
    # No other tool's result is shortened, whatever it holds
    assert conversation_chars(body("search_place")) == asked + len(page)
    limits = Limits(session_turns=30, rate_per_minute=20, daily_budget=1.0)
    assert limits.admit(2, "en", input_chars=conversation_chars(body("explain_score"))) is None


@pytest.mark.parametrize(
    "calls", [None, "x", [1], [{"id": 5}], [{"id": "c", "function": "explain_score"}]]
)
def test_an_odd_tool_call_does_not_stop_the_count(calls):
    from lix_api.agent.limits import conversation_chars

    messages = [{"role": "assistant", "toolCalls": calls},
                {"role": "tool", "content": "12345", "toolCallId": "c"}]  # fmt: skip
    assert conversation_chars({"messages": messages}) == 5


@pytest.mark.parametrize(
    "content",
    ["not json", "[1, 2]", '{"contributions": 5}', {"contributions": [{"indicators": None}]}, None],
)
def test_a_tool_result_that_is_no_explanation_is_left_as_it_is(content):
    from lix_api.agent.brief import brief_explanation

    assert brief_explanation(content) is None


@pytest.mark.parametrize("nation", NATIONS)
async def test_an_mcp_client_gets_the_short_explanation_unless_it_names_a_theme(demo, nation):
    from fastmcp import Client

    from lix_api.mcp_server import mcp

    async with Client(mcp) as c:
        whole = await c.call_tool("explain_score", {"area": NATIONS[nation]})
        theme = await c.call_tool("explain_score", {"area": NATIONS[nation], "theme": "health"})
    assert len(whole.content[0].text) < MODEL_READS_AT_MOST
    brief = whole.structured_content
    assert json.loads(whole.content[0].text) == brief
    assert len(brief["contributions"]) == 9 and "with a theme" in brief["note"]
    known = {s["id"] for s in theme.structured_content["sources"]}
    assert known and known <= set(brief["source_ids"])  # no card shows them here
    assert theme.structured_content["contributions"][0]["theme"] == "health"


def test_the_message_says_which_limit_stopped_the_answer():
    from pydantic_ai.usage import RunUsage, UsageLimits

    from lix_api.agent.errors import friendly_message
    from lix_api.agent.messages import MESSAGES

    def stopped(limits: UsageLimits, **used) -> Exception:
        with pytest.raises(Exception) as e:
            limits.check_before_request(RunUsage(**used))
            limits.check_before_tool_call(RunUsage(**used))
        return e.value

    steps = [
        stopped(UsageLimits(request_limit=8), requests=8),
        stopped(UsageLimits(tool_calls_limit=12), tool_calls=13),
    ]
    size = [
        stopped(UsageLimits(total_tokens_limit=150_000), input_tokens=155_342),
        stopped(UsageLimits(cost_limit=Decimal("0.01")), cost=Decimal("0.02")),
    ]
    for error in steps:
        assert "more steps than I'm allowed" in friendly_message(error, questions=5)
    for error in size:
        assert "conversation has grown too long" in friendly_message(error, questions=2)
        # A first question has no conversation behind it: a new one would end the same way
        assert "one thing at a time" in friendly_message(error, questions=1)
    for locale in MESSAGES:
        text = friendly_message(size[0], locale, questions=2)
        assert text != friendly_message(steps[0], locale, questions=2)
        assert locale == "en" or text != friendly_message(size[0], "en", questions=2)


# --- what the last release tester found: the best of a comparison, a town's part, the colours


def _compared(demo, *areas: str) -> tuple[dict, dict]:
    """A comparison as the page gets it and as the model reads it."""
    from lix_api.agent.agent import agent

    model = Scripted(("compare_areas", {"areas": list(areas)}))
    with agent.override(model=model.model):
        events = _ask(demo, "Which of them is best?")
    page = next(e for e in events if e["type"] == "TOOL_CALL_RESULT")["content"]
    [_, [read]] = model.read
    return json.loads(page), json.loads(read)


def test_the_model_is_told_which_area_is_best_in_each_row_of_a_comparison(demo, demo_store):
    """Given each area's figures in a block of its own, the model named the wrong area as the
    best for schools, against the card beside it (#455)."""
    page, read = _compared(demo, "Headingley, Leeds", "Chapel Allerton, Leeds", "Harehills, Leeds")
    assert "indicators" in page["areas"][0] and "best_on" not in page["areas"][0]
    names = [a["name"] for a in page["areas"]]
    assert [a["name"] for a in read["areas"]] == names
    stands = {a["name"]: a for a in read["areas"]}

    def leaders(values: dict, pick) -> set[str]:
        known = {n: v for n, v in values.items() if v is not None}
        first = {n for n, v in known.items() if v == pick(known.values())}
        return first if len(first) < len(known) else set()

    def said(key: str, label: str) -> set[str]:
        return {n for n, a in stands.items()
                if label in [x.split(", about level with ")[0] for x in a[key]]}  # fmt: skip

    for theme, label in page["theme_labels"].items():
        values = {a["name"]: a["themes"][theme] for a in page["areas"]}
        assert read["rows"][label]["figures"] == values
        assert said("best_on", label) == leaders(values, max)
    seen = set()
    for i, label in page["indicator_labels"].items():
        spec = demo_store.indicators[i]
        values = {a["name"]: a["indicators"][i] for a in page["areas"]}
        # A row's figures have the digits that a reply gives
        assert read["rows"][label]["figures"] == {
            n: v if v is None else pytest.approx(v, rel=0.006) for n, v in values.items()
        }
        assert read["rows"][label]["unit"] == spec.unit
        lower = spec.direction == "lower_better"
        if spec.role == "context":  # the residents' ages: a highest and no best
            assert said("highest_on", label) == leaders(values, max)
            assert not said("best_on", label)
        else:
            low = {"£": "cheapest", "metres": "nearest"}.get(spec.unit, "lowest")
            shown = f"{label} ({low})" if lower else label
            assert said("best_on", shown) == leaders(values, min if lower else max)
        seen.add((spec.role == "context", lower))
    assert {(False, True), (False, False), (True, False)} <= seen


def test_the_evals_read_the_same_scores_in_a_comparison_as_the_model_does(demo):
    """The check that one area shows one score (#228) found no comparison any more, in every
    run of every model, once the model's copy kept its scores in rows."""
    from evals.evaluators import scored_areas

    page, read = _compared(demo, "Headingley, Leeds", "Chapel Allerton, Leeds")
    found = scored_areas([json.dumps(read)])
    assert found == scored_areas([json.dumps(page)]) and len(found) == 2


def test_no_area_is_best_in_a_row_that_is_not_one_measure(demo):
    page, read = _compared(demo, "Headingley, Leeds", "Morningside, Edinburgh")
    assert page["across_nations"] and read["note"] == page["note"]
    for i, why in page["across_nations"].items():
        label = page["indicator_labels"][i]
        assert read["rows"][label]["not_one_measure"] == why
        for a in read["areas"]:
            assert label not in " ".join(
                x for said in a.values() if type(said) is list for x in said
            )


def test_areas_that_are_level_are_both_named_and_all_level_is_no_lead(demo, demo_store):
    from lix_api.agent.brief import brief_comparison

    page, _ = _compared(demo, "Headingley, Leeds", "Chapel Allerton, Leeds", "Harehills, Leeds")
    a, b, c = page["areas"]
    b["name"] = a["name"]  # two areas of one name are told apart
    for area, safety in ((a, 50.0), (b, 50.0), (c, 40.0)):
        area["themes"] |= {"safety": safety, "climate": 60.0}
    c["themes"]["education"] = None
    read = brief_comparison(json.dumps(page), demo_store.indicators)
    first, second, third = read["areas"]
    assert first["name"] != second["name"]
    labels = page["theme_labels"]
    assert labels["safety"] in first["best_on"] and labels["safety"] in second["best_on"]
    assert labels["safety"] not in third["best_on"]
    assert not any(labels["climate"] in x["best_on"] for x in read["areas"])
    assert read["rows"][labels["education"]]["figures"][third["name"]] is None


@pytest.mark.parametrize("content", ["not json", "[1, 2]", '{"areas": 5}', {"areas": [None]}, None])
def test_a_tool_result_that_is_no_comparison_is_left_as_it_is(content, demo_store):
    from lix_api.agent.brief import brief_comparison, with_the_town

    assert brief_comparison(content, demo_store.indicators) is None
    assert with_the_town(content, {}) is None


def test_the_budget_counts_a_comparison_as_the_model_reads_it(demo):
    from lix_api.agent.limits import conversation_chars

    page, read = _compared(demo, "Headingley, Leeds", "Chapel Allerton, Leeds")
    call = {"id": "c", "function": {"name": "compare_areas", "arguments": "{}"}}
    counted = conversation_chars({"messages": [
        {"role": "assistant", "content": "", "toolCalls": [call]},
        {"role": "tool", "content": json.dumps(page), "toolCallId": "c"},
    ]})  # fmt: skip
    assert counted == len(json.dumps(read, ensure_ascii=False, separators=(",", ":")))


@pytest.mark.parametrize("tool", ["explain_score", "get_area_profile"])
def test_what_is_of_one_part_of_a_town_says_so(demo, tool, monkeypatch, demo_store):
    """ "Is Exmouth prone to flooding?" was answered with the figure of the driest of the
    town's five parts, the one in the ranking before, and the reply did not say so."""
    from lix_api.agent.agent import agent

    code = next(
        c for c, n in demo_store.features.select("msoa21cd", "msoa_name").iter_rows()
        if n == "Headingley"
    )  # fmt: skip
    monkeypatch.setitem(demo_store.town_parts, code, ("Anytown", ["Anytown North", "Anytown Quay"]))
    model = Scripted((tool, {"area": "Headingley, Leeds"}))
    with agent.override(model=model.model):
        events = _ask(demo, "Is it prone to flooding?")
    page = next(e for e in events if e["type"] == "TOOL_CALL_RESULT")["content"]
    [_, [read]] = model.read
    told = json.loads(read)["one_part_of_a_town"]
    assert "Headingley is only one part of Anytown" in told and "Anytown Quay" in told
    assert "one_part_of_a_town" not in json.loads(page)  # the page gets the result as it was
    elsewhere = Scripted((tool, {"area": "Chapel Allerton, Leeds"}))
    with agent.override(model=elsewhere.model):
        _ask(demo, "Is it prone to flooding?")
    assert "one_part_of_a_town" not in json.loads(elsewhere.read[1][0])


def test_the_parts_of_a_town_carry_its_name_and_share_its_council(demo_store):
    names = dict(demo_store.features.select("msoa21cd", "msoa_name").iter_rows())
    councils = dict(demo_store.features.select("msoa21cd", "lad_cd").iter_rows())
    codes = {(councils[c], n): c for c, n in names.items()}
    assert demo_store.town_parts
    for code, (town, others) in demo_store.town_parts.items():
        assert others and names[code] not in others
        assert names[code].startswith(town) and names[code] != town
        for other in others:
            assert other.startswith(town)
            assert demo_store.town_parts[codes[councils[code], other]][0] == town


def test_a_part_of_a_town_is_in_the_towns_own_council(demo_store):
    """Stamford Hill in Hackney was said to be a part of Stamford in Lincolnshire, and
    Pembroke Dock, a town of its own, of Pembroke."""
    import polars as pl

    from lix_api.store import Store

    def parts(*places: tuple[str, str, str]) -> set[str]:
        """The neighbourhoods called a part of Harehills, once ``places`` are on the map."""
        other = Store(serve_dir=demo_store.serve_dir)
        area = dict(other.features.select("msoa_name", "lsoa21cd").iter_rows())
        row = other.places.filter(pl.col("name") == "Headingley").head(1)
        added = [
            row.with_columns(
                pl.lit(name).cast(row["name"].dtype).alias("name"),
                pl.lit(kind).cast(row["place_type"].dtype).alias("place_type"),
                pl.lit(area[at]).cast(row["lsoa21cd"].dtype).alias("lsoa21cd"),
            )
            for name, kind, at in places
        ]
        other.places = pl.concat([other.places.filter(pl.col("name") != "Harehills"), *added])
        names = dict(other.features.select("msoa21cd", "msoa_name").iter_rows())
        return {names[c] for c, (town, _) in other.town_parts.items() if town == "Harehills"}

    here = ("Harehills", "Town", "Harehills South")
    both = parts(here)
    assert "Harehills South" in both and len(both) > 1
    assert parts(("Harehills", "Town", "Morningside West and Craighouse")) == set()
    assert "Harehills South" not in parts(here, ("Harehills South", "Village", "Harehills South"))


def test_the_map_tool_says_what_the_colours_mean(demo, demo_store):
    """The legend's words: teal is the better end of every scored layer, and of a measure that
    nobody judges the higher figures, or the lower where those score higher (#335)."""
    from lix_api.agent.agent import _colours

    assert _colours("overall") == _colours("theme:safety")
    assert "teal: better" in _colours("overall") and "orange: worse" in _colours("overall")
    # The middle is pale on the light theme and the darkest shade on the dark one
    assert not {"pale", "light", "dark"} & set(re.findall(r"[a-z]+", _colours("overall")))
    for i, spec in demo_store.indicators.items():
        said = _colours(f"indicator:{i}")
        if spec.role != "context":
            assert said == _colours("overall")
        elif spec.direction == "lower_better":
            assert "teal: lower figures" in said and "orange: higher figures" in said
        else:
            assert "teal: higher figures" in said and "orange: lower figures" in said


def _sent_back(tool: str, *contents: str) -> dict:
    """A request in which the page sends earlier results of ``tool`` back."""
    messages = []
    for content in contents:
        call = {"id": "c1", "type": "function", "function": {"name": tool, "arguments": "{}"}}
        messages += [
            {"role": "assistant", "toolCalls": [call]},
            {"role": "tool", "toolCallId": "c1", "content": content},
        ]
    return {"messages": messages}


@pytest.mark.parametrize(
    ("tool", "content"),
    [
        ("get_area_profile", '{"resolved_from": {"code": []}}'),
        ("explain_score", '{"resolved_from": {"code": {}}}'),
        ("get_area_profile", "[" * 5000 + "]" * 5000),
        ("rank_areas", "[" * 5000 + "]" * 5000),
        ("compare_areas", "not a comparison"),
    ],
)
def test_a_result_that_cannot_be_read_is_given_as_it_came(store, tool, content):
    from lix_api.agent.brief import as_read
    from lix_api.agent.limits import conversation_chars

    assert as_read(tool, content, store) is content
    assert conversation_chars(_sent_back(tool, content)) == len(content)


def test_a_part_of_a_town_with_half_a_character_is_given_as_it_came(store, monkeypatch):
    from lix_api.agent.brief import as_read

    monkeypatch.setitem(store.town_parts, "E1", ("Anytown", ["Anytown North"]))
    content = '{"resolved_from": {"code": "E1", "name": "n"}, "x": "%s"}'
    assert "one_part_of_a_town" in as_read("get_area_profile", content % "x", store)
    half = content % "\\ud83c"
    assert as_read("get_area_profile", half, store) is half


@pytest.mark.parametrize(("areas", "name", "rows"), [(6, 5, 5), (2, 500, 5), (2, 5, 1000)])
def test_only_a_comparison_of_the_usual_size_goes_row_by_row(store, areas, name, rows):
    from lix_api.agent.brief import brief_comparison

    def comparison(areas: int, name: int, rows: int) -> dict:
        one = {"level": "msoa", "overall": 50, "overall_percentile": 50}
        return {
            "preset": "balanced",
            "areas": [
                one | {"code": f"E{i}", "name": "n" * name, "themes": {}, "indicators": {}}
                for i in range(areas)
            ],
            "indicator_labels": {},
            "theme_labels": {str(i): f"Row {i}" for i in range(rows)},
        }

    assert brief_comparison(comparison(5, 60, 60), store.indicators)
    assert brief_comparison(comparison(areas, name, rows), store.indicators) is None
