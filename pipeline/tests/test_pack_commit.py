"""A pack names the commit it was built from, and is released only from the same code (#486)."""

import importlib.util
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest

from lix_core.paths import get_project_root
from lix_pipeline import indicators
from lix_pipeline.cli import main
from lix_pipeline.qa import report
from lix_pipeline.refresh import plan as planning
from lix_pipeline.serve import lookups, scores

spec = importlib.util.spec_from_file_location(
    "data_release", get_project_root() / "scripts" / "data_release.py"
)
dr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dr)

CODE = "pipeline/src/build.py"


class Repo:
    def __init__(self, root: Path):
        self.root = root
        self.git("init", "-q", "-b", "master")
        self.commit("08:00", CODE, "one")

    def git(self, *args: str, at: str = "08:00") -> str:
        day = f"2026-12-24T{at}:00+00:00"
        who = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER")
               for k, v in (("NAME", "A"), ("EMAIL", "a@example.org"), ("DATE", day))}  # fmt: skip
        run = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True,
                             check=True, env={**os.environ, **who})  # fmt: skip
        return run.stdout.strip()

    def commit(self, at: str, path: str, text: str) -> None:
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        self.git("add", path)
        self.git("commit", "-q", "-m", f"{path}: {text}", at=at)

    def build(self, at: str, **manifest) -> None:
        pack = self.root / "data" / "serve"
        pack.mkdir(parents=True, exist_ok=True)
        (pack / "manifest.json").write_text(
            json.dumps({"generated_at": f"2026-12-24T{at}:00+00:00", **manifest})
        )

    def problems(self) -> list[str]:
        return dr.check_provenance("data/serve/manifest.json")


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Repo:
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dr, "ROOT", tmp_path)
    return Repo(tmp_path)


def fix_on_a_branch(repo: Repo) -> None:
    """Committed at nine, an hour before the build; merged at eleven, an hour after it."""
    repo.git("checkout", "-q", "-b", "fix")
    repo.commit("09:00", CODE, "two")
    repo.git("checkout", "-q", "master")


def test_a_change_committed_before_the_build_and_merged_after_it_is_refused(repo):
    fix_on_a_branch(repo)
    repo.build("10:00", built_from=scores.built_from(repo.root))
    assert repo.problems() == []
    repo.git("merge", "-q", "--no-ff", "-m", "Merge the fix", "fix", at="11:00")
    (problem,) = repo.problems()
    assert "has changed since commit" in problem and CODE in problem


def test_the_guard_works_from_every_folder(repo, monkeypatch):
    """Asked from docs/, it found no file of the build there and let every pack through."""
    code = scores.built_from(repo.root)
    repo.build("10:00", built_from=code)
    repo.commit("11:00", CODE, "two")
    repo.commit("11:00", "docs/changelog.md", "a line")
    monkeypatch.chdir(repo.root / "docs")
    (problem,) = dr.check_provenance("../data/serve/manifest.json")
    assert CODE in problem


def test_other_packages_are_another_build(repo):
    repo.commit("08:00", "uv.lock", "polars 1")
    repo.build("10:00", built_from=scores.built_from(repo.root))
    repo.commit("11:00", "uv.lock", "polars 2")
    (problem,) = repo.problems()
    assert "uv.lock" in problem


@pytest.fixture
def build(tmp_path, monkeypatch) -> SimpleNamespace:
    """The commands without their work. ``git``: what is checked out; ``during``: what happens
    to it while a step runs; ``pack()``: the commit that the pack names."""
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    git, during = {"commit": "before", "uncommitted": []}, {}

    def step(name: str, result=None):
        def run(*_, **__):
            git.update(during.get(name, {}))
            return result

        return run

    for where, name, stub in (
        (scores, "built_from", lambda: dict(git)),
        (scores, "build_features", step("score", pl.DataFrame({"nation": ["E"]}))),
        (scores, "compact_scores", lambda f: f),
        (scores, "correlation_matrix", lambda f: {}),
        (scores, "context_ids", lambda *_: []),
        (scores, "manifest", lambda files, code=None, **_: {"code": code}),
        (lookups, "build_lookups", lambda f: {}),
        (indicators, "build_all", step("indicators")),
        (planning, "indicator_fingerprints", lambda *_: {}),
        (planning, "serve_fingerprint", lambda: ("", {})),
        (report, "write_report", list),
        (scores.logger, "propagate", True),
    ):
        monkeypatch.setattr(where, name, stub)
    return SimpleNamespace(
        git=git,
        during=during,
        pack=lambda: json.loads((tmp_path / "serve" / "manifest.json").read_text())["code"],
    )


def lix(*args: str) -> None:
    with pytest.raises(SystemExit) as end:
        main(list(args))
    assert end.value.code == 0


def test_the_commit_is_the_one_that_the_build_started_from(build):
    """A merge that arrived during the build's hour was taken for a part of the pack."""
    build.during["score"] = {"commit": "merged meanwhile"}
    scores.build_serve()
    assert build.pack()["commit"] == "before"


def test_a_pack_built_by_hand_names_the_commit_of_its_indicators(build, caplog):
    """``lix indicators && lix score``: the first takes the longest, and only the second
    looked at the commit."""
    build.during["indicators"] = {"commit": "merged meanwhile"}
    lix("indicators")
    lix("score")
    assert build.pack() == {"commit": "before", "uncommitted": []}
    assert "built from commit before" in caplog.text and "merged" in caplog.text


def test_a_few_indicators_do_not_make_the_table_new(build):
    lix("indicators")
    build.git["commit"] = "later"
    lix("indicators", "--only", "house_price")
    lix("score")
    assert build.pack()["commit"] == "before"
    lix("indicators")
    lix("score")
    assert build.pack()["commit"] == "later"


def test_what_was_not_committed_at_either_step_is_named(build):
    build.git["uncommitted"] = ["config/indicators.yaml"]
    lix("indicators")
    build.git["uncommitted"] = [CODE]
    lix("score")
    assert build.pack()["uncommitted"] == ["config/indicators.yaml", CODE]


def test_what_does_not_build_the_pack_may_change(repo):
    repo.build("10:00", built_from=scores.built_from(repo.root))
    repo.commit("11:00", "docs/changelog.md", "a line")
    repo.commit("11:00", "config/datasets.lock.json", "{}")
    assert repo.problems() == []


def test_a_pack_built_from_uncommitted_code_or_an_unknown_commit_is_refused(repo):
    (repo.root / CODE).write_text("not committed")
    built_from = scores.built_from(repo.root)
    assert built_from["uncommitted"] == [CODE]
    repo.git("checkout", "-q", "--", CODE)
    repo.build("10:00", built_from=built_from)
    (problem,) = repo.problems()
    assert "changes that were not committed" in problem and CODE in problem
    repo.build("10:00", built_from={"commit": "0" * 40, "uncommitted": []})
    (problem,) = repo.problems()
    assert "not in this repository" in problem


def test_a_pack_that_names_no_commit_goes_by_the_dates(repo):
    """data-2026-12 and the packs before it."""
    repo.build("10:00")
    assert repo.problems() == []
    repo.commit("11:00", CODE, "two")
    (problem,) = repo.problems()
    assert "before commit" in problem


def test_the_build_and_the_release_mean_the_same_files(tmp_path):
    assert scores.BUILD_PATHS == dr.BUILD_PATHS
    # A build outside a repository (an unpacked archive) says nothing
    assert scores.built_from(tmp_path / "nowhere") is None
