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
    return gpd.GeoDataFrame(
        {"lad_cd": ["E1", "E2"], "name": ["W", "E"]}, geometry=shapes, crs=27700
    )


def gaps(path, layer: str, code: str, zoom: int) -> float:
    """The share of the drawn land that is a hole between two areas, or in both."""
    pieces = pyogrio.read_dataframe(path, layer=layer, ZOOM_LEVEL=str(zoom), CLIP="NO")
    pieces = pieces.set_geometry(shapely.make_valid(pieces.geometry.values))
    drawn = pieces.dissolve(code)
    both = drawn.geometry.union_all()
    holes = sum(shapely.Polygon(r).area for p in shapely.get_parts([both]) for r in p.interiors)
    return (holes + drawn.geometry.area.sum() - both.area) / both.area


def test_neighbours_keep_their_border_in_common(councils, tmp_path):
    """Thin gaps ran between Ireland's small areas."""
    path = tiles.write_layer(councils, tmp_path / "lad.pmtiles", "lad")
    assert gaps(path, "lad", "lad_cd", 7) < 1e-6


def test_no_nation_s_file_is_simplified_shape_by_shape(tmp_path, monkeypatch):
    """Scotland's, Northern Ireland's and Ireland's are in full detail, and were simplified on
    loading, before the step that keeps the borders together."""
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIX_NATIONS", "S")
    folder = tmp_path / "raw" / "sg_dz22_boundaries"
    folder.mkdir(parents=True)
    rng = np.random.default_rng(3)
    y = np.linspace(Y, Y + 3000, 600)
    border = np.column_stack([X + 1500 + rng.normal(0, 8, 600).cumsum() / 3, y])
    west = shapely.Polygon([*border, (X, Y + 3000), (X, Y)])
    # The same border, begun at another point and drawn the other way round
    ring = [*border[::-1], (X + 3000, Y), (X + 3000, Y + 3000)]
    east = shapely.Polygon([*ring[200:], *ring[:200]])
    gpd.GeoDataFrame(
        {"dzcode": ["S01000001", "S01000002"]}, geometry=[west, east], crs=27700
    ).to_file(folder / "zones.gpkg")
    zones = tiles._tier("low", "lsoa21cd")
    zones["name"] = zones["lsoa21cd"]
    path = tiles.write_layer(zones, tmp_path / "lsoa.pmtiles", "lsoa")
    assert gaps(path, "lsoa", "lsoa21cd", 13) < 1e-5
    # And it has far fewer points than the file
    drawn = tiles.simplify_together(zones, 2)
    assert shapely.get_num_coordinates(drawn.geometry.values).sum() < 600


def test_an_area_painted_in_part_is_named(councils, tmp_path, caplog):
    """22% of County Cork was in the tiles of zoom 7."""
    true = tiles.true_sizes(councils)
    whole = tiles.write_layer(councils, tmp_path / "lad.pmtiles", "lad")
    assert tiles.painted_share(whole, true, "lad", 7)["share"].min() > 0.99
    half = councils.copy()
    half.loc[0, "geometry"] = shapely.box(X, Y, X + SIZE / 2, Y + SIZE / 4)
    part = tiles.write_layer(half, tmp_path / "part.pmtiles", "lad")
    shares = dict(tiles.painted_share(part, true, "lad", 7)["code", "share"].iter_rows())
    assert shares["E1"] == pytest.approx(0.25, abs=0.01) and shares["E2"] > 0.99


def test_an_area_that_the_writer_breaks_is_written_again(tmp_path, monkeypatch, caplog):
    """The tiles held 19% of this parish at zoom 10, because of the narrow corner. Five points
    are left of Knocknagree in Cork, enough to break it."""
    points = [(-90654.3, 266884.9), (-90623.5, 266858.5), (-90590.5, 266861.0),
              (-88297.0, 268007.1), (-90261.9, 270322.2)]  # fmt: skip
    parish = gpd.GeoDataFrame(
        {"lsoa21cd": ["I01002116"], "name": ["Knocknagree 002"]},
        geometry=[shapely.Polygon(points)],
        crs=27700,
    )
    monkeypatch.setattr(tiles.logger, "propagate", True)
    with caplog.at_level(logging.INFO):
        path = tiles.write_layer(parish, tmp_path / "lsoa.pmtiles", "lsoa")
    assert "1 areas painted in part, written again on the grid: I01002116 at zoom 10" in caplog.text
    true = tiles.true_sizes(parish)
    for zoom in range(9, 15):
        share = tiles.painted_share(path, true, "lsoa", zoom)["share"][0]
        assert share == pytest.approx(1, abs=0.01), zoom


def test_the_writer_warns(councils, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(tiles, "MIN_PAINTED", 1.1)
    monkeypatch.setattr(tiles, "WIDE", float("inf"))  # too small to repair
    monkeypatch.setattr(tiles.logger, "propagate", True)
    with caplog.at_level(logging.WARNING):
        tiles.write_layer(councils, tmp_path / "lad.pmtiles", "lad")
    assert "lad.pmtiles: 2 areas under 110% at zoom 7:" in caplog.text


def test_no_repair_moves_a_border_out_of_its_place(councils, tmp_path, monkeypatch):
    """The grid of zoom 4 has steps of 600 metres: no border may be laid on it."""
    monkeypatch.setattr(tiles, "MIN_PAINTED", 1.1)  # every area counts as painted in part
    with pytest.raises(ValueError, match=r"lad\.pmtiles: .*E1 at zoom 4 by up to 2\d\d m"):
        tiles.write_layer(councils, tmp_path / "lad.pmtiles", "lad")
    # Some 16 metres at zoom 8, twice that at zoom 7
    plain = councils.set_geometry(shapely.buffer(councils.centroid.values, 9000)).set_index(
        [[7, 3]]
    )
    moved = tiles.on_the_grid(plain, {"E1": 8}).to_crs(27700).geometry
    assert 5 < moved[7].hausdorff_distance(plain.geometry[7]) < tiles.MAX_MOVE_M
    with pytest.raises(ValueError, match="20 m: E2 at zoom 7 by up to 3[0-9] m$"):
        tiles.on_the_grid(plain, {"E1": 8, "E2": 7})
