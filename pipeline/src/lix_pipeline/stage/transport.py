"""DfT Transport Connectivity Metric → 0–100 scores per LSOA.

The LSOA sheet has two title rows above the header ("LSOA21CD", "Employment
(walking)", ..., "Overall"). Scores are relative within England and Wales, not
travel times; DfT advises comparing places of the same urban/rural type.
"""

import functools
import json
import re
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path

import fastexcel
import polars as pl

from lix_core.codes import in_scope
from lix_core.log import setup_logging
from lix_core.paths import data_dir
from lix_pipeline.fetch.outage import IncompleteEdition

logger = setup_logging("stage.transport")


def tcm_column(label: str) -> str:
    """'Employment (walking)' → 'tcm_employment_walking'; 'Overall' → 'tcm_overall'."""
    name = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    return f"tcm_{name}"


def stage_dft_connectivity() -> pl.LazyFrame:
    reader = fastexcel.read_excel(data_dir("raw") / "dft_connectivity" / "dft_connectivity.ods")
    sheet = reader.load_sheet_by_name("LSOA", header_row=2).to_polars()
    code_col = next(c for c in sheet.columns if c.upper().startswith("LSOA"))
    df = (
        sheet.rename(
            {code_col: "lsoa21cd", **{c: tcm_column(c) for c in sheet.columns if c != code_col}}
        )
        .filter(in_scope("lsoa21cd"))
        .with_columns(pl.exclude("lsoa21cd").cast(pl.Float64, strict=False))
    )
    logger.info(f"{df.height:,} LSOAs, {df.width - 1} connectivity scores")
    return df.lazy()


# NaPTAN stop types → mode. Rail: station access area, entrance, platform; metro/tram:
# access area, platform, entrance; bus: on-street stop, bus station bay, coach bay
NAPTAN_MODES = {
    "RLY": "rail",
    "RSE": "rail",
    "RPL": "rail",
    "MET": "metro_tram",
    "PLT": "metro_tram",
    "TMU": "metro_tram",
    "BCT": "bus",
    "BCS": "bus",
    "BCQ": "bus",
    "FER": "ferry",
    "FBT": "ferry",
}

# NaPTAN gives every line outside the national railway a two-letter code, which stands in
# its stops' codes after "ZZ" (9400ZZWSMIN: West Somerset, Minehead). These are run for
# visitors: steam and miniature railways, and two seasonal tramways (#569)
TOURIST_LINES = frozenset({
    "AV",  # Avon Valley
    "BB",  # Bluebell
    "BF",  # Battlefield
    "BK",  # Bo'ness and Kinneil
    "BL",  # Bala Lake
    "BV",  # Bure Valley
    "BW",  # Bodmin and Wenford
    "CA",  # Caledonian
    "CV",  # Churnet Valley
    "CW",  # Cholsey and Wallingford
    "DF",  # Dean Forest
    "DM",  # Dartmoor (Okehampton itself is a national station again)
    "EB",  # Embsay and Bolton Abbey
    "EK",  # East Kent
    "EL",  # East Lancashire
    "EV",  # Ecclesbourne Valley
    "FB",  # Fairbourne
    "FF",  # Ffestiniog
    "GC",  # Great Central
    "GO",  # Great Orme Tramway
    "GR",  # Gloucestershire Warwickshire
    "IW",  # Isle of Wight Steam
    "KD",  # Keith and Dufftown
    "KE",  # Kent and East Sussex
    "KW",  # Keighley and Worth Valley
    "LH",  # Lakeside and Haverthwaite
    "LL",  # Llangollen
    "LW",  # Leadhills and Wanlockhead
    "MH",  # Mid Hants
    "MN",  # Mid Norfolk
    "NN",  # North Norfolk
    "NV",  # Nene Valley
    "NY",  # North Yorkshire Moors
    "PD",  # Paignton and Dartmouth
    "PR",  # Peak Rail
    "RE",  # Ravenglass and Eskdale
    "RH",  # Romney, Hythe and Dymchurch
    "RL",  # Ruislip Lido
    "SD",  # South Devon
    "SL",  # Spa Valley
    "SM",  # Snowdon Mountain
    "SP",  # Strathspey
    "SR",  # Swanage
    "ST",  # Seaton Tramway
    "TL",  # Talyllyn
    "TY",  # South Tynedale
    "VR",  # Vale of Rheidol
    "WD",  # Wensleydale
    "WH",  # Welsh Highland
    "WL",  # Welshpool and Llanfair
    "WS",  # West Somerset
    "WW",  # Wells and Walsingham
})  # fmt: skip
# Metros, trams, airport shuttles and London's cable car, which run every day
DAILY_LINES = frozenset({
    "AL", "AR", "BP", "CR", "DL", "ED", "GL", "GW", "LT", "LU", "MA", "NE", "NO", "SY", "TW",
    "WM",
})  # fmt: skip
# How far apart NaPTAN and the ORR place one station at most (Kirkstall Forge: 333 m)
SAME_STATION_M = 500
# ORR's usage covers the year to March and comes out in December: a station can be open for
# 21 months before it is in there
NEW_STATION_DAYS = 730


