"""A new edition of a timetable is read before it takes the last one's place (#528).

A timetable can arrive whole, with sound checksums, and lack a part of a country's buses.
BODS's file for Great Britain of 24 December 2026 had no stop times for a third of its
trips. The same day's file for Wales had no Arriva Wales, whose timetables ended at New
Year: the file was sound, but a pack built from it says that Bangor has no buses. Trips
and totals hide both: the first file listed more trips than the one before it, and Ipswich
Buses, gone from it too, is one departure in 450.

So the departures of the two editions are set against each other place by place, and the
new one is refused where a place loses more than a quarter. The company that went is
named, but does not decide: a network that changes hands is no gap in the file.
"""

import functools
from collections.abc import Callable
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

from lix_core.log import setup_logging
from lix_core.paths import data_dir
from lix_pipeline.fetch.http import Check
from lix_pipeline.fetch.outage import IncompleteEdition

logger = setup_logging("fetch.timetables")

# A place is a square of 20 km with at least this many departures from its stops between
# 07:00 and 19:00, about those of a small town. In two whole editions seven weeks apart
# the place that lost most kept 95% (Scotland, 78 places) and 97% (Ireland, 32), and the
# file of 12 November kept 93% or more in all of Great Britain's 446 places between 17 and 24
# November and 8 December. A week on, where Nottingham City Transport's timetable ended, one
# kept 35%; with a third of the stop times gone, 346 kept less than three quarters.
PLACE_M = 20_000
MIN_DEPARTURES = 1_000
KEPT_SHARE = 0.75
# A company of that size that kept less than half is named
KEPT_COMPANY_SHARE = 0.5
NAMED = 5
# What an edition that is taken may lose without a word in the refresh's log
QUIET_COMPANY = 10_000
QUIET_SHARE = 0.9

# Departures by stop, departures by company, and the stops a trip calls at
Edition = tuple[pl.DataFrame, dict[str, int], float]


def timetable_check(slug: str) -> Check | None:
    """The check a new edition of ``slug`` passes before it replaces the last one: called
    with the folder of the new edition and the folder of the last (None: none on disk, or
    not to be compared). None for a source that is no timetable."""
    from lix_pipeline.stage.transport import gtfs_edition, is_gtfs, is_txc, txc_edition

    if is_gtfs(slug):
        return functools.partial(check_edition, slug, gtfs_edition)
    if is_txc(slug):
        return functools.partial(check_edition, slug, txc_edition)
    return None


def check_edition(
    slug: str, read: Callable[[Path], Edition], new: Path, last: Path | None
) -> list[str]:
    """Raise ``IncompleteEdition`` when ``new`` lacks stop times, or lacks more than a
    quarter of a place's departures in ``last``. Returns what else it has less of, for a
    person to read before the data goes out."""
    from lix_pipeline.stage.transport import _trips_on

    try:
        edition = read(new)
        if last is None:
            logger.info(f"[{slug}] Not compared with an edition before it")
            return ["not compared with an edition before it"]
        try:
            before = read(last)
        except IncompleteEdition as e:
            logger.warning(f"[{slug}] Not compared, the edition on disk is incomplete: {e}")
            return [f"not compared, the edition before it was incomplete: {e}"]
    finally:
        # Kept by folder and day, and the folder is about to hold another edition
        _trips_on.cache_clear()
    stops, stops_before = edition[0], before[0]
    places = places_kept(stops_before, stops)
    lost = places.filter(pl.col("after") < KEPT_SHARE * pl.col("before"))
    gone = _some(companies_gone(before[1], edition[1]))
    if lost.is_empty():
        if gone:
            logger.warning(
                f"[{slug}] No place loses its buses, but these companies lost more than half "
                f"of theirs (has another taken them over?): {gone}"
            )
        return losses(before, edition)
    raise IncompleteEdition(
        f"{slug}: the new edition has {stops['departures'].sum():,} daytime departures on "
        f"{_day(stops)}, the last one {stops_before['departures'].sum():,} on "
        f"{_day(stops_before)}, and {lost.height} of {places.height} places lose more than a "
        f"quarter of theirs: {_names(lost)}. "
        + (f"Companies that lost more than half: {gone}. " if gone else "")
        + "The last edition is kept. If the buses are really gone, take the new one with "
        f"`lix fetch --slug {slug} --force`."
    )


