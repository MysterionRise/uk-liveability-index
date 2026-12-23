"""`make up` before it starts anything (#326): a pack of another schema is refused with
both numbers and the remedy for its direction, and no docker command runs."""

import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from lix_core.config import SERVE_SCHEMA_VERSION

ROOT = Path(__file__).resolve().parents[2]


def _make_up(tmp_path: Path, schema: int) -> tuple[subprocess.CompletedProcess, Path]:
    serve = tmp_path / "serve"
    serve.mkdir()
    manifest = {"schema_version": schema, "generated_at": "2026-12-01T00:00:00+00:00"}
    (serve / "manifest.json").write_text(json.dumps(manifest, indent=2))
    # A docker that records that it was called: the pre-flight must come first
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    called = tmp_path / "docker-called"
    docker = bin_dir / "docker"
    docker.write_text(f"#!/bin/sh\ntouch {called}\nexit 1\n")
    docker.chmod(0o755)
    env = os.environ | {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    env["LIX_SERVE_DIR"] = str(serve)
    result = subprocess.run(
        ["make", "-s", "-C", str(ROOT), "up"], env=env, capture_output=True, text=True
    )
    return result, called


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
@pytest.mark.parametrize("offset", [-1, 1])
def test_a_pack_of_another_schema_is_refused_before_any_docker_command(tmp_path, offset):
    found = SERVE_SCHEMA_VERSION + offset
    result, called = _make_up(tmp_path, found)
    out = result.stdout + result.stderr
    assert result.returncode != 0
    assert not called.exists()
    assert f"serve schema {found}" in out and f"({SERVE_SCHEMA_VERSION})" in out
    if offset < 0:
        assert "make down, make data-download, make up" in out
    else:
        # data-download follows the checkout's schema: for a newer pack it is no remedy
        assert "newer than this release" in out and "README.md, Upgrading" in out
        # On the clone of a tag that the README gives, git pull says "Already up to date"
        assert "git pull" not in out


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_a_pack_of_this_schema_goes_on_to_docker(tmp_path):
    result, called = _make_up(tmp_path, SERVE_SCHEMA_VERSION)
    assert result.returncode != 0 and called.exists()  # the stub docker fails


def _failed_start(tmp_path: Path, port: int, api: str = "healthy") -> str:
    """`make up` when `docker compose up` fails and the proxy is not running."""
    serve = tmp_path / "serve"
    serve.mkdir()
    manifest = {"schema_version": SERVE_SCHEMA_VERSION, "generated_at": "2026-12-01"}
    (serve / "manifest.json").write_text(json.dumps(manifest, indent=2))
    docker = tmp_path / "docker"
    docker.write_text(
        '#!/bin/sh\ncase "$*" in *" up "*) exit 1;; *" logs "*) echo "an API line";; '
        f"*Health*) echo {api};; esac\n"
    )
    docker.chmod(0o755)
    env = os.environ | {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    env |= {"LIX_SERVE_DIR": str(serve), "LIX_PORT": str(port)}
    result = subprocess.run(
        ["make", "-s", "-C", str(ROOT), "up"], env=env, capture_output=True, text=True
    )
    assert result.returncode != 0
    return result.stdout


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_a_port_in_use_is_named_with_the_way_out(tmp_path):
    """The last words were five API lines ending in "200 OK" (v0.7.3 pass)."""
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        out = _failed_start(tmp_path, port)
    assert f"another program uses port {port}" in out and "LIX_PORT=3100" in out
    assert "an API line" not in out


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_a_start_that_fails_with_the_port_free_shows_the_apis_lines(tmp_path):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        port = other.getsockname()[1]
    out = _failed_start(tmp_path, port)
    assert "an API line" in out and "another program" not in out


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_an_api_that_failed_is_not_blamed_on_the_port(tmp_path):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        out = _failed_start(tmp_path, other.getsockname()[1], api="unhealthy")
    assert "an API line" in out and "another program" not in out
