"""Searchable places from OpenStreetMap, for nations OS Open Names does not cover.

OS Open Names stops at Great Britain, so Northern Ireland's (and later Ireland's)
settlements come from the nation's OpenStreetMap extract: every ``place=*`` node with a
name, typed like the OS places (City, Town, Village, Hamlet, Suburban Area) so the search
ranks them the same way. Irish names come along where mappers have added ``name:ga``.

Licence: derived from OpenStreetMap, © OpenStreetMap contributors, ODbL.
"""

import logging
import re

import geopandas as gpd
import osmium
import polars as pl

from lix_core.codes import active_nations
from lix_core.config import load_nations, load_registry
from lix_core.log import setup_logging
from lix_core.paths import data_dir
from lix_core.text import capital_article
from lix_pipeline.geo.crs import lonlat_to_bng

logger = setup_logging("stage.places_osm")

# OSM place values → the OS Open Names LOCAL_TYPE the search knows
PLACE_TYPES = {
    "city": "City",
    "town": "Town",
    "village": "Village",
    "hamlet": "Hamlet",
    "suburb": "Suburban Area",
    "neighbourhood": "Suburban Area",
    "quarter": "Suburban Area",
}


def _plain(name: str | None) -> str:
    return re.sub(r"[\W_]+", "", name or "").casefold()


def _sound(name: str | None) -> str:
    """A name without what two spellings of it differ in: "Killcullen" and "The Four Roads"
    are "Kilcullen" and "Four Roads" to whoever types them."""
    return re.sub(r"(.)\1+", r"\1", _plain(re.sub(r"^the\s+", "", name or "", flags=re.I)))


def names_of(tags) -> tuple[str, str | None]:
    """The name a place is shown by and the other one it is found by. "Derry/Londonderry"
    is one node with both; elsewhere the second is OpenStreetMap's alternative name
    (Tubbercurry for Tobercurry), unless that only spells the first or the Irish name
    another way."""
    shown, _, second = (tags.get("name:en") or tags["name"]).partition("/")
    others = [second, *(tags.get("alt_name:en") or tags.get("alt_name") or "").split(";")]
    known = {_plain(shown), _plain(tags.get("name:ga")), ""}
    # A house number and a remark ("Known locally as 'Stanley's'") have been tagged as
    # names, too
    names = [n.strip() for n in others if not re.match(r"\s*(\d+\s*$|known )", n, re.I)]
    alt = next((n for n in names if _plain(n) not in known), None)
    return shown.strip(), alt


def without_taken_names(places: pl.DataFrame) -> pl.DataFrame:
    """The places without the other names from OpenStreetMap that are another place's own,
    in any nation: "Drumcondra" is a suburb of Dublin before it is Drumconrath in Meath, and
    "Downies" a village of Aberdeenshire before it is Downings in Donegal. A city keeps
    its own: "Londonderry" is Derry before it is a suburb of Sandwell; a town does not:
    "Crossroads" is five places before it is Falcarragh."""
    holders: dict[str, set[str]] = {}
    for place, name in places.select("place_id", "name").iter_rows():
        holders.setdefault(_sound(name), set()).add(place)
    kept = [
        None
        if alt
        and place.startswith("osm:")
        and kind != "City"
        and holders.get(_sound(alt), set()) - {place}
        else alt
        for place, kind, alt in places.select("place_id", "place_type", "name_alt").iter_rows()
    ]
    return places.with_columns(name_alt=pl.Series(kept, dtype=pl.Utf8))