def stage_naptan() -> pl.LazyFrame:
    """Active public transport stops in Great Britain with their mode and BNG location.
    Stations are those of the daily network (``_daily_stations``)."""
    df = (
        pl.scan_csv(data_dir("raw") / "naptan" / "naptan.csv", infer_schema=False)
        .filter(pl.col("Status") == "active")
        .select(
            pl.col("ATCOCode").alias("atco_code"),
            pl.col("CommonName").alias("name"),
            pl.col("LocalityName").alias("locality"),
            pl.col("StopType").alias("stop_type"),
            pl.col("StopType").replace_strict(NAPTAN_MODES, default=None).alias("mode"),
            pl.col("Easting").cast(pl.Float64, strict=False).alias("x"),
            pl.col("Northing").cast(pl.Float64, strict=False).alias("y"),
            pl.col("CreationDateTime").str.slice(0, 10).str.to_date(strict=False).alias("since"),
        )
        .filter(pl.col("mode").is_not_null() & pl.col("x").is_not_null())
        .collect()
    )
    orr = pl.read_parquet(data_dir("staged") / "orr_stations.parquet")
    df = _daily_stations(df, orr, _downloaded("naptan")).drop("since")
    from lix_core.codes import active_nations

    if "N" in active_nations():
        df = pl.concat([df, _translink_stations()], how="vertical_relaxed")
    if "I" in active_nations():
        df = pl.concat([df, _nta_stations()], how="vertical_relaxed")
    logger.info(f"{df.height:,} active stops: {dict(df['mode'].value_counts().rows())}")
    return df.lazy()


def _downloaded(slug: str) -> date:
    """The day a raw source was downloaded; without a note of it, that of its newest file."""
    folder = data_dir("raw") / slug
    if (meta := folder / ".meta.json").exists():
        if day := json.loads(meta.read_text()).get("downloaded_at"):
            return date.fromisoformat(day[:10])
    return date.fromtimestamp(max(f.stat().st_mtime for f in folder.iterdir()))


def _daily_stations(stops: pl.DataFrame, orr: pl.DataFrame, today: date) -> pl.DataFrame:
    """``stops`` without the stations nobody can take a daily train from: those of tourist
    lines, and railway stations that the ORR counts no passengers at (closed halts, a
    hoverport). A station that has been in NaPTAN for less than two years stays: ORR's
    figures come later than the first train. Entrances go with their station, because a
    council that exports its list again gives them a new date. A date after ``today``, the
    day of the file, is a mistake and says nothing (a bus stop is of 2106)."""
    line = pl.when(pl.col("atco_code").str.slice(4, 2) == "ZZ").then(
        pl.col("atco_code").str.slice(6, 2)
    )
    stations = stops.filter(pl.col("mode").is_in(["rail", "metro_tram"])).with_columns(line=line)
    unknown = stations.filter(~pl.col("line").is_in(TOURIST_LINES | DAILY_LINES))
    if unknown.height:
        names = unknown.group_by("line").agg(pl.col("name").min()).sort("line").rows()
        logger.warning(
            "Lines that are neither in TOURIST_LINES nor in DAILY_LINES, counted as daily: "
            + ", ".join(f"{code} ({name})" for code, name in names)
        )
    tourist = stations.filter(pl.col("line").is_in(TOURIST_LINES))
    rail = stations.filter(
        (pl.col("mode") == "rail") & ~pl.col("line").is_in(TOURIST_LINES).fill_null(False)
    )
    dated = rail.filter((pl.col("stop_type") == "RLY") & (pl.col("since") <= today))
    new = dated.filter(
        (pl.col("since").max() - pl.col("since")).dt.total_days() <= NEW_STATION_DAYS
    )
    new = new.filter(~_within(new, tourist, SAME_STATION_M))
    uncounted = rail.filter(
        ~_within(rail, orr, SAME_STATION_M) & ~_within(rail, new, SAME_STATION_M)
    )
    logger.info(
        f"Station entries left out: {tourist.height} of tourist lines, {uncounted.height} "
        "where the ORR counts no passengers"
    )
    gone = pl.concat([tourist["atco_code"], uncounted["atco_code"]])
    return stops.filter(~pl.col("atco_code").is_in(gone.implode()))


