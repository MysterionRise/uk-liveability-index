"""The assistant and what surrounds it, v0.7.3: the caps reach the container (#339)."""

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
