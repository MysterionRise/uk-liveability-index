"""Look-ups at the same moment: two visitors, or two tools of one answer, run in threads."""

import ast
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# What hands a Python function to polars, whose threads then call it
CALLS_PYTHON = {
    "map_elements",
    "map_batches",
    "map_groups",
    "map_rows",
    "rolling_map",
}

AT_ONCE = """
import faulthandler
from concurrent.futures import ThreadPoolExecutor

from lix_api.services.areas import area_profile
from lix_api.store import get_store

faulthandler.dump_traceback_later(50, exit=True)
store = get_store()
councils = store.features["lad_cd"].unique().sort().to_list()[:6]
neighbourhoods = store.features["msoa21cd"].unique().sort().to_list()[:6]
with ThreadPoolExecutor(4) as pool:
    for _ in range(12):
        list(pool.map(lambda code: area_profile(store, code), councils + neighbourhoods))
print("answered")
"""


def test_look_ups_at_the_same_moment_are_all_answered():
    """Two profiles at once froze the API for good: one held Python's lock and waited for
    polars' threads, and these waited for the lock to fold a name. In a process of its own,
    since a frozen one can only be ended from outside."""
    env = os.environ | {"LIX_DATA_DIR": str(ROOT / "fixtures" / "demo"), "LIX_MODEL": "test"}
    run = subprocess.run(
        [sys.executable, "-c", AT_ONCE], env=env, capture_output=True, text=True, timeout=90
    )
    assert run.stdout.strip() == "answered", run.stderr[-1500:]


def test_no_request_hands_a_python_function_to_polars():
    """The test above meets one look-up; this one reads them all."""
    found = [
        f"{path.relative_to(ROOT)}:{node.lineno} {node.attr}"
        for path in sorted((ROOT / "api" / "src").rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Attribute) and node.attr in CALLS_PYTHON
    ]
    assert not found
