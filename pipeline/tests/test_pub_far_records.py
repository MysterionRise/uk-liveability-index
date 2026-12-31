"""Many hygiene records stand at the centre of their postcode, some hundred metres from the pub
(#596)."""

from datetime import date
from types import SimpleNamespace

import polars as pl

from lix_pipeline.indicators.pubs import CHARACTER_TAGS, build_pubs

TODAY = date(2026, 12, 24)
PUB, RESTAURANT, SHOP = 7843, 1, 4613


def built(osm: list[tuple], records: list[tuple], overture: list[tuple] = ()) -> dict:
    """Pub → the id of its record. ``osm`` and ``overture``: name, x and, in OpenStreetMap,
    the mapper's link; ``records``: id, name, x, business type. Record 1 is the first."""
    text = dict.fromkeys(["fhrs_id", *CHARACTER_TAGS], pl.Utf8)
    place = {"y": 0.0, "lon": 0.0, "lat": 53.0}
    tables = {
        "osm_pois": pl.DataFrame(
            [{"osm_type": "node", "osm_id": i, "value": "pub", "name": n, "x": x, "fhrs_id": link,
              **dict.fromkeys(CHARACTER_TAGS), **place} for i, (n, x, link) in enumerate(osm)],
            schema_overrides=text,
        ),
        "overture_pubs": pl.DataFrame(
            [{"id": f"{n} {x}", "name": n, "x": x, "confidence": 0.9, **place}
             for n, x in overture],
            schema={"id": pl.Utf8, "name": pl.Utf8, "x": pl.Float64, "confidence": pl.Float64,
                    "y": pl.Float64, "lon": pl.Float64, "lat": pl.Float64},
        ),
        "fsa_fhrs": pl.DataFrame(
            [{"fhrs_id": i, "name": n, "x": x, "y": 0.0, "business_type_id": kind, "rating": 5,
              "rating_status": "5", "rating_date": date(2026, 1, 1)} for i, n, x, kind in records],
            schema_overrides={"rating": pl.Int8},
        ),
    }  # fmt: skip
    pubs = build_pubs(SimpleNamespace(staged=tables.__getitem__), as_of=TODAY)
    linked = pubs["fsa_id"].drop_nulls()
    assert linked.n_unique() == len(linked), "a record counts for two pubs"
    return dict(pubs.select(pl.col("name") + " " + pl.col("x").cast(pl.Int64).cast(pl.Utf8),
                            "fsa_id").iter_rows())  # fmt: skip


def test_a_pub_finds_its_record_at_the_postcode_s_centre():
    """The Thatch Inn in Broughshane, 120 m; Man of Steel in Newport, 138 m."""
    osm = [("The Thatch Inn", 0.0, None), ("The Man Of Steel", 10_000.0, None)]
    records = [(1, "Thatch Inn Ltd", 120.0, PUB), (2, "Man of Steel", 10_138.0, RESTAURANT)]
    assert built(osm, records) == {"The Thatch Inn 0": 1, "The Man Of Steel 10000": 2}


def test_only_the_same_name_counts_so_far_away():
    osm = [("Red Lion", 0.0, None), ("The Crown", 10_000.0, None), ("The Inn", 20_000.0, None)]
    records = [
        (1, "Red Lion Kebabs", 200.0, RESTAURANT),
        (2, "Crown", 10_501.0, PUB),  # too far
        (3, "The Tavern", 20_100.0, PUB),  # neither has a name of its own
    ]
    assert set(built(osm, records).values()) == {None}
    # And no shop of the name
    assert built([("The Crown", 0.0, None)], [(1, "Crown", 200.0, SHOP)]) == {"The Crown 0": None}


def test_a_name_that_two_share_decides_nothing():
    """Two Red Lions near one record, or two records near one."""
    two_pubs = built(
        [("Red Lion", 0.0, None), ("Red Lion", 600.0, None)], [(1, "Red Lion", 300.0, PUB)]
    )  # noqa: E501
    assert set(two_pubs.values()) == {None}
    records = [(1, "Red Lion", 300.0, PUB), (2, "The Red Lion", -300.0, PUB)]
    assert built([("Red Lion", 0.0, None)], records) == {"Red Lion 0": None}
    # The other pub may be one that only Overture lists
    both = built([("Red Lion", 0.0, None)], [(1, "Red Lion", 300.0, PUB)], [("Red Lion", 600.0)])
    assert set(both.values()) == {None}


def test_a_record_that_another_pub_has_is_not_given_twice():
    """A mapper linked it to the pub next door, which has changed its name."""
    osm = [("The Railway", 300.0, "1"), ("Red Lion", 0.0, None)]
    assert built(osm, [(1, "Red Lion", 300.0, PUB)]) == {"The Railway 300": 1, "Red Lion 0": None}


def test_a_near_record_still_goes_first():
    osm = [("Red Lion", 0.0, None)]
    records = [(1, "Red Lion Hotel", 50.0, PUB), (2, "Red Lion", 300.0, PUB)]
    assert built(osm, records) == {"Red Lion 0": 1}
