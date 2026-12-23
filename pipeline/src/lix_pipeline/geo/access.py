"""Access to points of interest (GPs, schools, pubs, ...) from where people live.

Origins are home points (NSPL small-user postcodes in the UK, building centroids in
Ireland; see ``stage_homes``), so an area's figure is the average experience of its
homes rather than of one centroid. Distances are
straight-line in British National Grid metres; walking-network routing comes later.

For each origin we compute:

- ``nearest_m``: distance to the nearest POI
- ``count``: POIs within ``radius_m``
- ``score``: a distance-decayed count, ``Σ exp(-d²/2σ²)`` over POIs within the radius,
  squashed to 0–1 with ``log1p(score) / log1p(cap)`` so the 20th pub adds less than the 2nd
"""

import numpy as np
import polars as pl
from scipy.spatial import cKDTree


def poi_access(
    origins: pl.DataFrame,
    pois: pl.DataFrame,
    radius_m: float,
    sigma_m: float | None = None,
    cap: float = 10.0,
    weight: str | None = None,
    origin_xy: tuple[str, str] = ("east1m", "north1m"),
    poi_xy: tuple[str, str] = ("x", "y"),
    by: str = "lsoa21cd",
    max_nearest_m: float = 50_000,
    beyond_m: float | None = None,
) -> pl.DataFrame:
    """Per-``by`` group means of nearest distance, count within radius and access score.

    ``weight`` scales each POI's contribution (e.g. a quality multiplier for a school
    or the number of nursery places). ``sigma_m`` defaults to half the radius. A home
    with nothing within ``max_nearest_m`` counts as ``beyond_m`` away (the cap itself by
    default); ``share_capped`` is the share of homes that are (#213).
    """
    beyond = max_nearest_m if beyond_m is None else beyond_m
    sigma = sigma_m if sigma_m is not None else radius_m / 2
    ox, oy = origin_xy
    px, py = poi_xy
    pois = pois.filter(pl.col(px).is_not_null() & pl.col(py).is_not_null())
    origins = origins.filter(pl.col(ox).is_not_null() & pl.col(oy).is_not_null())
    o_xy = np.column_stack([origins[ox].to_numpy(), origins[oy].to_numpy()]).astype(float)
    n = len(o_xy)

    if pois.height == 0:
        nearest = np.full(n, np.nan if beyond_m is None else beyond_m)
        capped = np.ones(n, dtype=bool)
        count = np.zeros(n)
        score = np.zeros(n)
    else:
        p_xy = np.column_stack([pois[px].to_numpy(), pois[py].to_numpy()]).astype(float)
        w = pois[weight].to_numpy().astype(float) if weight else np.ones(len(p_xy))
        poi_tree = cKDTree(p_xy)

        nearest, _ = poi_tree.query(o_xy, k=1, distance_upper_bound=max_nearest_m)
        # A home with nothing within the search cap is at least the cap away: it counts as
        # the cap in the area's mean, so an area whose homes mostly have nothing in reach
        # reads as far, not as the few homes that do
        capped = np.isinf(nearest)
        nearest = np.where(capped, beyond, nearest)

        pairs = cKDTree(o_xy).sparse_distance_matrix(
            poi_tree, max_distance=radius_m, output_type="coo_matrix"
        )
        decay = np.exp(-(pairs.data**2) / (2 * sigma**2)) * w[pairs.col]
        count = np.bincount(pairs.row, minlength=n).astype(float)
        raw = np.bincount(pairs.row, weights=decay, minlength=n)
        score = np.minimum(np.log1p(raw) / np.log1p(cap), 1.0)

    per_origin = pl.DataFrame(
        {
            by: origins[by],
            "nearest_m": nearest,
            "count": count,
            "score": score,
            "capped": capped,
        },
        nan_to_null=True,
    )
    return (
        per_origin.group_by(by)
        .agg(
            pl.col("nearest_m").mean(),
            pl.col("count").mean(),
            pl.col("score").mean(),
            (pl.col("count") > 0).mean().alias("share_with_any"),
            pl.col("capped").mean().alias("share_capped"),
            pl.len().alias("n_origins"),
        )
        .sort(by)
    )


