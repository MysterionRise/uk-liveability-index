"""The search box tells apart the areas of one name in one council (#375)."""

import polars as pl
import pytest
from fastapi.testclient import TestClient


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
