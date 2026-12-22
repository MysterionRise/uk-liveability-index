"""The assistant and what surrounds it (v0.7.3): its caps and refusals (#339, #340)
and its weights (#337, #378)."""

import json
import logging
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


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
