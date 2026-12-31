#!/usr/bin/env python3
"""Find and name data releases: the monthly packs published as GitHub pre-releases.

Standard library only, so `make quickstart` needs python3 but not uv or gh.

    data_release.py latest --schema 2        the newest data-* tag whose pack has that
                                             serve schema (empty output, exit 1 if none)
    data_release.py assets --tag data-2026-10  the asset download URLs of a release
    data_release.py next-tag                 the tag the next release should take
    data_release.py provenance               exit 1 unless the pack in data/serve is what
                                             the checked-out commit builds (no network)

A data release's body carries ``<!-- lix-data schema=N -->``; releases are read through
the public API (no token needed for public repositories; GH_TOKEN is sent when set).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "MysterionRise/uk-liveability-index"
API = "https://api.github.com"
TAG = re.compile(r"^data-(\d{4})-(\d{2})(?:\.(\d+))?$")
SCHEMA = re.compile(r"<!--\s*lix-data\s+schema=(\d+)\s*-->")


def parse_schema(body: str | None) -> int | None:
    m = SCHEMA.search(body or "")
    return int(m.group(1)) if m else None


def tag_key(tag: str) -> tuple[int, int, int] | None:
    m = TAG.match(tag)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def pick_latest(releases: list[dict], schema: int) -> dict | None:
    """The newest data release (by tag, not by publish date) whose body names ``schema``;
    drafts are skipped, pre-releases are what data releases are."""
    candidates = [
        r
        for r in releases
        if not r.get("draft")
        and tag_key(r.get("tag_name", ""))
        and parse_schema(r.get("body")) == schema
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda r: tag_key(r["tag_name"]))


def next_tag(existing: list[str], today: date | None = None) -> str:
    """``data-YYYY-MM`` for this month, or ``data-YYYY-MM.n`` when that tag exists."""
    today = today or date.today()
    base = f"data-{today.year}-{today.month:02d}"
    taken = {t for t in existing if t == base or t.startswith(base + ".")}
    if base not in taken:
        return base
    n = 1
    while f"{base}.{n}" in taken:
        n += 1
    return f"{base}.{n}"


# What builds a pack (as in lix_pipeline.serve.scores, which writes the commit into the
# manifest). The sources' lockfile is left out: the refresh that builds a pack writes it, and
# it is committed after. The packages' own is not: another polars can give other figures
BUILD_PATHS = (
    "core/src", "pipeline/src", "config", "uv.lock", ":(exclude)config/datasets.lock.json",
)  # fmt: skip

REBUILD = (
    "rebuild it (make refresh, or `uv run lix refresh --skip-fetch` when only code changed), "
    "then release"
)


def _shown(files: list[str]) -> str:
    return ", ".join(files[:5]) + (" …" if len(files) > 5 else "")


def _when(stamp: str) -> datetime:
    """An ISO timestamp; git writes UTC as "Z", which python before 3.11 does not read."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def provenance_problems(
    built_at: str | None, last_commit: tuple[str, str, str] | None, uncommitted: list[str]
) -> list[str]:
    """Why a pack that does not name its commit is not what the checked-out one builds: code
    or configuration that is not committed, or a commit to them made after the pack was built
    (a pack built before a fix was committed went out once as if it held the fix).
    ``last_commit``: hash, ISO date and subject of the newest commit under the build paths."""
    problems = []
    if uncommitted:
        problems.append(f"uncommitted changes to what builds the pack: {_shown(uncommitted)}")
    if not built_at:
        problems.append("the manifest does not say when the pack was built (generated_at)")
    elif last_commit:
        sha, when, subject = last_commit
        if _when(when) > _when(built_at):
            problems.append(
                f"the pack was built {built_at}, before commit {sha[:7]} of {when} "
                f"({subject[:70]}): {REBUILD}"
            )
    return problems