def _within(points: pl.DataFrame, others: pl.DataFrame, metres: float) -> pl.Series:
    """Whether one of ``others`` lies within ``metres`` of each point."""
    from scipy.spatial import cKDTree

    if points.is_empty() or others.is_empty():
        return pl.Series([False] * points.height, dtype=pl.Boolean)
    distance, _ = cKDTree(others.select("x", "y").to_numpy()).query(
        points.select("x", "y").to_numpy(), distance_upper_bound=metres
    )
    return pl.Series(distance <= metres)


# GTFS route types → the modes the station indicators read
GTFS_MODES = {"0": "metro_tram", "1": "metro_tram", "2": "rail"}


def _nta_stations() -> pl.DataFrame:
    """Ireland's railway and Luas stops from the Transport for Ireland GTFS feed: every
    stop served by a route of type rail (2) or tram (0), through trips and stop times."""
    import duckdb

    from lix_pipeline.stage.geo import lonlat_to_bng

    root = data_dir("raw") / "nta_gtfs"
    con = duckdb.connect()
    sql = f"""
    SELECT DISTINCT st.stop_id, r.route_type
    FROM read_csv('{root / "stop_times.txt"}', all_varchar=true) st
    JOIN read_csv('{root / "trips.txt"}', all_varchar=true) t USING (trip_id)
    JOIN read_csv('{root / "routes.txt"}', all_varchar=true) r USING (route_id)
    WHERE r.route_type IN ('0', '1', '2')
    """
    served = con.execute(sql).pl()
    stops = pl.read_csv(root / "stops.txt", infer_schema=False).select(
        "stop_id",
        pl.col("stop_name").alias("name"),
        pl.col("stop_lon").cast(pl.Float64).alias("lon"),
        pl.col("stop_lat").cast(pl.Float64).alias("lat"),
    )
    df = (
        served.join(stops, on="stop_id", how="inner")
        .with_columns(pl.col("route_type").replace_strict(GTFS_MODES, default=None).alias("mode"))
        .sort((pl.col("mode") == "rail").cast(pl.Int8), descending=True)
        .unique("stop_id", keep="first", maintain_order=True)  # a stop on both counts as rail
    )
    x, y = lonlat_to_bng(df["lon"], df["lat"])
    out = df.select(
        pl.col("stop_id").alias("atco_code"),
        "name",
        pl.lit(None, pl.Utf8).alias("locality"),
        pl.when(pl.col("mode") == "rail")
        .then(pl.lit("RPL"))
        .otherwise(pl.lit("TMU"))
        .alias("stop_type"),
        "mode",
    ).with_columns(pl.Series("x", x), pl.Series("y", y))
    logger.info(f"{out.height:,} railway and Luas stops in Ireland (NTA GTFS)")
    return out


def _translink_stations() -> pl.DataFrame:
    """Northern Ireland's railway stations and halts from the NI Railways TransXChange
    file (NaPTAN stops at Great Britain)."""
    from lix_pipeline.stage.geo import lonlat_to_bng
    from lix_pipeline.stage.txc import txc_stops

    folder = data_dir("raw") / "translink_rail_txc"
    stops = txc_stops(folder)
    x, y = lonlat_to_bng(stops["lon"], stops["lat"])
    out = stops.select(
        pl.col("stop_id").alias("atco_code"),
        "name",
        pl.lit(None, pl.Utf8).alias("locality"),
        pl.lit("RPL").alias("stop_type"),
        pl.lit("rail").alias("mode"),
    ).with_columns(pl.Series("x", x), pl.Series("y", y))
    logger.info(f"{out.height:,} railway stations in Northern Ireland (Translink)")
    return out


# Ofcom output-area columns (residential premises) → our names
OFCOM_COUNTS = {
    "All Premises": "premises",
    "Number of premises with Gigabit availability": "gigabit",
    "Number of premises with SFBB availability": "superfast",
    "Number of premises unable to receive decent broadband from fixed or FWA": "below_uso",
}