def places_kept(before: pl.DataFrame, after: pl.DataFrame) -> pl.DataFrame:
    """The places of ``before`` (``x``, ``y`` and ``departures`` by stop) with their
    departures in both editions, the greatest loss first; ``x`` and ``y`` are the middle of
    the departures. A stop without a place on the map is left out."""
    placed = pl.col("x").is_finite() & pl.col("y").is_finite()
    square = [(pl.col(c) // PLACE_M).cast(pl.Int64).alias(f"square_{c}") for c in ("x", "y")]
    weight = pl.col("departures")
    old = (
        before.filter(placed)
        .group_by(square)
        .agg(
            weight.sum().alias("before"),
            *[((pl.col(c) * weight).sum() / weight.sum()).alias(c) for c in ("x", "y")],
        )
    )
    new = after.filter(placed).group_by(square).agg(weight.sum().alias("after"))
    return (
        old.filter(pl.col("before") >= MIN_DEPARTURES)
        .join(new, on=["square_x", "square_y"], how="left")
        .with_columns(pl.col("after").fill_null(0))
        .sort(pl.col("before") - pl.col("after"), "x", "y", descending=[True, False, False])
    )


def companies_gone(
    before: dict[str, int], after: dict[str, int], at_least: int = MIN_DEPARTURES
) -> list[str]:
    """The companies that kept less than half of their departures, the largest first."""
    gone = [
        (n, name, after.get(name, 0))
        for name, n in before.items()
        if n >= at_least and after.get(name, 0) < KEPT_COMPANY_SHARE * n
    ]
    gone.sort(key=lambda g: (-g[0], g[1]))
    return [f"{name} ({n:,} to {left:,})" for n, name, left in gone]


def losses(before: Edition, after: Edition) -> list[str]:
    """What an edition has less of although no place loses a quarter. A large company is no
    fifth of London, and every bus of a country may stop at three stops in four."""
    out = []
    old, new = (int(e[0]["departures"].sum()) for e in (before, after))
    if new < QUIET_SHARE * old:
        out.append(f"daytime departures fall by {1 - new / old:.0%} ({old:,} to {new:,})")
    if after[2] < QUIET_SHARE * before[2]:
        out.append(
            f"stops per trip fall by {1 - after[2] / before[2]:.0%} "
            f"({before[2]:.1f} to {after[2]:.1f})"
        )
    if gone := companies_gone(before[1], after[1], QUIET_COMPANY):
        out.append(f"companies that lose more than half of their departures: {', '.join(gone)}")
    return out


def _names(lost: pl.DataFrame) -> str:
    """The councils of the places, by the small area whose centre is nearest; the map
    reference where no geography is staged yet."""
    path = data_dir("staged") / "geo_lsoa.parquet"
    points = lost.select("x", "y").rows()
    if not path.exists():
        return _some([f"{x:.0f},{y:.0f}" for x, y in points])
    geo = pl.read_parquet(path, columns=["lad_nm", "pwc_x", "pwc_y"]).drop_nulls()
    at, councils = geo.select("pwc_x", "pwc_y").to_numpy(), geo["lad_nm"].to_list()
    nearest = (councils[int(np.argmin(((at - p) ** 2).sum(axis=1)))] for p in points)
    return _some(list(dict.fromkeys(nearest)))


def _some(names: list[str]) -> str:
    more = f" and {len(names) - NAMED} more" if len(names) > NAMED else ""
    return ", ".join(names[:NAMED]) + more


def _day(stops: pl.DataFrame) -> str:
    day: date | None = stops["reference_day"][0] if stops.height else None
    return f"{day:%-d %B %Y}" if day else "its reference day"
