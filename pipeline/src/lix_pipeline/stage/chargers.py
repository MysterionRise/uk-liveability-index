"""Public charging sites, one row each: OpenStreetMap everywhere, ESB's network on the
island of Ireland, and Open Charge Map's openly licensed locations where the build has a
key. A site within ``DEDUP_M`` of one already kept is the same site (OpenStreetMap leads,
then ESB, then Open Charge Map)."""

import json
import re

import numpy as np
import polars as pl
from scipy.spatial import cKDTree

from lix_core.codes import active_nations, in_scope
from lix_core.geo import lonlat_to_working, working_to_lonlat
from lix_core.log import setup_logging
from lix_core.paths import data_dir

logger = setup_logging("stage.chargers")

DEDUP_M = 50.0
ESB_TERRITORIES = {"RoI": "I", "NI": "N"}
OCM_FILES = {"open_charge_map_gb": ("E", "W", "S", "N"), "open_charge_map_ie": ("I",)}
# Open Charge Map's own contributors (data provider 1) publish under CC BY 4.0
OCM_CONTRIBUTORS = 1
# Licences an imported provider may carry: the map marks some non-commercial imports as
# "open data licensed", so the licence text decides (#145)
OPEN_LICENCE = re.compile(
    r"(?i)(cc0|public domain|creative commons attribution(?! ?-? ?non)|cc[- ]?by(?!-?nc)"
    r"|open government licen|ogl|odbl|open database|open data commons|cdla)"
)
NOT_OPEN_LICENCE = re.compile(r"(?i)(non[- ]?commercial|\bnc\b|no ?derivatives|\bnd\b)")

SCHEMA = {
    "charger_id": pl.Utf8,
    "name": pl.Utf8,
    "points": pl.Float64,
    "provider": pl.Utf8,
    "source": pl.Utf8,
    "licence": pl.Utf8,
    "x": pl.Float64,
    "y": pl.Float64,
}


def _osm() -> pl.DataFrame:
    osm = pl.read_parquet(data_dir("staged") / "osm_pois.parquet").filter(
        pl.col("value") == "charging_station"
    )
    return osm.select(
        pl.concat_str([pl.lit("osm:"), "osm_type", pl.col("osm_id").cast(pl.Utf8)]).alias(
            "charger_id"
        ),
        "name",
        pl.lit(None, pl.Float64).alias("points"),
        pl.lit(None, pl.Utf8).alias("provider"),
        pl.lit("OpenStreetMap").alias("source"),
        pl.lit("ODbL-1.0").alias("licence"),
        "x",
        "y",
    )


def tidy_esb(raw: pl.DataFrame, nations: tuple[str, ...]) -> pl.DataFrame:
    """ESB's sites CSV in the chargers shape, for the island's active nations."""
    raw = raw.rename({c: c.replace("﻿", "").strip() for c in raw.columns})
    df = raw.select(
        pl.col("Territory")
        .str.strip_chars()
        .replace_strict(ESB_TERRITORIES, default=None)
        .alias("nation"),
        pl.col("Address").alias("name"),
        pl.col("Nr. Chargers").cast(pl.Float64, strict=False).alias("points"),
        pl.col("Latitude").cast(pl.Float64, strict=False).alias("lat"),
        pl.col("Longitude").cast(pl.Float64, strict=False).alias("lon"),
    ).filter(
        pl.col("nation").is_in(list(nations))
        & pl.col("lat").is_not_null()
        & pl.col("lon").is_not_null()
    )
    x, y = lonlat_to_working(df["lon"].to_numpy(), df["lat"].to_numpy())
    return df.with_row_index("i").select(
        pl.concat_str([pl.lit("esb:"), pl.col("i").cast(pl.Utf8)]).alias("charger_id"),
        "name",
        "points",
        pl.lit(None, pl.Utf8).alias("provider"),
        pl.lit("ESB ecars").alias("source"),
        pl.lit("CC-BY-4.0").alias("licence"),
        pl.Series("x", x),
        pl.Series("y", y),
    )


def open_licence(provider: dict) -> bool:
    """Whether an imported provider's licence text names an open licence and no
    non-commercial or no-derivatives clause."""
    text = str(provider.get("License") or "")
    if not text.strip():
        return bool(provider.get("IsOpenDataLicensed"))
    return bool(OPEN_LICENCE.search(text)) and not NOT_OPEN_LICENCE.search(text)


