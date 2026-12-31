"""A name that several places share is settled by the search, and the ranking says that there are
others (#592): "Bangor", said of a move to Northern Ireland, was ranked in Gwynedd without a word,
and "Bank" in Leeds, for somebody who works in the City of London."""

import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.state import LiveabilityState
from lix_api.services import ranking
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

sys.path.insert(0, str(Path(__file__).parent))

from test_places_lane import gazetteer_dir, places  # noqa: E402, F401


def said(store, words):
    """What a ranking's note gets for the words it is to rank within."""
    return ranking._within(store, words, None)[-1]


def test_it_says_which_one_and_where_the_others_are(places):  # noqa: F811
    assert said(places, "Bangor") == (
        "This is the Bangor in Gwynedd. Another is in Ards and North Down: if the user means that "
        'one, rank again with "Bangor, Ards and North Down". If the one they mean is not among '
        "them, say that the data does not have it"
    )
    # Half a name counts where it is a council's: "Newcastle" is upon Tyne as well
    assert "Another is in Newcastle upon Tyne" in said(places, "Newcastle")


@pytest.mark.parametrize("words", ["bangor", "Bangor ", "near Bangor"])
def test_however_it_is_written(places, words):  # noqa: F811
    assert said(places, words) == said(places, "Bangor")


@pytest.mark.parametrize(
    ("words", "others"),
    [
        ("Blackrock", ["Dún Laoghaire-Rathdown", "Louth", "Antrim and Newtownabbey", "Cork City"]),
        ("Clifton", ["North Somerset"]),
        ("Hyde Park", ["Leeds", "York"]),
        ("Stratford", ["New Forest"]),  # a town, and Lambeth's is called more after
        ("Harbour", []),  # two of one council, with nothing to tell them apart by
    ],
)
def test_beside_a_suburb_any_settlement_counts(places, words, others):  # noqa: F811
    note = said(places, words) or ""
    [this] = re.findall(rf"This is the {words} in ([^.]+)\\.", note) or [None]
    assert [o for o in others if o != this and f"in {o}" not in note] == [] or "elsewhere" in note
    assert bool(note) == bool(others)


@pytest.mark.parametrize(
    "words",
    [
        "Bangor, Gwynedd", "Bangor, Northern Ireland",  # said where it is
        "Leeds", "York", "Solihull", "Hebden Bridge", "Headingley",  # the one of its name
        "Nairn",  # a town, and a suburb of Leeds
        "Kent", "London", "Yorkshire", "Leeds and York",  # no one place
        "W06000002", "LS6 3HN",  # a code and a postcode are one
        "Portishead",  # Portishead Bridge has a longer name
    ],
)  # fmt: skip
def test_a_name_with_one_meaning_gets_none(places, words):  # noqa: F811
    assert "This is the" not in (said(places, words) or "")


@pytest.mark.parametrize("words", ["Bangor", "Blackrock", "Clifton", "Hyde Park", "Newcastle"])
def test_what_it_offers_is_another_place(places, words):  # noqa: F811
    again = re.search(r'rank again with "([^"]+)"', said(places, words))[1]
    here, there = (ranking._within(places, w, None)[2] for w in (words, again))
    assert here != there


def test_the_assistant_gets_it_first_and_is_told_to_say_where():
    set_store(Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve"))
    try:
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        result = assistant.rank_areas(ctx, within="Portobello").return_value
    finally:
        set_store(None)
    assert result.note.startswith("This is the Portobello in City of Edinburgh. Another is in Dub")
    assert result.within == "within 10 km of Portobello"
    tool = assistant.agent._function_toolset.tools["rank_areas"].function_schema
    words = " ".join(tool.json_schema["properties"]["within"]["description"].split())
    assert "Many names are shared: with one, give what the conversation says of where it" in words


def test_many_ask_at_once(places):  # noqa: F811
    names = ["Bangor", "Blackrock", "Leeds", "Clifton"] * 12
    alone = {n: said(places, n) for n in names[:4]}
    with ThreadPoolExecutor(24) as pool:
        assert list(pool.map(lambda n: said(places, n), names)) == [alone[n] for n in names]