class _PlaceNodes(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []

    def node(self, n):
        kind = PLACE_TYPES.get(n.tags.get("place", ""))
        name = n.tags.get("name")
        if not kind or not name or not n.location.valid():
            return
        shown, alt = names_of(n.tags)
        self.rows.append(
            {
                "osm_id": n.id,
                "name": shown,
                "name_alt": alt,
                "name_ga": n.tags.get("name:ga"),
                "place_type": kind,
                "lon": n.location.lon,
                "lat": n.location.lat,
            }
        )


def places_from_pbf(pbf) -> pl.DataFrame:
    """Every named place node of an extract: osm_id, its names, place_type, lon, lat."""
    handler = _PlaceNodes()
    handler.apply_file(str(pbf))
    schema = {
        "osm_id": pl.Int64,
        "name": pl.Utf8,
        "name_alt": pl.Utf8,
        "name_ga": pl.Utf8,
        "place_type": pl.Utf8,
        "lon": pl.Float64,
        "lat": pl.Float64,
    }
    return pl.DataFrame(handler.rows, schema=schema)


def extracts_for(nation: str) -> list:
    """The fetched ``osm_*`` extracts covering ``nation``."""
    out = []
    for slug, spec in load_registry().items():
        if slug.startswith("osm_") and nation in spec.coverage:
            pbf = data_dir("raw") / slug / f"{slug}.pbf"
            if pbf.exists():
                out.append(pbf)
    return out


# A town's point at its harbour can lie off the outline drawn at the shore: Carrickfergus
# by 28 m, Buncrana by 669 (#415). A place this close to a council is in it
OFFSHORE_M = 1_000.0
# The small areas' outlines follow the shore more closely: the farthest place stands 68 m off
OFF_AREA_M = 200.0


def council_of(
    df: pl.DataFrame,
    nation: str,
    neighbours: tuple[str, ...] = (),
    offshore_m: float = OFFSHORE_M,
) -> pl.DataFrame:
    """Per place, the ``local_authority`` its point lies in, from the nation's upper-tier
    polygons, or the nearest one within ``offshore_m``; and whether it is ``abroad``: in a
    council of one of the ``neighbours`` that share the extract, or nearest to one. A
    village over the border is within a kilometre of a council too, and is not its."""
    import pandas as pd

    from lix_pipeline.geo.boundaries import upper_polygons

    polygons = pd.concat(
        upper_polygons(n)[["lad_nm", "geometry"]].assign(nation=n) for n in (nation, *neighbours)
    )
    pts = gpd.GeoDataFrame(
        {"_row": range(df.height)},
        geometry=gpd.points_from_xy(df["x"].to_numpy(), df["y"].to_numpy()),
        crs=polygons.crs,
    )
    inside = gpd.sjoin(pts, polygons, predicate="within")
    # The distance to a council's whole outline is slow to take: for the strays alone
    strays = pts[~pts["_row"].isin(inside["_row"])]
    hit = pd.concat([inside, gpd.sjoin_nearest(strays, polygons, max_distance=offshore_m)])
    # A point on a border is in, or nearest to, both sides: the nation's own first
    hit = hit.assign(_other=hit["nation"] != nation).sort_values(["_row", "_other"], kind="stable")
    hit = hit.drop_duplicates("_row").set_index("_row").reindex(range(df.height))
    found = pl.from_pandas(hit[["lad_nm", "nation"]].reset_index(drop=True)).cast(pl.Utf8)
    own = pl.col("nation") == nation
    return found.select(
        pl.when(own).then("lad_nm").alias("local_authority"),
        (~own).fill_null(False).alias("abroad"),
    )


# A place takes the district of the nearest live postcode this close (a village centre
# is rarely more than a few hundred metres from one)
DISTRICT_WITHIN_M = 3_000.0


def nearest_district(places: pl.DataFrame, nation: str) -> pl.Series:
    """The postcode district (outward code) of the live postcode nearest each place, for
    a nation with postcodes in the NSPL (Northern Ireland); null elsewhere and beyond
    ``DISTRICT_WITHIN_M``. OS Open Names gives Great Britain's places theirs (#211)."""
    import numpy as np
    from scipy.spatial import cKDTree

    from lix_pipeline.geo.nspl import load_nspl

    empty = pl.Series("postcode_district", [None] * places.height, dtype=pl.Utf8)
    if nation != "N" or places.height == 0:
        return empty
    pcs = (
        load_nspl(nations=(nation,), live_only=True)
        .select("postcode", "east1m", "north1m")
        .drop_nulls()
        .collect()
    )
    if pcs.height == 0:
        return empty
    tree = cKDTree(np.column_stack([pcs["east1m"].to_numpy(), pcs["north1m"].to_numpy()]))
    dist, idx = tree.query(
        np.column_stack([places["x"].to_numpy(), places["y"].to_numpy()]),
        distance_upper_bound=DISTRICT_WITHIN_M,
    )
    outward = pcs["postcode"].str.split(" ").list.first().to_list()
    return pl.Series(
        "postcode_district",
        [outward[i] if np.isfinite(d) else None for d, i in zip(dist, idx, strict=True)],
        dtype=pl.Utf8,
    )


def under_their_areas(places: pl.DataFrame, areas: pl.DataFrame) -> pl.DataFrame:
    """``places`` with the council, the nation and the postcode district of their small area
    for those from OpenStreetMap: the councils' outlines put Tullyhommon, a hamlet of
    Fermanagh on the border, in Donegal (#415). ``areas``: ``lsoa21cd``, ``lad_nm``,
    ``nation``."""
    names = {code: spec.name for code, spec in load_nations().nations.items()}
    home = areas.select(
        "lsoa21cd", pl.col("lad_nm").alias("_council"), pl.col("nation").alias("_nation")
    )
    from_osm = pl.col("place_id").str.starts_with("osm:") & pl.col("_council").is_not_null()

    def ours(value: pl.Expr, column: str) -> pl.Expr:
        return pl.when(from_osm).then(value).otherwise(column).alias(column)

    return (
        places.join(home, on="lsoa21cd", how="left", maintain_order="left")
        .with_columns(nearest_district(places, "N").alias("_district"))
        .with_columns(
            ours(pl.col("_council"), "local_authority"),
            ours(pl.col("_nation").replace_strict(names, default=None), "country"),
            ours(pl.when(pl.col("_nation") == "N").then("_district"), "postcode_district"),
        )
        .drop("_council", "_nation", "_district")
    )


def osm_places(nation: str) -> pl.DataFrame:
    """Places of ``nation`` in the shape of ``stage_places``' OS Open Names rows."""
    pbfs = extracts_for(nation)
    if not pbfs:
        raise FileNotFoundError(f"No OpenStreetMap extract fetched for nation {nation}")
    frames = [places_from_pbf(p) for p in pbfs]
    df = pl.concat(frames).unique("osm_id", keep="first", maintain_order=True)
    x, y = lonlat_to_bng(df["lon"], df["lat"])
    df = df.with_columns(x=x, y=y)
    country = load_nations().nations[nation].name
    sharing = {
        n for n in load_nations().nations if n != nation and set(extracts_for(n)) & set(pbfs)
    }
    # Without the neighbour's councils a village over the border reads as one offshore
    alone = sharing - set(active_nations())
    df = df.with_columns(
        council_of(df, nation, tuple(sorted(sharing - alone)), 0.001 if alone else OFFSHORE_M)
    )
    # Places over the border carry no council of this nation: the neighbour lists them
    nowhere = df.filter(pl.col("local_authority").is_null() & ~pl.col("abroad"))
    if nowhere.height:
        kinds = nowhere["place_type"].value_counts(sort=True).rows()
        towns = nowhere.filter(pl.col("place_type").is_in(["City", "Town"]))["name"].to_list()
        logger.log(
            logging.WARNING if towns else logging.INFO,
            f"{nation}: in no council, dropped: {', '.join(f'{n} {k}' for k, n in kinds)}"
            + (f"; among them {', '.join(towns)}" if towns else ""),
        )
    df = df.filter(pl.col("local_authority").is_not_null())
    out = df.select(
        pl.concat_str([pl.lit("osm:"), pl.col("osm_id").cast(pl.Utf8)]).alias("place_id"),
        capital_article(pl.col("name")),
        capital_article(pl.col("name_alt")),
        pl.lit(None, pl.Utf8).alias("name_cy"),
        pl.lit(None, pl.Utf8).alias("name_gd"),
        capital_article(pl.col("name_ga")),
        "place_type",
        "x",
        "y",
        pl.lit(None, pl.Utf8).alias("postcode_district"),
        "local_authority",
        pl.lit(None, pl.Utf8).alias("region"),
        pl.lit(country).alias("country"),
        "lon",
        "lat",
    )
    logger.info(f"{nation}: {out.height:,} OpenStreetMap places ({len(pbfs)} extract(s))")
    return out