def stage_ofcom_broadband() -> pl.LazyFrame:
    """Residential premises able to get gigabit / superfast broadband, summed to LSOA.

    Superfast is 30 Mbit/s or more; "below USO" is premises that can't get a decent
    connection (10 Mbit/s down, 1 up) from fixed lines or fixed wireless.
    """
    from lix_core.codes import active_nations
    from lix_core.config import load_nations
    from lix_pipeline.geo.joins import oa_to_lsoa

    cfg = load_nations().nations
    frames = []
    if any(cfg[n].geo.oa_lookup for n in active_nations()):
        path = next((data_dir("raw") / "ofcom_broadband").glob("**/*fixed_oa_res_coverage*.csv"))
        raw = pl.read_csv(path, infer_schema=False)
        df = raw.select(
            pl.col("output_area").alias("oa21cd"),
            *[
                pl.col(src).cast(pl.Float64, strict=False).alias(dst)
                for src, dst in OFCOM_COUNTS.items()
            ],
        ).filter(in_scope("oa21cd", "oa"))
        per_lsoa = oa_to_lsoa(df, list(OFCOM_COUNTS.values())).with_columns(
            (pl.col(c) / pl.col("premises") * 100).alias(f"{c}_pct")
            for c in ("gigabit", "superfast", "below_uso")
        )
        logger.info(
            f"{per_lsoa.height:,} LSOAs; gigabit available to "
            f"{per_lsoa['gigabit'].sum() / per_lsoa['premises'].sum():.1%} of homes"
        )
        frames.append(per_lsoa)
    if "I" in active_nations():
        frames.append(_comreg_broadband())
    return pl.concat(frames, how="diagonal_relaxed").sort("lsoa21cd").lazy()


def tidy_comreg(comreg: pl.DataFrame, divisions: pl.DataFrame) -> pl.DataFrame:
    """ComReg's gigabit coverage of each Electoral Division → every Small Area of the
    division (``divisions``: ``lsoa21cd`` and ``ED_ID_STR``), in the Ofcom table's shape
    (counts are not published below the division: the shares alone)."""
    by_division = (
        comreg.select(
            pl.col("ED_ID_STR").str.strip_chars().alias("ED_ID_STR"),
            pl.col("Gigabit_Passed_PCT_Public_View")
            .cast(pl.Float64, strict=False)
            .alias("gigabit_pct"),
            pl.col("Gigabit_Active_PCT_Public_View")
            .cast(pl.Float64, strict=False)
            .alias("gigabit_active_pct"),
        )
        # Three amalgamated divisions come in two parts: one row per division
        .group_by("ED_ID_STR")
        .agg(pl.col("gigabit_pct").mean(), pl.col("gigabit_active_pct").mean())
    )
    out = divisions.select("lsoa21cd", "ED_ID_STR").join(by_division, on="ED_ID_STR", how="left")
    return out.select(
        "lsoa21cd",
        *[
            pl.lit(None, pl.Float64).alias(c)
            for c in ("premises", "gigabit", "superfast", "below_uso")
        ],
        "gigabit_pct",
        pl.lit(None, pl.Float64).alias("superfast_pct"),
        pl.lit(None, pl.Float64).alias("below_uso_pct"),
        "gigabit_active_pct",
    ).sort("lsoa21cd")


def _comreg_broadband() -> pl.DataFrame:
    from lix_core.codes import minted_codes
    from lix_pipeline.stage.geo_ie import read_small_areas

    sa = read_small_areas()
    codes = minted_codes("I", "low", sa["SA_PUB2022"].to_list())
    divisions = sa.select(pl.col("SA_PUB2022").replace_strict(codes).alias("lsoa21cd"), "ED_ID_STR")
    comreg = pl.read_parquet(data_dir("raw") / "comreg_gigabit" / "comreg_gigabit.parquet")
    out = tidy_comreg(comreg, divisions)
    logger.info(
        f"{out.height:,} Small Areas from {comreg.height:,} divisions (ComReg); "
        f"gigabit passes {out['gigabit_pct'].mean():.0f}% of premises on average"
    )
    return out


DAYTIME = ("07:00:00", "19:00:00")  # 12 hours


# A Tuesday is abnormal when the feed runs under this share of the trips it runs on the
# Tuesdays around it
NORMAL_SHARE = 0.9


def reference_tuesday(start: date, end: date, trips_on=None) -> date:
    """A normal Tuesday about two weeks into the timetable (clear of bank holidays).

    ``trips_on`` (a day → the trips the feed runs on it) guards against a day the feed
    itself marks as abnormal: where the Tuesday two weeks in runs under nine tenths of
    the median of the Tuesdays up to a fortnight either side, the nearest normal one
    is taken, the week before first. BODS's files of 12 November 2026 withdraw nearly
    half of England's trips on Tuesday 1 December (252,541 against 464,419 the week
    before), and counted on that day Bristol read 0.3 buses an hour for 33."""
    holidays = {(12, 25), (12, 26), (1, 1)}
    day = start + timedelta(days=14)
    while day.weekday() != 1 or (day.month, day.day) in holidays:
        day += timedelta(days=1)
    day = min(day, end)
    if trips_on is None or day.weekday() != 1:
        return day
    # Nearest first, the earlier of a pair first
    around = [day + timedelta(days=7 * k) for k in (0, -1, 1, -2, 2)]
    around = [d for d in around if start <= d <= end and (d.month, d.day) not in holidays]
    trips = {d: trips_on(d) for d in around}
    median = statistics.median(trips.values())
    return next((d for d in around if trips[d] >= NORMAL_SHARE * median), day)


