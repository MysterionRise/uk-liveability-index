"""Vector map tiles (PMTiles) for the browser map, written with GDAL's PMTiles driver.

    data/serve/tiles/lsoa.pmtiles   small areas of the active nations (LSOAs, Data Zones),
                                    zoom 8–14 (lsoa21cd)
    data/serve/tiles/msoa.pmtiles   mid areas (MSOAs, Intermediate Zones), zoom 6–12 (msoa21cd)
    data/serve/tiles/lad.pmtiles    local authorities and councils, zoom 4–10 (lad_cd, name)

Polygons carry only their code (and a name for labels): the browser colours them from
scores.parquet via feature-state, so reweighting never needs new tiles. PMTiles is a
single static file read with HTTP range requests; no tile server is needed.
"""

from pathlib import Path

import geopandas as gpd
import pandas as pd
import polars as pl
import pyogrio
import shapely

from lix_core.codes import active_nations
from lix_core.geo import working_crs
from lix_core.log import setup_logging
from lix_core.paths import data_dir
from lix_pipeline.geo.boundaries import tier_polygons, upper_polygons

logger = setup_logging("serve.tiles")

# Tileset → its first and last zoom, the zooms to measure after writing (those at which the
# map paints this tier, web/lib/mapLayers.ts, and all of the councils' outlines), and how far
# in metres a border may move
LAYERS = {
    "lsoa": (8, 14, (9, 10), 2),
    "msoa": (6, 12, (7, 8, 9), 5),
    "lad": (4, 10, (4, 5, 6, 7, 8, 9, 10), 15),
}
MIN_PAINTED = 0.9


def _tier(level: str, code: str) -> gpd.GeoDataFrame:
    """One tier's polygons across the active nations (each nation's own file, simplified
    where the nation asks for it), with the code column named ``code``."""
    gdf = tier_polygons(level, simplify=True).reset_index().rename(columns={"lsoa21cd": code})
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
    sides. GDAL can simplify too (``SIMPLIFICATION``), but shape by shape, which opens gaps
    between neighbours. It also left more pieces out: 78% of County Cork at zoom 7 (#571)."""
    shapes = shapely.coverage_simplify(shapely.make_valid(gdf.geometry.values), tolerance_m)
    return gdf.set_geometry(gpd.GeoSeries(shapely.make_valid(shapes), gdf.index, crs=gdf.crs))


def painted_share(path: Path, gdf: gpd.GeoDataFrame, layer: str, zoom: int) -> pl.DataFrame:
    """How much of each area's true size the tiles of one zoom hold (``code``, ``share``)."""
    code = gdf.columns[0]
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
    shapes = gdf.set_geometry(shapely.make_valid(gdf.geometry.values)).to_crs(pieces.crs)
    share = (whole / shapes.set_index(code).geometry.area).fillna(0.0)
    return pl.DataFrame({"code": share.index.to_list(), "share": share.to_list()}).sort("share")


def write_layer(gdf: gpd.GeoDataFrame, out: Path, layer: str) -> Path:
    """Write one tileset and name the areas that it paints in part: the writer drops a piece
    that crosses itself on a tile's grid. The smallest areas lose some to the grid alone."""
    minzoom, maxzoom, shown, tolerance_m = LAYERS[layer]
    if out.exists():
        out.unlink()
    pyogrio.write_dataframe(
        simplify_together(gdf, tolerance_m).to_crs(4326),
        out,
        driver="PMTiles",
        layer=layer,
        dataset_options={"NAME": layer, "MINZOOM": str(minzoom), "MAXZOOM": str(maxzoom)},
    )
    logger.info(f"{out.name}: {len(gdf):,} features, {out.stat().st_size / 1e6:.1f} MB")
    for zoom in shown:
        short = painted_share(out, gdf, layer, zoom).filter(pl.col("share") < MIN_PAINTED)
        if short.height:
            worst = ", ".join(f"{c} {s:.0%}" for c, s in short.head(5).iter_rows())
            logger.warning(
                f"{out.name}: {short.height} areas under {MIN_PAINTED:.0%} at zoom {zoom}: {worst}"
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