def _xy(df: pl.DataFrame, cols: tuple[str, str]) -> np.ndarray:
    return np.column_stack([df[cols[0]].to_numpy(), df[cols[1]].to_numpy()]).astype(float)


def nearest_attr(
    origins: pl.DataFrame,
    pois: pl.DataFrame,
    value: str,
    max_m: float,
    origin_xy: tuple[str, str] = ("east1m", "north1m"),
    poi_xy: tuple[str, str] = ("x", "y"),
    by: str = "lsoa21cd",
) -> pl.DataFrame:
    """The nearest point's ``value`` for each home with one within ``max_m``, as the
    per-area mean over those homes, with ``share_with_any`` (the share of homes that
    have one) and ``n_origins``. A home with none in reach has no value: the class of a
    bathing water 40 km away says nothing about the one on the doorstep. Nor does a home
    whose nearest point has no value (a bathing water not yet classified): it does not
    take a farther one's (454 English areas did, v0.7.0 release pass)."""
    ox, oy = origin_xy
    pois = pois.filter(pl.col(poi_xy[0]).is_not_null() & pl.col(poi_xy[1]).is_not_null())
    origins = origins.filter(pl.col(ox).is_not_null() & pl.col(oy).is_not_null())
    n = origins.height
    vals = np.full(n, np.nan)
    if pois.height:
        dist, idx = cKDTree(_xy(pois, poi_xy)).query(
            _xy(origins, origin_xy), k=1, distance_upper_bound=max_m, workers=-1
        )
        hit = np.isfinite(dist)
        vals[hit] = pois[value].cast(pl.Float64).fill_null(np.nan).to_numpy()[idx[hit]]
    per_origin = pl.DataFrame({by: origins[by], "value": vals}, nan_to_null=True)
    return (
        per_origin.group_by(by)
        .agg(
            pl.col("value").mean(),
            pl.col("value").is_not_null().mean().alias("share_with_any"),
            pl.len().alias("n_origins"),
        )
        .sort(by)
    )


def sum_within(
    origins: pl.DataFrame,
    pois: pl.DataFrame,
    radius_m: float,
    weight: str | None = None,
    per_km2: bool = False,
    origin_xy: tuple[str, str] = ("east1m", "north1m"),
    poi_xy: tuple[str, str] = ("x", "y"),
    by: str = "lsoa21cd",
    chunk: int = 200_000,
) -> pl.DataFrame:
    """The per-area mean, over homes, of the points within ``radius_m`` (their ``weight``
    summed when given; per km² of the disc with ``per_km2``), undecayed.

    Unweighted, it counts with ``query_ball_point(return_length=True)``, which keeps no
    pairs: junctions or 50 m cycleway samples within 1 km of five million homes would be
    over a billion pairs in ``poi_access``'s distance matrix. Weighted sums (spill hours
    of storm overflows, a sparse table) build the pairs in batches of homes."""
    ox, oy = origin_xy
    pois = pois.filter(pl.col(poi_xy[0]).is_not_null() & pl.col(poi_xy[1]).is_not_null())
    origins = origins.filter(pl.col(ox).is_not_null() & pl.col(oy).is_not_null())
    o_xy = _xy(origins, origin_xy)
    total = np.zeros(len(o_xy))
    if pois.height:
        tree = cKDTree(_xy(pois, poi_xy))
        if weight is None:
            total = tree.query_ball_point(o_xy, r=radius_m, return_length=True, workers=-1)
            total = total.astype(float)
        else:
            w = pois[weight].fill_null(0).to_numpy().astype(float)
            for start in range(0, len(o_xy), chunk):
                block = o_xy[start : start + chunk]
                pairs = cKDTree(block).sparse_distance_matrix(
                    tree, max_distance=radius_m, output_type="coo_matrix"
                )
                total[start : start + len(block)] = np.bincount(
                    pairs.row, weights=w[pairs.col], minlength=len(block)
                )
    if per_km2:
        total = total / (np.pi * radius_m**2 / 1e6)
    per_origin = pl.DataFrame({by: origins[by], "value": total})
    return per_origin.group_by(by).agg(pl.col("value").mean(), pl.len().alias("n_origins")).sort(by)