def is_gtfs(slug: str) -> bool:
    return slug.startswith("bods_gtfs") or slug.endswith("_gtfs")


def is_txc(slug: str) -> bool:
    return slug.startswith("translink_") and slug.endswith("_txc")


def gtfs_feeds() -> list[str]:
    """Registry slugs ``bods_gtfs*`` or ``*_gtfs`` (Ireland's NTA feed) that cover an
    active nation and have been fetched."""
    from lix_core.codes import active_nations
    from lix_core.config import load_registry

    active = set(active_nations())
    return [
        slug
        for slug, spec in load_registry().items()
        if is_gtfs(slug)
        and active & set(spec.coverage)
        and (data_dir("raw") / slug / "stops.txt").exists()
    ]


def stage_bods_gtfs() -> pl.LazyFrame:
    """Weekday daytime bus departures per stop from the GTFS timetables in scope.

    Trips running on a reference Tuesday (calendar plus calendar_dates exceptions), with
    departures between 07:00 and 19:00 where passengers can board. Feeds overlap at
    borders; a stop in several feeds keeps its busiest count, the first feed's of a tie.
    """
    feeds = gtfs_feeds()
    txc = txc_feeds()
    if not feeds and not txc:
        raise FileNotFoundError("No GTFS or TransXChange feed fetched for the active nations")
    frames = [_gtfs_departures(data_dir("raw") / slug) for slug in feeds]
    frames += [_txc_departures(data_dir("raw") / slug) for slug in txc]
    feeds = feeds + txc
    df = (
        pl.concat(frames)
        .sort("departures", descending=True, maintain_order=True)
        .unique("stop_id", keep="first")
        .sort("stop_id")
    )
    logger.info(f"{df.height:,} stops served across {feeds}")
    return df.lazy()


def txc_feeds() -> list[str]:
    """Registry slugs ``translink_*_txc`` that cover an active nation and have been fetched
    (TransXChange timetables, read by lix_pipeline.stage.txc)."""
    from lix_core.codes import active_nations
    from lix_core.config import load_registry

    active = set(active_nations())
    return [
        slug
        for slug, spec in load_registry().items()
        if is_txc(slug) and active & set(spec.coverage) and (data_dir("raw") / slug).is_dir()
    ]


def _txc_departures(root) -> pl.DataFrame:
    return txc_edition(root)[0]


def txc_edition(root: Path) -> tuple[pl.DataFrame, dict[str, int], float]:
    """As ``gtfs_edition``; Translink's files are of one company."""
    from lix_pipeline.stage.geo import lonlat_to_bng
    from lix_pipeline.stage.txc import txc_timetable

    df, day, stops_per_trip = txc_timetable(root)
    _refuse_no_departures(root.name, df, day)
    x, y = lonlat_to_bng(df["lon"], df["lat"])
    df = df.with_columns(x=x, y=y)
    logger.info(
        f"{root.name}: {df.height:,} stops served on {day}; "
        f"median {df['per_hour'].median():.1f} departures an hour (07:00–19:00)"
    )
    return df, {}, stops_per_trip


def gtfs_reference_day(root: Path) -> date | None:
    """The reference Tuesday of one feed, from its calendar: what the stager counts, and
    the day the source's period names (each feed has its own; the staged table merges
    them)."""
    import duckdb

    cal = Path(root) / "calendar.txt"
    if not cal.exists():
        return None
    start, end = (
        duckdb.connect()
        .execute(f"SELECT min(start_date), max(end_date) FROM read_csv('{cal}', all_varchar=true)")
        .fetchone()
    )
    if not start or not end:
        return None
    return reference_tuesday(
        datetime.strptime(start, "%Y%m%d").date(),
        datetime.strptime(end, "%Y%m%d").date(),
        # A feed with only its calendar (a test's, a partial download) keeps the plain rule
        trips_on=(lambda day: _trips_on(str(root), day))
        if (Path(root) / "trips.txt").exists()
        else None,
    )


@functools.lru_cache(maxsize=64)
def _trips_on(root: str, day: date) -> int:
    """The trips a feed runs on a day: its calendar, with the day's exceptions."""
    import duckdb

    folder = Path(root)
    sql = f"""
    WITH active AS ({_active_services(folder, day)})
    SELECT count(*) FROM read_csv('{folder / "trips.txt"}', all_varchar=true)
    WHERE service_id IN (SELECT service_id FROM active)
    """
    return int(duckdb.connect().execute(sql).fetchone()[0])


