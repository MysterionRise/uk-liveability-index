"""The search box tells apart the areas of one name in one council (#375)."""

import polars as pl
import pytest
from fastapi.testclient import TestClient

from lix_api.services.areas import told_apart
from lix_api.services.search import search_place


@pytest.fixture
def shared(store):
    """The synthetic store in which both of Leeds's neighbourhoods are called Kilmeadan, and in
    each a small area is Kilmeadan 001."""
    both = pl.col("msoa21cd").is_in(["E02000001", "E02000002"])
    first = pl.col("lsoa21cd").is_in(["E01000001", "E01000003"])
    store.features = store.features.with_columns(
        pl.when(both).then(pl.lit("Kilmeadan")).otherwise("msoa_name").alias("msoa_name"),
        pl.when(first).then(pl.lit("Kilmeadan 001")).otherwise("lsoa21nm").alias("lsoa21nm"),
    )
    store.areas = store.areas.with_columns(
        pl.when(pl.col("code").is_in(["E02000001", "E02000002"]))
        .then(pl.lit("Kilmeadan"))
        .otherwise("name")
        .alias("name")
    )
    return store


def test_two_areas_of_one_name_in_a_council_say_what_each_lies_around(shared):
    from lix_api.main import app

    with TestClient(app) as client:

        def found(q: str) -> list[tuple]:
            rows = client.get("/api/v1/search", params={"q": q}).json()
            return [(r["kind"], r["name"], r["around"]) for r in rows]

        assert found("Kilmeadan")[:2] == [
            ("msoa", "Kilmeadan", "Headingley"),
            ("msoa", "Kilmeadan", "Ireland"),  # a hamlet of the synthetic gazetteer
        ]
        # The codes lead to one of them each, and say so too
        assert found("E02000002") == [("msoa", "Kilmeadan", "Ireland")]
        assert found("E01000001") == [("lsoa", "Kilmeadan 001", "Headingley")]
        # Any other name has its council to tell it by, a place its settlement type as well
        assert {around for q in ("Hanover", "Leeds", "Headingley") for *_, around in found(q)} == {
            None
        }


def with_a_place(store, name: str, at: str):
    """A named place on the very spot where the small area ``at`` has its middle."""
    row = store.features.filter(pl.col("lsoa21cd") == at).row(0, named=True)
    like = store.places.filter(pl.col("name") == "Headingley").head(1)
    here = like.with_columns(
        place_id=pl.lit("new").cast(like["place_id"].dtype),
        name=pl.lit(name),
        lon=pl.lit(row["pwc_lon"]).cast(like["lon"].dtype),
        lat=pl.lit(row["pwc_lat"]).cast(like["lat"].dtype),
    )
    store.places = pl.concat([store.places, here])


def around(store, code: str) -> str | None:
    [found] = told_apart(store, search_place(store, code))
    return found.around


def test_no_two_of_them_lie_around_one_place(shared):
    """Both parts of Bealanageary are nearest to Ballingeary: the two rows of the search box read
    the same, and the codes were cut off behind it."""
    shared.places = shared.places.filter(pl.col("name") == "Headingley")
    assert (around(shared, "E02000001"), around(shared, "E02000002")) == ("Headingley", None)
    with_a_place(shared, "Coolea", at="E01000003")
    assert (around(shared, "E02000001"), around(shared, "E02000002")) == ("Headingley", "Coolea")


def test_a_place_of_their_own_name_tells_them_no_better(shared):
    with_a_place(shared, "Kilmeadan", at="E01000003")
    with_a_place(shared, "Kilmeadan 001", at="E01000003")
    assert around(shared, "E02000002") == around(shared, "E01000003") == "Ireland"


def test_what_the_search_keeps_for_the_next_reader_is_not_written_to(shared):
    before = search_place(shared, "Kilmeadan")
    assert [p.around for p in told_apart(shared, before)[:2]] == ["Headingley", "Ireland"]
    assert {p.around for p in search_place(shared, "Kilmeadan")} == {None}


def test_the_assistant_asks_with_the_same_words(shared):
    from lix_api.services.ranking import rank_areas

    with pytest.raises(LookupError) as asked:
        rank_areas(shared, within="Kilmeadan, Leeds")
    for code in ("E02000001", "E02000002"):
        assert f"{code} around {around(shared, code)} in Leeds" in str(asked.value)


def moved(store, code: str, **values) -> None:
    here = pl.col("lsoa21cd") == code
    store.features = store.features.with_columns(
        pl.when(here).then(pl.lit(v)).otherwise(pl.col(c)).cast(store.features[c].dtype).alias(c)
        for c, v in values.items()
    )


def test_a_neighbourhood_is_where_its_residents_are(shared):
    """Not where its first small area is: a Bealanageary was "around" a village in the other."""
    with_a_place(shared, "Fewhouses", at="E01000001")
    with_a_place(shared, "Manyhouses", at="E01000002")
    moved(shared, "E01000001", population=100)
    moved(shared, "E01000002", population=100_000)
    assert around(shared, "E02000001") == "Manyhouses"
    assert around(shared, "E01000001") == "Fewhouses"


def test_one_of_the_name_in_another_council_changes_nothing(shared):
    """Its council tells it apart already."""
    [place] = shared.places.filter(pl.col("name") == "Headingley").head(1).to_dicts()
    there = {"pwc_lat": place["lat"], "pwc_lon": place["lon"]}
    moved(shared, "I01000003", msoa_name="Kilmeadan", lsoa21nm="Kilmeadan 001", **there)
    assert around(shared, "E02000001") == around(shared, "E01000001") == "Headingley"