def tidy_ocm(pois: list[dict]) -> pl.DataFrame:
    """Open Charge Map locations in the chargers shape: only those whose data provider
    publishes under an open licence (the map's own contributors, CC BY 4.0, or an import
    whose licence text is open), each with the provider named; a point count that is not
    positive is unknown."""
    rows = []
    dropped: dict[str, int] = {}
    for poi in pois:
        provider = poi.get("DataProvider") or {}
        own = (
            poi.get("DataProviderID") == OCM_CONTRIBUTORS or provider.get("ID") == OCM_CONTRIBUTORS
        )
        if not (own or open_licence(provider)):
            dropped[provider.get("Title") or "unknown"] = (
                dropped.get(provider.get("Title") or "unknown", 0) + 1
            )
            continue
        address = poi.get("AddressInfo") or {}
        lat, lon = address.get("Latitude"), address.get("Longitude")
        if lat is None or lon is None:
            continue
        points = poi.get("NumberOfPoints")
        rows.append(
            {
                "charger_id": f"ocm:{poi.get('ID')}",
                "name": address.get("Title"),
                "points": float(points) if points is not None and float(points) > 0 else None,
                "provider": provider.get("Title"),
                "source": "Open Charge Map",
                "licence": "CC-BY-4.0" if own else (provider.get("License") or "open"),
                "lat": float(lat),
                "lon": float(lon),
            }
        )
    if dropped:
        logger.info(f"Open Charge Map providers without an open licence left out: {dropped}")
    df = pl.DataFrame(rows, schema={**{k: v for k, v in SCHEMA.items() if k not in ("x", "y")},
                                    "lat": pl.Float64, "lon": pl.Float64})  # fmt: skip
    x, y = lonlat_to_working(df["lon"].to_numpy(), df["lat"].to_numpy())
    return df.drop("lat", "lon").with_columns(pl.Series("x", x), pl.Series("y", y))


def dedup_within(df: pl.DataFrame, within_m: float = DEDUP_M) -> pl.DataFrame:
    """One row per site: rows of one source within ``within_m`` of each other (a provider
    listing every bay of a car park) collapse to the row with the most points, which
    keeps that count (the bays of one site are one site). Of rows with as many the lowest
    id stands, whatever order they come in: OpenStreetMap gives no points, so all its rows
    tie (#507). Ids go by their number: as text "n14000000000" comes before "n9", and a bay
    mapped tomorrow would stand for the site."""
    if df.height < 2:
        return df
    xy = np.column_stack([df["x"].to_numpy(), df["y"].to_numpy()])
    pairs = cKDTree(xy).query_pairs(within_m, output_type="ndarray")
    if len(pairs) == 0:
        return df
    # Union-find over the pairs: a chain of bays 40 m apart is one cluster
    parent = np.arange(df.height)

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in pairs:
        ra, rb = find(int(a)), find(int(b))
        if ra != rb:
            parent[rb] = ra
    cluster = np.array([find(i) for i in range(df.height)])
    kind = pl.col("charger_id").str.extract(r"^(\D+)")  # the source, and OpenStreetMap's type
    number = pl.col("charger_id").str.extract(r"(\d+)$").cast(pl.Int64)
    out = (
        df.with_columns(pl.Series("_cluster", cluster))
        .sort(
            ["_cluster", pl.col("points").fill_null(0), kind, number],
            descending=[False, True, False, False],
        )
        .unique("_cluster", keep="first", maintain_order=True)
        .drop("_cluster")
    )
    return out


def dedup(kept: pl.DataFrame, new: pl.DataFrame, within_m: float = DEDUP_M) -> pl.DataFrame:
    """``new`` without the rows within ``within_m`` of a row of ``kept``."""
    if kept.height == 0 or new.height == 0:
        return new
    tree = cKDTree(np.column_stack([kept["x"].to_numpy(), kept["y"].to_numpy()]))
    distance, _ = tree.query(
        np.column_stack([new["x"].to_numpy(), new["y"].to_numpy()]),
        k=1,
        distance_upper_bound=within_m,
    )
    return new.filter(pl.Series(np.isinf(distance)))


def stage_chargers() -> pl.LazyFrame:
    """Charging sites across the active nations, located to a small area."""
    from lix_pipeline.geo.joins import points_to_lsoa

    nations = active_nations()
    osm = _osm()
    frames = [dedup_within(osm)]
    logger.info(
        f"{osm.height:,} charging stations in OpenStreetMap, {frames[0].height:,} sites "
        f"(rows within {DEDUP_M:.0f} m of each other are one site)"
    )

    island = tuple(n for n in nations if n in ESB_TERRITORIES.values())
    esb_path = data_dir("raw") / "esb_ev_sites" / "esb_ev_sites.csv"
    if island and esb_path.exists():
        esb = dedup_within(
            tidy_esb(pl.read_csv(esb_path, infer_schema_length=0, encoding="utf8-lossy"), island)
        )
        kept = dedup(frames[0], esb)
        logger.info(f"ESB: {esb.height:,} sites, {kept.height:,} not already in OpenStreetMap")
        frames.append(kept)

    for slug, covers in OCM_FILES.items():
        if not any(n in nations for n in covers):
            continue
        path = data_dir("raw") / slug / f"{slug}.json"
        if not path.exists():
            logger.warning(
                f"{slug}: no download (is OCM_API_KEY set?); chargers from OpenStreetMap"
                + (" and ESB" if island else "")
                + " only"
            )
            continue
        ocm = dedup_within(tidy_ocm(json.loads(path.read_text())))
        kept = dedup(pl.concat(frames), ocm)
        logger.info(f"{slug}: {ocm.height:,} open locations, {kept.height:,} new")
        frames.append(kept)

    df = points_to_lsoa(pl.concat(frames)).filter(in_scope("lsoa21cd"))
    lon, lat = working_to_lonlat(df["x"].to_numpy(), df["y"].to_numpy())
    df = df.with_columns(pl.Series("lon", lon), pl.Series("lat", lat))
    logger.info(
        f"{df.height:,} charging sites in {list(nations)}: "
        f"{dict(df['source'].value_counts().rows())}"
    )
    return df.lazy()
