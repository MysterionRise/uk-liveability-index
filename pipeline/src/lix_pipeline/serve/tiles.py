"""Vector map tiles (PMTiles) for the browser map, written with GDAL's PMTiles driver.

    data/serve/tiles/lsoa.pmtiles   small areas of the active nations (LSOAs, Data Zones),
                                    zoom 8–14 (lsoa21cd)
    data/serve/tiles/msoa.pmtiles   mid areas (MSOAs, Intermediate Zones), zoom 6–12 (msoa21cd)
    data/serve/tiles/lad.pmtiles    local authorities and councils, zoom 4–10 (lad_cd, name)

Polygons carry only their code (and a name for labels): the browser colours them from
scores.parquet via feature-state, so reweighting never needs new tiles. PMTiles is a
single static file read with HTTP range requests; no tile server is needed.
"""

import math
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import polars as pl
import pyogrio
import shapely

from lix_core.codes import active_nations
from lix_core.config import load_nations
from lix_core.geo import working_crs
from lix_core.log import setup_logging
from lix_core.paths import data_dir
from lix_pipeline.geo.boundaries import tier_polygons, upper_polygons

logger = setup_logging("serve.tiles")

# Tileset → its first and last zoom, the zooms to measure after writing (those at which the
# map paints this tier, web/lib/mapLayers.ts, and all of the councils' outlines), and how
# coarse its borders are in metres
LAYERS = {
    "lsoa": (8, 14, (9, 10, 11, 12, 13, 14), 2),
    "msoa": (6, 12, (7, 8, 9), 20),
    "lad": (4, 10, (4, 5, 6, 7, 8, 9, 10), 15),
}
MIN_PAINTED = 0.9
# An area this many of the grid's units wide loses a tenth of itself to the writer, not to the
# rounding; a small block of a city, or the City of London at zoom 4, loses it to the rounding
WIDE = 100
# No repair may move a border by more than this many metres: the grid of zoom 8 moves one by
# up to 17, that of zoom 7 by twice as much
MAX_MOVE_M = 20

EARTH_RADIUS_M = 6_378_137


def grid_unit(zoom: int) -> float:
    """The step of a tile's grid at ``zoom``, in metres of the web's projection."""
    return 2 * math.pi * EARTH_RADIUS_M / (4096 * 2**zoom)


def _tier(level: str, code: str) -> gpd.GeoDataFrame:
    """One tier's polygons across the active nations, with the code column named ``code``.
    In full detail: ``simplify_together`` needs the borders that the neighbours share, and
    ``geo.simplify_m`` applied shape by shape had moved them apart before it."""
    gdf = tier_polygons(level).reset_index().rename(columns={"lsoa21cd": code})
    return gdf[[code, "geometry"]]


def tier_names(features_path: Path | None = None) -> dict[str, dict[str, str]]:
    """Code → name for the low and mid tiers from the scored features (the hover names an
    area at every zoom); empty when the features are not built yet."""
    path = features_path or data_dir("serve") / "lsoa_features.parquet"
    if not path.exists():
        logger.warning(f"{path} not found: tiles carry codes only")
        return {"low": {}, "mid": {}}
    f = pl.read_parquet(path, columns=["lsoa21cd", "lsoa21nm", "msoa21cd", "msoa_name"])
    low = dict(zip(f["lsoa21cd"].to_list(), f["lsoa21nm"].to_list(), strict=True))
    mid = dict(
        f.filter(pl.col("msoa_name").is_not_null())
        .unique("msoa21cd", keep="first")
        .select("msoa21cd", "msoa_name")
        .iter_rows()
    )
    return {"low": {k: v for k, v in low.items() if v}, "mid": mid}


def simplify_together(gdf: gpd.GeoDataFrame, tolerance_m: float) -> gpd.GeoDataFrame:
    """The polygons with fewer points, and the borders that neighbours share the same on both
    sides. ``tolerance_m``, or the nation's ``geo.simplify_m`` where its file is finer. GDAL
    can simplify too (``SIMPLIFICATION``), but shape by shape, which opens gaps between
    neighbours. It also left more pieces out: 78% of County Cork at zoom 7 (#571)."""
    nations = load_nations().nations
    tolerance = gdf[gdf.columns[0]].str[0].map(
        lambda n: max(tolerance_m, nations[n].geo.simplify_m)
    )  # fmt: skip
    parts = []
    for metres, part in gdf.groupby(tolerance):
        shapes = shapely.coverage_simplify(shapely.make_valid(part.geometry.values), metres)
        parts.append(gpd.GeoSeries(shapely.make_valid(shapes), part.index, crs=gdf.crs))
    return gdf.set_geometry(pd.concat(parts).reindex(gdf.index))


def true_sizes(gdf: gpd.GeoDataFrame) -> pd.Series:
    """Code → the area's size in the web's projection, the one that tiles are in."""
    shapes = gdf.set_geometry(shapely.make_valid(gdf.geometry.values)).to_crs(3857)
    return shapes.set_index(gdf.columns[0]).geometry.area


def painted_share(path: Path, true: pd.Series, layer: str, zoom: int) -> pl.DataFrame:
    """How much of each area's true size the tiles of one zoom hold (``code``, ``share``), and
    how many units of the grid it is wide."""
    code = true.index.name
    pieces = pyogrio.read_dataframe(
        path, layer=layer, columns=[code], ZOOM_LEVEL=str(zoom), CLIP="NO"
    )  # fmt: skip
    pieces = pieces.set_geometry(shapely.make_valid(pieces.geometry.values))
    # Neighbouring tiles overlap by a margin, so an area in several is joined first
    several = pieces[code].duplicated(keep=False)
    whole = pd.concat([
        pieces[~several].set_index(code).geometry,
        pieces[several].dissolve(code).geometry,
    ]).area  # fmt: skip
    share = (whole / true).fillna(0.0)
    width = true[share.index] ** 0.5 / grid_unit(zoom)
    return pl.DataFrame(
        {"code": share.index.to_list(), "share": share.to_list(), "width": width.to_list()}
    ).sort("share")