def residential_postcodes(*extra: str) -> pl.DataFrame:
    """Home points of the active nations with their coordinates in the working CRS: the
    staged ``homes`` table (UK postcodes, Irish building centroids; ``stage_homes``), whose
    ``home_id`` is returned as ``postcode``, or, before it exists, the live small-user
    postcodes of the NSPL directly.

    ``extra`` names further columns to keep (``"lat"``, ``"long"``).
    """
    from lix_core.codes import active_nations, nation_of
    from lix_core.paths import data_dir

    homes = data_dir("staged") / "homes.parquet"
    if homes.exists():
        return (
            pl.scan_parquet(homes)
            .filter(pl.col("nation").is_in(list(active_nations())))
            .select(pl.col("home_id").alias("postcode"), "lsoa21cd", "east1m", "north1m", *extra)
            .collect()
        )
    path = data_dir("staged") / "nspl.parquet"
    # usrtypind 0 = small user (<25 items of mail a day), i.e. mostly residential
    return (
        pl.scan_parquet(path)
        .filter(
            pl.col("live")
            & (pl.col("usrtypind") == "0")
            & nation_of("ctry_cd").is_in(list(active_nations()))
            & pl.col("lsoa21cd").is_not_null()
            & pl.col("east1m").is_not_null()
        )
        .select("postcode", "lsoa21cd", "east1m", "north1m", *extra)
        .collect()
    )


# Practices of one health centre, or schools of one campus, are one place: every one within
# this many metres of the one that is nearest
SAME_PLACE_M = 10.0


def nearby_mean(
    origins: pl.DataFrame,
    pois: pl.DataFrame,
    value: str,
    radius_m: float,
    sigma_m: float | None = None,
    origin_xy: tuple[str, str] = ("east1m", "north1m"),
    poi_xy: tuple[str, str] = ("x", "y"),
    by: str = "lsoa21cd",
) -> pl.DataFrame:
    """Per-``by`` mean of a POI attribute (e.g. schools' results) near each origin.

    Each origin averages ``value`` over the POIs within ``radius_m``, weighted by a
    Gaussian decay with distance (``sigma_m``, default half the radius); with none in
    range it takes the plain mean of the nearest place's POIs: the nearest one and those
    within ``SAME_PLACE_M`` of it, as one alone was whichever the file named first (#317).
    Of two places exactly as near it takes the western one, then the southern. Origins are
    then averaged per ``by``.
    """
    sigma = sigma_m if sigma_m is not None else radius_m / 2
    ox, oy = origin_xy
    px, py = poi_xy
    pois = pois.filter(
        pl.col(px).is_not_null() & pl.col(py).is_not_null() & pl.col(value).is_not_null()
    ).sort(px, py)
    origins = origins.filter(pl.col(ox).is_not_null() & pl.col(oy).is_not_null())
    o_xy = np.column_stack([origins[ox].to_numpy(), origins[oy].to_numpy()]).astype(float)
    p_xy = np.column_stack([pois[px].to_numpy(), pois[py].to_numpy()]).astype(float)
    v = pois[value].to_numpy().astype(float)
    tree = cKDTree(p_xy)
    pairs = cKDTree(o_xy).sparse_distance_matrix(
        tree, max_distance=radius_m, output_type="coo_matrix"
    )
    w = np.exp(-(pairs.data**2) / (2 * sigma**2))
    num = np.bincount(pairs.row, weights=w * v[pairs.col], minlength=len(o_xy))
    den = np.bincount(pairs.row, weights=w, minlength=len(o_xy))
    mean = num / np.where(den > 0, den, 1)
    far = np.flatnonzero(den == 0)
    distance, _ = tree.query(o_xy[far], k=1)
    # The millimetre is for rounding; the first of a tie is the western one (sorted above)
    nearest = [min(tied) for tied in tree.query_ball_point(o_xy[far], distance + 0.001)]
    at_place = np.array([np.sort(v[p]).mean() for p in tree.query_ball_point(p_xy, SAME_PLACE_M)])
    mean[far] = at_place[nearest]
    per_origin = pl.DataFrame({by: origins[by], "mean": mean}, nan_to_null=True)
    return per_origin.group_by(by).agg(pl.col("mean").mean().alias("value")).sort(by)


