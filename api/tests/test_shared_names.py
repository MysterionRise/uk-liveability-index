"""A name that several places share is settled by the search, and the ranking says that there are
others (#592): "Bangor", said of a move to Northern Ireland, was ranked in Gwynedd without a word,
and "Bank" in Leeds, for somebody who works in the City of London."""

import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.state import LiveabilityState
from lix_api.services import ranking, scopes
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
    unnamed = [o for o in others if o != this and f"in {o}" not in note]
    more = re.search(r" and in (\d+) more place", note)
    assert len(unnamed) <= int(more[1] if more else 0)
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


def test_a_town_in_a_council_of_two_names_is_one_place(gazetteer_dir, tmp_path):  # noqa: F811
    """ "Newcastle, Newry, Mourne and Down", which the note offers, ranked the city upon Tyne and
    all of Newry, for both are councils. Here a Leeds in Ards and North Down."""
    folder = shutil.copytree(gazetteer_dir, tmp_path / "pack")
    towns = pl.read_parquet(folder / "places.parquet")
    bangor = towns.filter(name="Bangor", local_authority="Ards and North Down")
    leeds = bangor.with_columns(name=pl.lit("Leeds"), place_id=pl.lit("p999"))
    pl.concat([towns, leeds]).write_parquet(folder / "places.parquet")
    store = Store(serve_dir=folder)
    for town in ("Leeds", "Bangor"):
        where, label, *_ = ranking._within(store, f"{town}, Ards and North Down", None)
        councils = set(store.features.filter(where)["lad_nm"])
        assert (label, councils) == (f"within 10 km of {town}", {"Ards and North Down"})
    # Two councils are two, as they were
    both = store.features.filter(ranking._within(store, "York, Ards and North Down", None)[0])
    assert set(both["lad_nm"]) == {"York", "Ards and North Down"}


@pytest.fixture
def called(gazetteer_dir, tmp_path):  # noqa: F811
    """The pack with one neighbourhood of each of these councils called by the name given."""

    def make(names: dict[str, str]) -> Store:
        folder = shutil.copytree(gazetteer_dir, tmp_path / "pack")
        parts = pl.read_parquet(folder / "lsoa_features.parquet")
        areas = pl.read_parquet(folder / "areas.parquet")
        new, code = pl.col("msoa_name"), pl.col("msoa21cd")
        for council, name in names.items():
            first = parts.filter(lad_nm=council).filter(code != pl.col("lsoa21cd"))["msoa21cd"][0]
            new = pl.when(code == first).then(pl.lit(name)).otherwise(new)
            its = pl.when(pl.col("code") == first).then(pl.lit(name)).otherwise("name")
            areas = areas.with_columns(name=its)
        parts.with_columns(msoa_name=new).write_parquet(folder / "lsoa_features.parquet")
        areas.write_parquet(folder / "areas.parquet")
        return Store(serve_dir=folder)

    return make


