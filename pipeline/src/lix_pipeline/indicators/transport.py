"""Bus service near homes, and the stops that the timetable files know nothing of (#540)."""

import numpy as np
import polars as pl
from scipy.spatial import cKDTree

from lix_pipeline.indicators.common import nearby_max

# A stop belongs to the council of the nearest small area, when one is this close: in a build
# of some nations only, the stops of the others belong to none
COUNCIL_WITHIN_M = 5_000.0
# A council has no timetable when buses call at fewer than a tenth of its stops. On 24
# November 2026 they called at none of Shetland's 929, whose operators are not in the Bus Open
# Data Service, and at 42% to 100% in every other council. Under 100 stops say nothing
MIN_STOPS = 100
MIN_SERVED = 0.1


def stops_served(naptan: pl.DataFrame, bods_gtfs: pl.DataFrame, geo: pl.DataFrame) -> pl.DataFrame:
    """Great Britain's bus stops (NaPTAN is the only list of stops apart from a timetable)
    with their council and whether a bus calls there in the daytime of the reference day."""
    stops = naptan.filter(
        (pl.col("mode") == "bus") & pl.col("x").is_finite() & pl.col("y").is_finite()
    )
    areas = geo.select("lad_cd", "lad_nm", "pwc_x", "pwc_y").drop_nulls()
    away, at = cKDTree(areas.select("pwc_x", "pwc_y").to_numpy()).query(
        stops.select("x", "y").to_numpy(), distance_upper_bound=COUNCIL_WITHIN_M
    )
    near = np.isfinite(away)
    return stops.filter(pl.Series(near, dtype=pl.Boolean)).select(
        "atco_code",
        "locality",
        areas["lad_cd"].gather(at[near]),
        areas["lad_nm"].gather(at[near]),
        pl.col("atco_code").is_in(bods_gtfs["stop_id"].implode()).alias("served"),
    )


def councils_without_timetable(stops: pl.DataFrame) -> pl.DataFrame:
    """The councils at next to none of whose ``stops`` (see ``stops_served``) a bus calls:
    their buses are missing from the files, and a count of them would say 0."""
    return (
        stops.group_by("lad_cd", "lad_nm")
        .agg(pl.len().alias("stops"), pl.col("served").mean().alias("share"))
        .filter((pl.col("stops") >= MIN_STOPS) & (pl.col("share") < MIN_SERVED))
        .sort("lad_cd")
    )


def without_timetable(ctx) -> pl.Expr:
    """True of an area (``lsoa21cd``) whose council has no timetable."""
    stops = stops_served(ctx.staged("naptan"), ctx.staged("bods_gtfs"), ctx.geo)
    councils = councils_without_timetable(stops)
    areas = ctx.geo.join(councils, on="lad_cd", how="semi")["lsoa21cd"]
    return pl.col("lsoa21cd").is_in(areas.implode())


def bus_frequency(ctx, radius_m: float) -> pl.DataFrame:
    """Buses an hour at the busiest stop near homes, 0 with none in reach; not available in a
    council without a timetable, where 23 of Shetland's 31 areas read 0 (#540)."""
    df = nearby_max(ctx, slug="bods_gtfs", column="per_hour", radius_m=radius_m)
    unknown = without_timetable(ctx)
    return df.with_columns(
        pl.when(unknown).then(None).otherwise(pl.col("value")).alias("value"),
        pl.when(unknown).then(pl.lit("not_available")).otherwise(pl.lit("ok")).alias("quality"),
    )
