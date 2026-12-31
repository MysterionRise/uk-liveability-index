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
from lix_pipeline.qa import report, validate
from lix_pipeline.refresh import plan as planning
from lix_pipeline.refresh import run as run_mod
from lix_pipeline.serve import lookups, scores, tiles
from lix_pipeline.stage import graph

spec = importlib.util.spec_from_file_location(
    "data_release", get_project_root() / "scripts" / "data_release.py"
)
dr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dr)

CODE = "pipeline/src/build.py"
CORE = "core/src/codes.py"


class Repo:
    def __init__(self, root: Path):
        self.root = root
        self.git("init", "-q", "-b", "master")
        self.commit("08:00", CODE, "one")
        self.commit("08:00", CORE, "one")

    @property
    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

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
def build(repo, monkeypatch) -> SimpleNamespace:
    """The commands without their work, in the small repository: the notes, the plan and the
    guard are the real ones. No fingerprint sees a change, as with one of `lix_core`.
    ``during``: what happens while a step runs; ``ran``: the steps that did, with what they
    were asked for; ``pack()``: what the pack says it was built from."""
    monkeypatch.setenv("LIX_DATA_DIR", str(repo.root / "data"))
    ran, during = [], {}
    specs = [SimpleNamespace(id=i, sources=[]) for i in ("house_price", "wet_days")]

    def step(name: str, result=None):
        def run(*_, only=None, **__):
            ran.append((name, only))
            during.get(name, lambda: None)()
            return result

        return run

    def catalogue() -> SimpleNamespace:
        return SimpleNamespace(indicators=specs)

    def fingerprints(_, specs, *__) -> dict:
        return {s.id: {"fingerprint": "same"} for s in specs}

    for where, name, stub in (
        (scores, "get_project_root", lambda: repo.root),
        (scores, "build_features", step("score", pl.DataFrame({"nation": ["E"]}))),
        (scores, "compact_scores", lambda f: f),
        (scores, "correlation_matrix", lambda f: {}),
        (scores, "context_ids", lambda *_: []),
        (scores, "manifest", lambda files, code=None, **_: {"built_from": code}),
        (lookups, "build_lookups", lambda f: {}),
        (indicators, "build_all", step("indicators")),
        (tiles, "build_tiles", step("tiles")),
        (report, "write_report", list),
        (validate, "VALIDATORS", dict.fromkeys(("indicators", "serve", "places"), list)),
        ("lix_core.config", "load_indicators", catalogue),
        (run_mod, "load_indicators", catalogue),
        (run_mod, "load_registry", dict),
        (run_mod, "stagers", dict),
        (planning, "indicator_fingerprint", lambda *_: ("same", {})),
        (planning, "indicator_fingerprints", fingerprints),
        (planning, "serve_fingerprint", lambda *_: ("same", {})),
        (planning, "tiles_fingerprint", lambda *_: ("same", {})),
        (scores.logger, "propagate", True),
    ):
        if isinstance(where, str):
            monkeypatch.setattr(f"{where}.{name}", stub)
        else:
            monkeypatch.setattr(where, name, stub)
    graph.write_sidecar(planning.tiles_sidecar(), "tiles", "same", {})
    return SimpleNamespace(
        during=during,
        ran=ran,
        pack=lambda: json.loads((repo.root / "data/serve/manifest.json").read_text())["built_from"],
    )


def lix(*args: str) -> None:
    with pytest.raises(SystemExit) as end:
        main(list(args))
    assert end.value.code == 0


def lix_refresh(capsys) -> str:
    """The advice of the guard, and what the release script asks after it."""
    lix("refresh", "--skip-fetch")
    capsys.readouterr()
    lix("refresh", "--skip-fetch", "--dry-run")
    return capsys.readouterr().out


def test_the_commit_is_the_one_that_the_build_started_from(repo, build):
    """A merge that arrived during the build's hour was taken for a part of the pack."""
    before = repo.head
    lix("indicators")
    build.during["score"] = lambda: repo.commit("11:00", CODE, "merged meanwhile")
    lix("score")
    assert build.pack() == {"commit": before, "uncommitted": []}
    assert CODE in repo.problems()[0]


def test_a_pack_built_by_hand_names_the_commit_of_its_indicators(repo, build, caplog):
    """``lix indicators && lix score``: the first takes the longest, and only the second
    looked at the commit."""
    before = repo.head
    build.during["indicators"] = lambda: repo.commit("11:00", CODE, "merged meanwhile")
    lix("indicators")
    lix("score")
    assert build.pack() == {"commit": before, "uncommitted": [CODE]}
    assert f"built from commit {before}" in caplog.text and repo.head in caplog.text


def test_a_few_indicators_do_not_make_the_table_new(repo, build):
    before = repo.head
    lix("indicators")
    repo.commit("11:00", CODE, "two")
    lix("indicators", "--only", "house_price")
    lix("score")
    assert build.pack()["commit"] == before
    lix("indicators")
    lix("score")
    assert build.pack() == {"commit": repo.head, "uncommitted": []}
    assert repo.problems() == []