class TestANeighbourhoodOfTheName:
    """ "Abbey Park" was ranked in Leicester, and nothing said that there is one in Swindon: of 60
    names that neighbourhoods share, 28 got no note (#624)."""

    def test_it_is_one_of_the_others(self, called):
        store = called({"Leeds": "Abbey Park", "York": "Abbey Park"})
        [first] = scopes.search_place(store, "Abbey Park", limit=1)
        other = {"Leeds": "York", "York": "Leeds"}[first.detail]
        assert said(store, "Abbey Park").startswith(
            f"This is the Abbey Park in {first.detail}. Another is in {other}: if the user means "
            f'that one, rank again with "Abbey Park, {other}".'
        )
        where, label, *_ = ranking._within(store, f"Abbey Park, {other}", None)
        there = store.features.filter(where)
        assert label == "Abbey Park"
        assert (set(there["lad_nm"]), set(there["msoa_name"])) == ({other}, {"Abbey Park"})

    def test_it_comes_after_the_towns_and_villages_of_the_name(self, called):
        """The note names three places, and a village is likelier meant than a neighbourhood."""
        store = called({"Leeds": "Blackrock", "York": "Blackrock", "Solihull": "Blackrock"})
        note = said(store, "Blackrock")
        named = re.search(r"Others are (.*?): if the user", note)[1]
        its = {p.detail for p in scopes.search_place(store, "Blackrock", 30) if p.kind == "place"}
        assert len(its) > 3 and " more places" in named
        assert all(any(f"in {where}" in part for where in its) for part in named.split(", ")[:2])
        assert not any(council in named for council in ("Leeds", "York", "Solihull"))

    def test_beside_a_town_and_a_suburb_too(self, called):
        """The Attleborough of Norfolk is a town, and Nuneaton has a neighbourhood of the name."""
        store = called({"York": "Hebden Bridge", "Solihull": "Headingley"})
        for name, other in (("Hebden Bridge", "York"), ("Headingley", "Solihull")):
            [its] = {p.detail for p in scopes.search_place(store, name, limit=1)}
            note = said(store, name)
            assert note.startswith(f"This is the {name} in {its}. Another is in {other}"), name
            assert f'rank again with "{name}, {other}"' in note

    def test_beside_a_city_or_a_council_it_is_none(self, called):
        """Nobody means an electoral division in Mayo by "Derry"."""
        store = called({"York": "Leeds", "Leeds": "Solihull"})
        for name in ("Leeds", "Solihull"):
            assert "This is the" not in (said(store, name) or "")

    def test_of_many_three_are_named_and_the_rest_counted(self, called):
        councils = ["Leeds", "York", "Solihull", "Derby", "Gwynedd", "Maidstone"]
        for n, rest in ((6, "2 more places"), (5, "1 more place")):
            store = called(dict.fromkeys(councils[:n], "Abbey Park"))
            note = said(store, "Abbey Park")
            others = re.search(r"Others are (.+?): if the user means one of them", note)[1]
            assert others.endswith(f" and in {rest}") and others.count("in ") == 4
            shutil.rmtree(store.serve_dir)


def test_words_that_lead_back_are_not_offered(places, monkeypatch):  # noqa: F811
    """ "Charminster, Dorset" is the one of Bournemouth again, which is in the county."""
    [here] = scopes.search_place(places, "Bangor", limit=1)
    found = scopes.search_place
    monkeypatch.setattr(
        scopes, "search_place", lambda s, w, **how: [here] if "," in w else found(s, w, **how)
    )
    note = said(places, "Bangor")
    assert (
        "Another is in Ards and North Down: if the user means that one, ask for a postcode" in note
    )
    assert "rank again" not in note


def test_a_council_with_two_of_the_name_is_asked_a_postcode(gazetteer_dir, tmp_path):  # noqa: F811
    """ "Cill Bhríde, Wicklow", which the note offered, is the name of two neighbourhoods there,
    and the ranking refused it. Here two Cliftons in North Somerset."""
    folder = shutil.copytree(gazetteer_dir, tmp_path / "pack")
    there, second = pl.col("lad_nm") == "North Somerset", pl.lit("E02999999")
    parts = pl.read_parquet(folder / "lsoa_features.parquet")
    nth = pl.int_range(pl.len()).over("lad_nm")
    parts.with_columns(
        msoa_name=pl.when(there).then(pl.lit("Clifton")).otherwise("msoa_name"),
        msoa21cd=pl.when(there & (nth % 2 == 1)).then(second).otherwise("msoa21cd"),
    ).write_parquet(folder / "lsoa_features.parquet")
    areas = pl.read_parquet(folder / "areas.parquet")
    called = pl.when(there & (pl.col("level") == "msoa")).then(pl.lit("Clifton")).otherwise("name")
    areas = areas.with_columns(name=called)
    other = areas.filter(there, level="msoa").with_columns(code=second)
    pl.concat([areas, other]).write_parquet(folder / "areas.parquet")
    # A village gives way to a neighbourhood of its name, as Cill Bhríde does
    towns = pl.read_parquet(folder / "places.parquet")
    village = pl.when(name="Clifton", local_authority="North Somerset").then(pl.lit("Village"))
    towns.with_columns(place_type=village.otherwise("place_type")).write_parquet(
        folder / "places.parquet"
    )
    store = Store(serve_dir=folder)
    with pytest.raises(LookupError, match="is the name of 2 areas"):
        ranking._within(store, "Clifton, North Somerset", None)
    note = said(store, "Clifton")
    assert note.startswith("This is the Clifton in Bristol, City of. Another is in North Somerset")
    assert "if the user means that one, ask for a postcode there. " in note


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
