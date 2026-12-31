"""The map's tiles: neighbours share their border, and what is left out is named (#571)."""

import logging

import geopandas as gpd
import numpy as np
import pyogrio
import pytest
import shapely

from lix_pipeline.serve import tiles

X, Y, SIZE = 300_000.0, 300_000.0, 60_000.0


@pytest.fixture(scope="module")
def councils() -> gpd.GeoDataFrame:
    """Two councils of 30 by 60 km with a ragged border between them."""
    rng = np.random.default_rng(1)
    border = np.column_stack([
        X + SIZE / 2 + rng.normal(0, 60, 4000), np.linspace(Y, Y + SIZE, 4000),
    ])  # fmt: skip
    west = [(X, Y + SIZE), (X, Y)]
    east = [(X + SIZE, Y + SIZE), (X + SIZE, Y)]
    shapes = [shapely.Polygon([*border, *side]) for side in (west, east)]
    return gpd.GeoDataFrame({"lad_cd": ["W", "E"], "name": ["W", "E"]}, geometry=shapes, crs=27700)


def test_neighbours_keep_their_border_in_common(councils, tmp_path):
    """Thin gaps ran between Ireland's small areas."""
    path = tiles.write_layer(councils, tmp_path / "lad.pmtiles", "lad")
    pieces = pyogrio.read_dataframe(path, layer="lad", ZOOM_LEVEL="7", CLIP="NO")
    pieces = pieces.set_geometry(shapely.make_valid(pieces.geometry.values))
    drawn = pieces.dissolve("lad_cd")
    both = drawn.geometry.union_all()
    holes = sum(shapely.Polygon(r).area for p in shapely.get_parts([both]) for r in p.interiors)
    overlap = drawn.geometry.area.sum() - both.area
    assert (holes + overlap) / both.area < 1e-6


def test_an_area_painted_in_part_is_named(councils, tmp_path, caplog):
    """22% of County Cork was in the tiles of zoom 7."""
    whole = tiles.write_layer(councils, tmp_path / "lad.pmtiles", "lad")
    assert tiles.painted_share(whole, councils, "lad", 7)["share"].min() > 0.99
    half = councils.copy()
    half.loc[0, "geometry"] = shapely.box(X, Y, X + SIZE / 2, Y + SIZE / 4)
    part = tiles.write_layer(half, tmp_path / "part.pmtiles", "lad")
    shares = dict(tiles.painted_share(part, councils, "lad", 7).iter_rows())
    assert shares["W"] == pytest.approx(0.25, abs=0.01) and shares["E"] > 0.99


def test_the_writer_warns(councils, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(tiles, "MIN_PAINTED", 1.1)
    monkeypatch.setattr(tiles.logger, "propagate", True)
    with caplog.at_level(logging.WARNING):
        tiles.write_layer(councils, tmp_path / "lad.pmtiles", "lad")
    assert "lad.pmtiles: 2 areas under 110% at zoom 7:" in caplog.text