def on_the_grid(gdf: gpd.GeoDataFrame, zooms: dict[str, int]) -> gpd.GeoDataFrame:
    """``gdf`` with the areas of ``zooms`` (code → zoom) laid on the grid of that zoom's tiles.
    The writer rounds a shape to the grid, and where a narrow part closes on itself it can lose
    most of the area: Cleanrath in Cork, 28 km², was missing at zooms 9 and 10. A shape that
    lies on the grid already, and is valid there, comes out whole at this zoom and the finer
    ones. Its border then moves by up to half a step each way, some 6 metres at zoom 9. A
    ValueError names the areas that would move by more than ``MAX_MOVE_M``."""
    mercator = gdf.to_crs(3857).geometry
    at = gdf[gdf.columns[0]].map(zooms)
    # A corner moves by half the diagonal of a step at most. The projection stretches the
    # ground, least at the area's southern end
    stretch = np.cosh(mercator.bounds["miny"] / EARTH_RADIUS_M)
    moves = at.map(grid_unit, na_action="ignore") / math.sqrt(2) / stretch
    far = [
        f"{code} at zoom {zoom:.0f} by up to {metres:.0f} m"
        for code, zoom, metres in zip(gdf[gdf.columns[0]], at, moves)
        if metres > MAX_MOVE_M
    ]
    if far:
        raise ValueError(
            f"painted in part, and the repair would move a border by more than {MAX_MOVE_M} m: "
            + ", ".join(far)
        )
    for zoom in set(zooms.values()):
        chosen = at == zoom
        shapes = shapely.make_valid(mercator[chosen].values)
        mercator[chosen] = shapely.set_precision(shapes, grid_unit(zoom))
    return gdf.set_geometry(mercator)


def write_layer(gdf: gpd.GeoDataFrame, out: Path, layer: str) -> Path:
    """Write one tileset. Wide areas that it paints in part are laid on the grid
    (``on_the_grid``) and written again. Small ones stay short, and the log names them."""
    minzoom, maxzoom, shown, tolerance_m = LAYERS[layer]
    shapes, true = simplify_together(gdf, tolerance_m), true_sizes(gdf)
    for repaired in (False, True):
        if out.exists():
            out.unlink()
        pyogrio.write_dataframe(
            shapes.to_crs(4326),
            out,
            driver="PMTiles",
            layer=layer,
            dataset_options={"NAME": layer, "MINZOOM": str(minzoom), "MAXZOOM": str(maxzoom)},
        )
        logger.info(f"{out.name}: {len(gdf):,} features, {out.stat().st_size / 1e6:.1f} MB")
        short = {
            zoom: painted_share(out, true, layer, zoom).filter(pl.col("share") < MIN_PAINTED)
            for zoom in shown
        }
        # The coarsest zoom an area is short at: its grid is a part of every finer one's
        zooms = {
            code: zoom
            for zoom in sorted(shown, reverse=True)
            for code in short[zoom].filter(pl.col("width") >= WIDE)["code"]
        }
        if repaired or not zooms:
            break
        named = ", ".join(f"{code} at zoom {zoom}" for code, zoom in sorted(zooms.items()))
        logger.info(
            f"{out.name}: {len(zooms)} areas painted in part, written again on the grid: {named}"
        )
        try:
            shapes = on_the_grid(shapes, zooms)
        except ValueError as e:
            raise ValueError(f"{out.name}: {e}") from e
    for zoom, areas in short.items():
        if areas.height:
            worst = ", ".join(f"{c} {s:.0%}" for c, s, _ in areas.head(5).iter_rows())
            logger.warning(
                f"{out.name}: {areas.height} areas under {MIN_PAINTED:.0%} at zoom {zoom}: {worst}"
            )
    return out


def build_tiles(
    out_dir: Path | None = None,
    lsoas: set[str] | None = None,
    lads: set[str] | None = None,
) -> list[Path]:
    """Write the three tilesets; ``lsoas``/``lads`` restrict them (for the demo dataset)."""
    out_dir = out_dir or data_dir("serve") / "tiles"
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = []

    names = tier_names()
    lsoa = _tier("low", "lsoa21cd")
    if lsoas is not None:
        lsoa = lsoa[lsoa["lsoa21cd"].isin(lsoas)]
    lsoa["name"] = lsoa["lsoa21cd"].map(names["low"])
    outputs.append(write_layer(lsoa, out_dir / "lsoa.pmtiles", "lsoa"))

    msoa = _tier("mid", "msoa21cd")
    msoa["name"] = msoa["msoa21cd"].map(names["mid"])
    if lsoas is not None:
        # MSOAs nest in local authorities, so keep those overlapping the chosen LSOAs
        msoa = msoa[msoa.intersects(lsoa.to_crs(msoa.crs).union_all().buffer(-1))]
    outputs.append(write_layer(msoa, out_dir / "msoa.pmtiles", "msoa"))

    # Each nation's upper tier from its own file (the UK's councils share one)
    frames = [upper_polygons(n) for n in active_nations()]
    lad = gpd.GeoDataFrame(pd.concat(frames), crs=working_crs()).rename(columns={"lad_nm": "name"})
    lad = lad[["lad_cd", "name", "geometry"]]
    if lads is not None:
        lad = lad[lad["lad_cd"].isin(lads)]
    outputs.append(write_layer(lad, out_dir / "lad.pmtiles", "lad"))
    return outputs
