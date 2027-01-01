"""Nearest points of interest of a category around a place."""

import json
from collections import Counter
from collections.abc import Iterable

import polars as pl

from lix_api.models import HygieneCounts, Poi, Point, PoiResult, PubRatings
from lix_api.services.names import main_nations
from lix_api.services.search import resolve_point
from lix_api.store import Store, to_bng

# "well_run_pub" has its own tree (the pubs meeting the well-run definition) when the
# pack has any; the aliases map everyday names onto categories
CATEGORY_ALIASES = {"school": "primary_school", "doctor": "gp"}

# The widest search, in kilometres: at every door (REST, MCP, the assistant's tool)
MAX_KM = 20


def categories(store: Store) -> list[str]:
    return sorted({*store.poi_trees, "well_run_pub"})


def _not_covered(store: Store, category: str, at, radius_m: float, origin: str) -> list[str]:
    """The nations inside the circle that the index has no source of the category for. A nation
    with next to nobody in the circle is not worth a word; the origin's own always is."""
    held = store.poi_nations[category]
    inside = store.features[store.lsoa_tree.query_ball_point(at, radius_m)]
    people = dict(inside.group_by("nation").agg(pl.col("population").sum()).iter_rows())
    return sorted(nation for nation in {origin, *main_nations(people)} if nation not in held)


def _not_covered_note(store: Store, category: str, nations: list[str], within: int) -> str:
    """What the model needs to know of a category that a nation in the circle has no source for."""
    where = " and ".join(store.nation_names.get(n, n) for n in nations)
    if category == "well_run_pub":
        # It has the pubs themselves: five thousand in Ireland
        held = f"no food hygiene ratings of pubs for {where}, so it cannot tell which are well run"
        instead = "that there are no ratings, not that there are no such pubs"
    else:
        held = f"no {category.replace('_', ' ')} locations for {where}"
        instead = "that, not that there are none"
    if within:
        return (
            f"The index holds {held}. `within` and `pois` count none there: say {instead}, and "
            "don't give the number as all there are"
        )
    if category == "well_run_pub":
        instead += "; list the nearest of the category `pub` in their place"
    return f"The index holds {held}. Say {instead}, and don't suggest a larger radius"


NONE_RATED = (
    "No food hygiene rating is known for any of these pubs. If you speak of ratings, say that, and "
    "not that none of them is well run"
)


def _hygiene(detail: dict) -> str:
    """Which of the three a pub is, by the last result that is known (docs/methodology.md). The
    number comes before the mark, which a pack built before #570 denies to a 5 of four years ago.
    A mark alone is of Scotland's scheme, and without a date nobody has inspected the pub yet."""
    if (rating := detail.get("rating")) is not None:
        return "well_run" if rating >= 4 else "rated_lower"
    if detail.get("well_run"):
        return "well_run"
    failed = detail.get("well_run") is False and detail.get("rating_date")
    return "rated_lower" if failed else "no_rating"


def _hygiene_counts(details: Iterable[dict]) -> HygieneCounts:
    """Counted here, for the reader of a list counted its rows by eye: of 20 pubs that have 12 well
    run, replies said 10, 11 and 15, and called that a number of all 40 (#686)."""
    found = Counter(map(_hygiene, details))
    return HygieneCounts(**{kind: found[kind] for kind in HygieneCounts.model_fields})


def nearest_pois(
    store: Store, category: str, near: str, max_km: float = 2.0, limit: int = 10
) -> PoiResult:
    base = CATEGORY_ALIASES.get(category, category)
    if base not in store.poi_nations:
        raise ValueError(f"Unknown category {category!r}; choose from {categories(store)}")
    if not 0 < max_km <= MAX_KM:
        raise ValueError(f"max_km is a radius of up to {MAX_KM} km, and more than 0")
    origin, label, nation = resolve_point(store, near)
    pois, within, ratings = [], 0, None
    at = to_bng(origin.lon, origin.lat)
    if base in store.poi_trees:
        tree, df = store.poi_trees[base]
        inside = tree.query_ball_point(at, max_km * 1000)
        within = len(inside)
        if nearest := range(1, min(within, limit) + 1):
            for d, i in zip(*tree.query(at, k=nearest), strict=True):
                row = df.row(int(i), named=True)
                pois.append(
                    Poi(
                        category=category,
                        name=row["name"],
                        distance_m=round(float(d)),
                        point=Point(lat=row["lat"], lon=row["lon"]),
                        source=row["source"],
                        licence=row["licence"],
                        detail=json.loads(row["detail"]) if row["detail"] else {},
                    )
                )
        if base == "pub" and within:
            ratings = PubRatings(
                all_within=_hygiene_counts(json.loads(d or "{}") for d in df["detail"][inside]),
                listed=_hygiene_counts(p.detail for p in pois),
            )
    missing = _not_covered(store, base, at, max_km * 1000, nation)
    note = _not_covered_note(store, base, missing, within) if missing else None
    if ratings and ratings.all_within.no_rating == within:
        note = f"{note}. {NONE_RATED}" if note else NONE_RATED
    return PoiResult(
        category=category,
        origin=origin,
        origin_label=label,
        max_km=max_km,
        within=within,
        ratings=ratings,
        not_covered=missing,
        note=note,
        pois=pois,
    )