def test_what_was_not_committed_at_either_step_is_named(repo, build):
    (repo.root / CORE).write_text("not committed")
    lix("indicators")
    repo.git("checkout", "-q", "--", CORE)
    (repo.root / CODE).write_text("not committed")
    lix("score")
    assert build.pack()["uncommitted"] == [CORE, CODE]


def edited(repo: Repo) -> None:
    (repo.root / CORE).write_text("tried out")
    lix("indicators", "--only", "house_price")
    repo.git("checkout", "-q", "--", CORE)


def on_a_branch(repo: Repo) -> None:
    repo.git("checkout", "-q", "-b", "try")
    repo.commit("09:00", CORE, "tried out")
    lix("indicators", "--only", "house_price")
    repo.git("checkout", "-q", "master")


@pytest.mark.parametrize("tried_out", [edited, on_a_branch])
def test_an_indicator_built_with_code_that_is_gone_is_built_again(repo, build, capsys, tried_out):
    """The code of today is that of the first build, and nothing said that one indicator of
    the table was not: the pack went through."""
    lix("indicators")
    tried_out(repo)
    lix("score")
    (problem,) = repo.problems()
    assert "files that differ" in problem and CORE in problem
    build.ran.clear()
    assert "nothing to rebuild" in lix_refresh(capsys)
    # The whole table: it does not know which of its indicators
    assert build.ran == [("indicators", None), ("score", None)]
    assert repo.problems() == []


def test_a_table_from_before_the_notes_gets_none_for_a_few_indicators(repo, build, capsys):
    lix("indicators")
    table = planning.indicators_sidecar()
    table.write_text(json.dumps({**graph.read_sidecar(table), "built_from": None}))
    lix("indicators", "--only", "house_price")
    lix("score")
    assert build.pack() is None
    (problem,) = repo.problems()
    assert "does not know which commit" in problem
    build.ran.clear()
    assert "nothing to rebuild" in lix_refresh(capsys)
    assert build.ran == [("indicators", None), ("score", None)]
    assert repo.problems() == []


@pytest.mark.parametrize("scored_again", [True, False], ids=["scores", "validator"])
def test_the_refresh_that_the_guard_asks_for_leads_out(repo, build, capsys, scored_again):
    """After a change of the scores and `lix score`, or a merged change of a validator, the
    guard refused the pack and `lix refresh` found nothing to do."""
    lix("refresh", "--skip-fetch")
    assert repo.problems() == []
    repo.commit("11:00", CODE, "two")
    if scored_again:
        lix("score")
    (problem,) = repo.problems()
    assert CODE in problem and "refresh" in problem
    build.ran.clear()
    assert "nothing to rebuild" in lix_refresh(capsys)
    assert build.ran == [("score", None)]
    assert repo.problems() == []


@pytest.mark.parametrize("path", [CORE, "uv.lock"])
def test_new_shared_code_builds_the_whole_table_again(repo, build, capsys, path):
    """Only the scores were written again, and the pack named the new commit for figures that
    the old one had computed."""
    lix("refresh", "--skip-fetch")
    repo.commit("11:00", path, "two")
    assert path in repo.problems()[0]
    build.ran.clear()
    assert "nothing to rebuild" in lix_refresh(capsys)
    assert build.ran == [("indicators", None), ("score", None)]
    assert repo.problems() == []


def test_a_commit_that_is_not_in_the_repository_is_as_good_as_none(repo, build, capsys):
    """A table or a pack from another clone, or from a branch that is gone."""
    lix("refresh", "--skip-fetch")
    pack, elsewhere = repo.root / "data/serve/manifest.json", {"commit": "f" * 40}
    pack.write_text(json.dumps({"built_from": {**build.pack(), **elsewhere}}))
    build.ran.clear()
    assert "nothing to rebuild" in lix_refresh(capsys)
    assert build.ran == [("score", None)]
    table = planning.indicators_sidecar()
    note = graph.read_sidecar(table)
    table.write_text(json.dumps({**note, "built_from": {**note["built_from"], **elsewhere}}))
    build.ran.clear()
    assert "nothing to rebuild" in lix_refresh(capsys)
    assert build.ran[0] == ("indicators", None)
    assert build.pack()["commit"] == repo.head and repo.problems() == []


def test_a_commit_of_other_files_asks_for_no_new_scores(repo, build, capsys):
    """The refresh changes the lockfile and the docs, and they are committed after it."""
    lix("refresh", "--skip-fetch")
    repo.commit("11:00", "config/datasets.lock.json", "{}")
    repo.commit("11:00", "docs/data-releases.md", "a line")
    build.ran.clear()
    assert "nothing to rebuild" in lix_refresh(capsys)
    assert build.ran == [] and repo.problems() == []


def test_a_change_that_is_still_not_committed_is_built_once(repo, build, capsys):
    (repo.root / CODE).write_text("not committed")
    assert "nothing to rebuild" in lix_refresh(capsys)
    assert build.pack() == {"commit": repo.head, "uncommitted": [CODE]}
    assert repo.problems() != []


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
    assert "files that differ" in problem and CODE in problem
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