def built_from_problems(
    built_from: dict | None, changed: list[str] | None, uncommitted: list[str]
) -> list[str]:
    """The same for a pack that names the commit it was built from (#486). Dates let a change
    through that was committed before the build and merged after it; the files do not.
    ``changed``: the build's files that differ between that commit and the checked-out one,
    None when the repository does not have the commit. A pack can also say that nobody knows
    its commit: a part of it is older than these notes."""
    problems = []
    if uncommitted:
        problems.append(f"uncommitted changes to what builds the pack: {_shown(uncommitted)}")
    if not built_from:
        return [*problems, f"the pack does not know which commit built it: {REBUILD}"]
    sha = built_from["commit"][:7]
    if built_from.get("uncommitted"):
        problems.append(
            f"the pack was built from commit {sha} with files that differ from it "
            f"({_shown(built_from['uncommitted'])}): {REBUILD}"
        )
        changed = changed and [f for f in changed if f not in built_from["uncommitted"]]
    if changed is None:
        problems.append(
            f"the pack was built from commit {sha}, which is not in this repository: git fetch, "
            f"or {REBUILD}"
        )
    elif changed:
        problems.append(
            f"what builds the pack has changed since commit {sha}, which it was built from "
            f"({_shown(changed)}): {REBUILD}"
        )
    return problems


def _git(*args: str) -> str:
    """git in the repository's root, where the build paths start: from another folder they
    match nothing, and every pack would pass."""
    run = subprocess.run(
        ["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True
    )
    return run.stdout


def check_provenance(manifest_path: str) -> list[str]:
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)
    status = _git("status", "--porcelain", "--", *BUILD_PATHS)
    uncommitted = [line[3:] for line in status.splitlines() if line.strip()]
    if "built_from" in manifest:
        built_from, changed = manifest["built_from"], None
        if built_from:
            with contextlib.suppress(subprocess.CalledProcessError):
                changed = _git(
                    "diff", "--name-only", built_from["commit"], "HEAD", "--", *BUILD_PATHS
                ).splitlines()
        return built_from_problems(built_from, changed, uncommitted)
    built_at = manifest.get("generated_at")
    log = _git("log", "-1", "--format=%H%x09%cI%x09%s", "--", *BUILD_PATHS).strip()
    return provenance_problems(built_at, tuple(log.split("\t", 2)) if log else None, uncommitted)


def fetch_releases(repo: str = REPO, per_page: int = 100, pages: int = 5) -> list[dict]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "lix-data-release"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    out: list[dict] = []
    for page in range(1, pages + 1):
        req = urllib.request.Request(
            f"{API}/repos/{repo}/releases?per_page={per_page}&page={page}", headers=headers
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            batch = json.load(resp)
        out.extend(batch)
        if len(batch) < per_page:
            break
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repo", default=REPO)
    sub = parser.add_subparsers(dest="command", required=True)
    latest = sub.add_parser("latest", help="newest data release tag for a serve schema")
    latest.add_argument("--schema", type=int, required=True)
    assets = sub.add_parser("assets", help="asset download URLs of a release")
    assets.add_argument("--tag", required=True)
    sub.add_parser("next-tag", help="the tag the next data release should take")
    provenance = sub.add_parser(
        "provenance", help="check that the built pack is what the checked-out commit builds"
    )
    provenance.add_argument("--manifest", default="data/serve/manifest.json")
    args = parser.parse_args(argv)

    if args.command == "provenance":
        problems = check_provenance(args.manifest)
        for problem in problems:
            print(f"Not releasing: {problem}", file=sys.stderr)
        return 1 if problems else 0

    releases = fetch_releases(args.repo)
    if args.command == "latest":
        found = pick_latest(releases, args.schema)
        if not found:
            print(f"No data release with serve schema {args.schema}", file=sys.stderr)
            return 1
        print(found["tag_name"])
    elif args.command == "assets":
        release = next((r for r in releases if r.get("tag_name") == args.tag), None)
        if not release:
            print(f"No release {args.tag}", file=sys.stderr)
            return 1
        for asset in release.get("assets", []):
            print(asset["browser_download_url"])
    else:
        print(next_tag([r.get("tag_name", "") for r in releases]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