def _active_services(root: Path, day: date) -> str:
    """SQL for the service ids running on ``day``: the weekday's calendar rows in force,
    plus the services added for the day, less the ones removed."""
    cal = f"read_csv('{root / 'calendar.txt'}', all_varchar=true)"
    dates = f"read_csv('{root / 'calendar_dates.txt'}', all_varchar=true)"
    weekday = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")[
        day.weekday()
    ]
    d = day.strftime("%Y%m%d")
    return f"""
        SELECT service_id FROM {cal}
        WHERE {weekday} = '1' AND start_date <= '{d}' AND end_date >= '{d}'
        UNION SELECT service_id FROM {dates} WHERE date = '{d}' AND exception_type = '1'
        EXCEPT SELECT service_id FROM {dates} WHERE date = '{d}' AND exception_type = '2'
    """


def _header(path: Path) -> set[str]:
    """The column names of a GTFS file (its first line)."""
    with open(path, encoding="utf-8-sig") as f:
        return {c.strip().strip('"') for c in f.readline().split(",")}


MISSING_STOP_TIMES = 0.01


def _refuse_missing_stop_times(con, feed: str, day: date) -> None:
    """Stop at a feed whose trips lack their stop times. BODS's file for Great Britain of
    24 December 2026 had none for 909,462 of its 2,773,397 trips, spread evenly, and
    England's departures fell by a fifth without a word: ``gtfs_reference_day`` counts
    trips, and the trips were there."""
    trips, missing = con.execute("""
    SELECT count(*), count(*) FILTER (WHERE trip_id NOT IN (SELECT trip_id FROM calls))
    FROM (SELECT DISTINCT trip_id FROM trips)
    """).fetchone()
    if missing > MISSING_STOP_TIMES * trips:
        raise IncompleteEdition(
            f"{feed}: {missing:,} of the {trips:,} trips that run on {day:%d %B %Y} "
            f"({missing / trips:.0%}) have no stop times, so the file is incomplete and its "
            f"departures would be too few. Keep the feed's last edition, or fetch a later one."
        )


def _refuse_no_departures(feed: str, df: pl.DataFrame, day: date) -> None:
    """Stop at a feed with no trip on its reference day, or none with a time."""
    if df.is_empty():
        raise IncompleteEdition(
            f"{feed}: no departures between {DAYTIME[0][:5]} and {DAYTIME[1][:5]} on "
            f"{day:%d %B %Y}, its reference day, so the file lacks its trips or their times."
        )


def _gtfs_day(root: Path) -> tuple:
    """A connection that holds one feed's ``trips`` of its reference day and their stop
    ``calls``, and that day. A feed whose trips lack their stop times is refused."""
    import duckdb

    con = duckdb.connect()
    day = gtfs_reference_day(root)
    if day is None:
        raise IncompleteEdition(f"{root.name}: calendar.txt names no days, so no trip runs.")
    # A departure is a line leaving a stop at a time, counted once however many trips say
    # so. A feed holds overlapping copies of a timetable (an operator publishes the next
    # version before the last one ends): on 24 November 2026 England's feed ran 464,419
    # trips that were 426,543 journeys, and First Bristol's 12,380 trips were 6,967. The
    # copies pile up on later dates, so a row count made a city's buses double.
    trip_columns = _header(root / "trips.txt")
    direction = "coalesce(t.direction_id, '')" if "direction_id" in trip_columns else "''"
    if (root / "routes.txt").exists():
        route_columns = _header(root / "routes.txt")
        names = [f"nullif(r.{c}, '')" for c in ("route_short_name", "route_long_name")
                 if c in route_columns]  # fmt: skip
        line = f"coalesce({', '.join([*names, 't.route_id'])})"
        agency = "coalesce(r.agency_id, '')" if "agency_id" in route_columns else "''"
        routes = f"LEFT JOIN read_csv('{root / 'routes.txt'}', all_varchar=true) r USING (route_id)"
    else:
        line, agency, routes = "t.route_id", "''", ""
    con.execute(f"""
    CREATE TEMP TABLE trips AS
    WITH active AS ({_active_services(root, day)})
    SELECT t.trip_id, {agency} AS agency, {line} AS line, {direction} AS direction
    FROM read_csv('{root / "trips.txt"}', all_varchar=true) t {routes}
    WHERE t.service_id IN (SELECT service_id FROM active)
    """)
    # Every stop time of the day's trips, not only the daytime ones a passenger can board:
    # the file is read once (England's is 6 GB) for the count and for the check on it
    con.execute(f"""
    CREATE TEMP TABLE calls AS
    SELECT trip_id, st.stop_id, st.departure_time,
           coalesce(st.departure_time >= '{DAYTIME[0]}' AND st.departure_time < '{DAYTIME[1]}'
                    AND coalesce(st.pickup_type, '0') != '1', false) AS counts
    FROM read_csv('{root / "stop_times.txt"}', all_varchar=true) st
    JOIN trips USING (trip_id)
    """)
    _refuse_missing_stop_times(con, root.name, day)
    return con, day


