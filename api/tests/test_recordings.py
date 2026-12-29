"""The check that a recorded answer still says what its card shows."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))

from evals.harness import ToolCall, Trace  # noqa: E402
from evals.recordings import names_without_a_result, problems, unknown_words  # noqa: E402

NAMES = {"Otley", "Otley South", "Yeadon", "Primley Park & Wigton Moor", "The Gilded Saloon"}


def test_a_name_that_no_result_has_is_found_whole():
    reply = "Primley Park & Wigton Moor leads. Yeadon and Otley South are cheaper."
    said = json.dumps({"results": [{"name": "Primley Park & Wigton Moor"}]})
    assert names_without_a_result(reply, said, NAMES) == ["Otley South", "Yeadon"]
    assert names_without_a_result(reply, said + "Yeadon, Otley South", NAMES) == []
    # At the end of a sentence, and in brackets
    assert names_without_a_result("The nearest is The Gilded Saloon.", said, NAMES) == [
        "The Gilded Saloon"
    ]
    assert names_without_a_result("Try one (Yeadon).", said, NAMES) == ["Yeadon"]


def test_a_figure_that_no_result_has_is_found():
    result = {"level": "msoa", "results": [{"name": "Otley", "median_price": 289502.0}]}
    trace = Trace(
        reply="Otley costs about £350k.",
        calls=[ToolCall("rank_areas", {"within": "Leeds"})],
        returns=[json.dumps(result)],
        prompt="Where in Leeds?",
        instructions="None",
    )
    played = problems(trace, "Where in Leeds?", NAMES)
    assert played.figures == ["350k"] and not played.names and not played.missing
    trace.reply = "Otley costs about £290k."
    assert not problems(trace, "Where in Leeds?", NAMES).figures
    # Nor does the difference of two figures vouch for a third: 94% passed as 100 less 6
    trace.returns = ['{"score": 100, "rank": 6, "overall_percentile": 71}']
    trace.reply = "Better than 94% of all areas."
    assert problems(trace, "Where in Leeds?", NAMES).figures == ["94%"]


def test_no_answer_is_a_wrong_answer_but_for_a_place_that_the_demo_lacks():
    trace = Trace(
        reply="York is fine.", calls=[ToolCall("rank_areas", {})], returns=['{"error":"no York"}']
    )
    assert problems(trace, "York?", NAMES).wrong
    of_the_demo = problems(trace, "York?", NAMES, demo=True)
    assert of_the_demo.missing and not of_the_demo.wrong
    silent = Trace(reply=" ", calls=[], returns=[])
    assert problems(silent, "York?", NAMES, demo=True).fault == "empty"


def test_a_place_that_the_pack_does_not_know_is_found_by_its_capital():
    """The demo has only Dublin City, so no table of it has the name Stillorgan."""
    reply = "Terenure leads, Stillorgan and Blackrock follow. Safety is their weakest theme."
    assert unknown_words(reply, "Terenure D, Terenure B") == ["Blackrock", "Stillorgan"]
    assert unknown_words(reply, "Terenure D, Stillorgan-Merville, Blackrock") == []
    # A sentence's first word, also in bold or after a colon, is no name for that
    assert unknown_words("Good news. **Strengths:** Amenities are strong.", "") == []


def test_the_recorded_answers_say_what_their_cards_show():
    """Without a key these are the only answers there are. Two of the first four spoke of
    figures and places that their cards no longer had (v0.7.4 pass). On the demo dataset,
    which is in the repo; run it on a full pack too when you record."""
    env = os.environ | {
        "LIX_DATA_DIR": str(ROOT / "fixtures" / "demo"),
        "PYDANTIC_AI_NO_BANNER": "1",
    }
    run = subprocess.run(
        [sys.executable, "-m", "evals.recordings"],
        cwd=ROOT / "api",
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    wrong = [line for line in run.stdout.splitlines() if line.startswith("WRONG")]
    # The list of ten councils needs all of them, and the demo has six cities (#288)
    assert [w for w in wrong if "Using SQL" not in w] == [], run.stdout[-3000:]
    assert "23 recordings" in run.stdout, run.stderr[-1500:]
    # York, Hebden Bridge and Manchester, and no more (#288)
    assert "3 of places that the demo lacks" in run.stdout, run.stdout[-1500:]
