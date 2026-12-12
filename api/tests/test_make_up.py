"""`make up` before it starts anything (#326): a pack of another schema is refused with
both numbers and the remedy for its direction, and no docker command runs."""

import json
import os
import shutil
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
        assert "newer than this release" in out and "git pull" in out


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_a_pack_of_this_schema_goes_on_to_docker(tmp_path):
    result, called = _make_up(tmp_path, SERVE_SCHEMA_VERSION)
    assert result.returncode != 0 and called.exists()  # the stub docker fails