def _gtfs_departures(root) -> pl.DataFrame:
    root = Path(root)
    return _departures_by_stop(root, *_gtfs_day(root))


def gtfs_edition(root: Path) -> tuple[pl.DataFrame, dict[str, int], float]:
    """What one edition of a feed holds: its departures by stop, as the stager counts them,
    and by company (stop departures of the daytime, a company by its name), and the stops a
    trip calls at."""
    con, day = _gtfs_day(root)
    names = "SELECT NULL AS agency_id, NULL AS agency_name WHERE false"
    if (root / "agency.txt").exists() and "agency_id" in _header(root / "agency.txt"):
        names = f"SELECT * FROM read_csv('{root / 'agency.txt'}', all_varchar=true)"
    companies = con.execute(f"""
    WITH names AS (SELECT agency_id, min(agency_name) AS name FROM ({names}) GROUP BY agency_id)
    SELECT coalesce(names.name, trips.agency) AS company,
           count(DISTINCT (calls.stop_id, trips.line, trips.direction, calls.departure_time))
    FROM calls JOIN trips USING (trip_id) LEFT JOIN names ON names.agency_id = trips.agency
    WHERE calls.counts
    GROUP BY company
    """).fetchall()
    stops = _departures_by_stop(root, con, day)
    (calls_per_trip,) = con.execute(
        "SELECT count(*) / count(DISTINCT trip_id) FROM calls"
    ).fetchone()
    return stops, dict(companies), calls_per_trip


def _departures_by_stop(root: Path, con, day: date) -> pl.DataFrame:
    from lix_pipeline.stage.geo import lonlat_to_bng

    counts = con.execute("""
    SELECT calls.stop_id,
           count(DISTINCT (trips.agency, trips.line, trips.direction, calls.departure_time))
               AS departures
    FROM calls JOIN trips USING (trip_id)
    WHERE calls.counts
    GROUP BY calls.stop_id
    """).pl()
    stops = pl.read_csv(root / "stops.txt", infer_schema=False).select(
        "stop_id",
        pl.col("stop_name").alias("name"),
        pl.col("stop_lon").cast(pl.Float64).alias("lon"),
        pl.col("stop_lat").cast(pl.Float64).alias("lat"),
    )
    df = stops.join(counts, on="stop_id", how="inner").with_columns(
        (pl.col("departures") / 12).alias("per_hour"), pl.lit(day).alias("reference_day")
    )
    _refuse_no_departures(root.name, df, day)
    x, y = lonlat_to_bng(df["lon"], df["lat"])
    df = df.with_columns(x=x, y=y)
    logger.info(
        f"{root.name}: {df.height:,} stops served on {day:%a %d %b %Y}; "
        f"median {df['per_hour'].median():.1f} departures an hour (07:00–19:00)"
    )
    return df


def stage_bus_lines() -> pl.LazyFrame:
    """The trips of every bus line of the GTFS feeds in scope on the reference Tuesday and on
    the Saturday after it. No indicator reads them: a line with many trips on a Saturday and
    next to none on a weekday is a hole in the file, and the build's report names it (Greater
    Manchester's 36 ran 4 and 126 in the file of 12 November 2026, #540)."""
    frames = [_line_trips(data_dir("raw") / slug).with_columns(feed=pl.lit(slug))
              for slug in gtfs_feeds()]  # fmt: skip
    if not frames:
        raise FileNotFoundError("No GTFS feed fetched for the active nations")
    df = pl.concat(frames).sort("feed", "company", "line")
    logger.info(f"{df.height:,} bus lines in {len(frames)} feeds")
    return df.lazy()


