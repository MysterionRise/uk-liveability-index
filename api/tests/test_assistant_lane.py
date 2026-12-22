"""The assistant and what surrounds it (v0.7.3): its caps and refusals (#339, #340)."""

import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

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