def nearby_max(
    origins: pl.DataFrame,
    pois: pl.DataFrame,
    value: str,
    radius_m: float,
    origin_xy: tuple[str, str] = ("east1m", "north1m"),
    poi_xy: tuple[str, str] = ("x", "y"),
    by: str = "lsoa21cd",
) -> pl.DataFrame:
    """Per-``by`` mean of the largest ``value`` among POIs within ``radius_m`` of each
    origin (0 with none in range): e.g. departures an hour at the busiest stop nearby."""
    ox, oy = origin_xy
    px, py = poi_xy
    pois = pois.filter(pl.col(px).is_not_null() & pl.col(value).is_not_null())
    origins = origins.filter(pl.col(ox).is_not_null() & pl.col(oy).is_not_null())
    o_xy = np.column_stack([origins[ox].to_numpy(), origins[oy].to_numpy()]).astype(float)
    p_xy = np.column_stack([pois[px].to_numpy(), pois[py].to_numpy()]).astype(float)
    v = pois[value].to_numpy().astype(float)
    pairs = cKDTree(o_xy).sparse_distance_matrix(
        cKDTree(p_xy), max_distance=radius_m, output_type="coo_matrix"
    )
    best = np.zeros(len(o_xy))
    np.maximum.at(best, pairs.row, v[pairs.col])
    per_origin = pl.DataFrame({by: origins[by], "best": best})
    return per_origin.group_by(by).agg(pl.col("best").mean().alias("value")).sort(by)


def nearest_k_mean(
    origins: pl.DataFrame,
    pois: pl.DataFrame,
    value: str,
    k: int,
    sigma_m: float,
    max_m: float,
    origin_xy: tuple[str, str] = ("east1m", "north1m"),
    poi_xy: tuple[str, str] = ("x", "y"),
    by: str = "lsoa21cd",
) -> pl.DataFrame:
    """Per-``by`` mean of a POI attribute over each origin's ``k`` nearest POIs.

    Nearer POIs count more (Gaussian weights with ``sigma_m``); POIs beyond ``max_m`` are
    ignored unless none is that close, when the single nearest is used. POIs as near as
    the last one taken count too: of schools on one site the file's order chose which was
    the ``k``-th (#485). Unlike counting
    POIs in a radius, a remote home with one good school nearby scores as well as a
    city home with ten.
    """
    ox, oy = origin_xy
    px, py = poi_xy
    pois = pois.filter(pl.col(px).is_not_null() & pl.col(value).is_not_null())
    origins = origins.filter(pl.col(ox).is_not_null() & pl.col(oy).is_not_null())
    o_xy = np.column_stack([origins[ox].to_numpy(), origins[oy].to_numpy()]).astype(float)
    p_xy = np.column_stack([pois[px].to_numpy(), pois[py].to_numpy()]).astype(float)
    v = pois[value].to_numpy().astype(float)
    tree = cKDTree(p_xy)
    nearest, last = tree.query(o_xy, k=[1, min(k, len(p_xy))])[0].T
    # Nothing close: use the nearest anyway. The millimetre is for rounding
    reach = np.where(nearest <= max_m, np.minimum(last, max_m), nearest) + 0.001
    taken = tree.query_ball_point(o_xy, reach)
    origin = np.repeat(np.arange(len(o_xy)), [len(t) for t in taken])
    poi = np.concatenate(taken).astype(int)
    d2 = ((o_xy[origin] - p_xy[poi]) ** 2).sum(axis=1)
    # Weights relative to the nearest one's, which would be ~0 far beyond sigma
    w = np.exp((nearest[origin] ** 2 - d2) / (2 * sigma_m**2))
    mean = np.bincount(origin, weights=w * v[poi]) / np.bincount(origin, weights=w)
    per_origin = pl.DataFrame({by: origins[by], "mean": mean})
    return per_origin.group_by(by).agg(pl.col("mean").mean().alias("value")).sort(by)
