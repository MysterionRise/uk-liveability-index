"""Nearest points of interest of a category around a place."""

import json

from lix_api.models import Poi, Point, PoiResult
from lix_api.services.search import resolve_point
from lix_api.store import Store, to_bng

# "well_run_pub" has its own tree (the pubs meeting the well-run definition) when the
# pack has any; the aliases map everyday names onto categories
CATEGORY_ALIASES = {"school": "primary_school", "doctor": "gp"}

# The widest search, in kilometres: at every door (REST, MCP, the assistant's tool)
MAX_KM = 20


def categories(store: Store) -> list[str]:
    return sorted({*store.poi_trees, "well_run_pub"})


def _not_covered_note(store: Store, category: str, nation: str, across: bool) -> str:
    """What the model needs to know of a category that the origin's nation has no source for."""
    where = store.nation_names.get(nation, nation)
    if category == "well_run_pub":
        held = f"no food hygiene ratings of pubs for {where}, so it cannot tell which are well run"
    else:
        held = f"no {category.replace('_', ' ')} locations for {where}"
    listed = "Those listed are across the border. " if across else ""
    return (
        f"The index holds {held}. {listed}Say that, not that there are none, and don't "
        "suggest a larger radius"
    )


def nearest_pois(
    store: Store, category: str, near: str, max_km: float = 2.0, limit: int = 10
) -> PoiResult:
    base = CATEGORY_ALIASES.get(category, category)
    if base not in store.poi_nations:
        raise ValueError(f"Unknown category {category!r}; choose from {categories(store)}")
    if not 0 < max_km <= MAX_KM:
        raise ValueError(f"max_km is a radius of up to {MAX_KM} km, and more than 0")
    origin, label, nation = resolve_point(store, near)
    pois, within = [], 0
    if base in store.poi_trees:
        at = to_bng(origin.lon, origin.lat)
        tree, df = store.poi_trees[base]
        within = int(tree.query_ball_point(at, max_km * 1000, return_length=True))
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
    missing = nation not in store.poi_nations[base]
    return PoiResult(
        category=category,
        origin=origin,
        origin_label=label,
        max_km=max_km,
        within=within,
        not_covered=nation if missing else None,
        note=_not_covered_note(store, base, nation, across=within > 0) if missing else None,
        pois=pois,
    )
