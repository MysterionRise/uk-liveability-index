"""The check that a recorded answer still says what its card shows."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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


def test_a_place_that_the_pack_lacks_is_no_wrong_answer():
    trace = Trace(
        reply="York is fine.", calls=[ToolCall("rank_areas", {})], returns=['{"error":"no York"}']
    )
    assert problems(trace, "York?", NAMES).missing


def test_a_place_that_the_pack_does_not_know_is_found_by_its_capital():
    """The demo has only Dublin City, so no table of it has the name Stillorgan."""
    reply = "Terenure leads, Stillorgan and Blackrock follow. Safety is their weakest theme."
    assert unknown_words(reply, "Terenure D, Terenure B") == ["Blackrock", "Stillorgan"]
    assert unknown_words(reply, "Terenure D, Stillorgan-Merville, Blackrock") == []
    # A sentence's first word, also in bold or after a colon, is no name for that
    assert unknown_words("Good news. **Strengths:** Amenities are strong.", "") == []