def _line_trips(root: Path) -> pl.DataFrame:
    import duckdb

    tuesday = gtfs_reference_day(root)
    saturday = tuesday + timedelta(days=4)

    def table(name: str) -> str:
        return f"read_csv('{root / name}', all_varchar=true)"

    # A line's trips, not its journeys: a file's overlapping copies of a timetable count
    # double on both days. Buses are route type 3, coaches 200 to 209 and buses 700 to 716
    return duckdb.connect().execute(f"""
    WITH tuesday AS ({_active_services(root, tuesday)}),
         saturday AS ({_active_services(root, saturday)}),
         companies AS (SELECT agency_id, min(agency_name) AS company
                       FROM {table("agency.txt")} GROUP BY agency_id)
    SELECT coalesce(company, r.agency_id) AS company,
           coalesce(nullif(r.route_short_name, ''), nullif(r.route_long_name, ''), r.route_id)
               AS line,
           count(*) FILTER (WHERE service_id IN (SELECT service_id FROM tuesday))
               AS tuesday_trips,
           count(*) FILTER (WHERE service_id IN (SELECT service_id FROM saturday))
               AS saturday_trips
    FROM {table("trips.txt")} JOIN {table("routes.txt")} r USING (route_id)
    LEFT JOIN companies USING (agency_id)
    WHERE r.route_type = '3' OR r.route_type SIMILAR TO '(20|70|71)[0-9]'
    GROUP BY 1, 2
    """).pl()  # fmt: skip


def _orr_sheet(reader, sheet: str, first_col: str) -> pl.DataFrame:
    probe = reader.load_sheet_by_name(sheet, header_row=None, n_rows=12).to_polars()
    first = probe[probe.columns[0]].to_list()
    header = next(i for i, v in enumerate(first) if v and str(v).strip() == first_col)
    df = reader.load_sheet_by_name(sheet, header_row=header).to_polars()
    return df.rename({c: " ".join(c.split()) for c in df.columns})


def _orr_usage(path) -> pl.DataFrame:
    """ORR's usage table: ``station``, ``nlc`` and ``entries_exits``. The headings are looked
    for, because the edition of December 2026 came without the three lines of title and notes
    that stood above them until then."""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        above = next((i for i, line in enumerate(f) if line.startswith("Station name,")), None)
    if above is None:
        raise ValueError(f"{path}: no line of headings that begins with 'Station name'")
    # Lines, not rows: a title may hold a line break inside its quotes
    usage = pl.read_csv(path, skip_lines=above, infer_schema_length=0, encoding="utf8-lossy")
    usage = usage.rename({c: " ".join(c.split()) for c in usage.columns})
    total = next(c for c in usage.columns if c.startswith("Entries and exits: All"))
    nlc = next(c for c in usage.columns if c.startswith("National Location Code"))
    return usage.select(
        pl.col("Station name").alias("station"),
        pl.col(nlc).str.strip_chars().alias("nlc"),
        pl.col(total)
        .str.replace_all(",", "")
        .cast(pl.Float64, strict=False)
        .alias("entries_exits"),
    ).filter(pl.col("nlc").is_not_null() & pl.col("entries_exits").is_not_null())


def stage_orr_stations() -> pl.LazyFrame:
    """Mainline stations with a year's passenger entries and exits (ORR Table 1410), placed
    by the grid reference in ORR's station attributes (Table 6329); joined on the national
    location code. ``entries_exits_m`` is in millions, the weight the rail service
    indicator uses."""
    import fastexcel

    usage = _orr_usage(data_dir("raw") / "orr_station_usage" / "orr_station_usage.csv")
    reader = fastexcel.read_excel(
        data_dir("raw") / "orr_station_attributes" / "orr_station_attributes.ods"
    )
    sheet = next(n for n in reader.sheet_names if "attributes" in n.lower())
    attrs = _orr_sheet(reader, sheet, "Station name")
    nlc_a = next(c for c in attrs.columns if c.startswith("National Location Code"))
    east = next(c for c in attrs.columns if "Easting" in c)
    north = next(c for c in attrs.columns if "Northing" in c)
    tlc = next(c for c in attrs.columns if c.startswith("Three Letter Code"))
    attrs = attrs.select(
        # ODS numbers arrive as floats (5131.0); the usage table has them as text
        pl.col(nlc_a).cast(pl.Float64, strict=False).cast(pl.Int64).cast(pl.Utf8).alias("nlc"),
        pl.col(tlc).alias("tlc"),
        pl.col(east).cast(pl.Float64, strict=False).alias("x"),
        pl.col(north).cast(pl.Float64, strict=False).alias("y"),
    )
    out = (
        usage.join(attrs, on="nlc", how="left")
        .filter(pl.col("x").is_not_null() & pl.col("y").is_not_null())
        .with_columns((pl.col("entries_exits") / 1e6).alias("entries_exits_m"))
        .sort("station")
    )
    unplaced = usage.height - out.height
    if unplaced:
        logger.warning(f"{unplaced} stations in the usage table have no grid reference")
    logger.info(
        f"{out.height:,} stations, {out['entries_exits'].sum() / 1e6:,.0f}m entries and exits"
    )
    return out.lazy()
