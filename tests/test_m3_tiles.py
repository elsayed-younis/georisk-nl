"""randstad_tiles rule: tiles are the H3 parents of the AOI res 9 cells (not hexagon geometry)."""
import sys
from pathlib import Path

import geopandas as gpd
import h3
import shapely
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m3_fusion"))
from generate_tiles import aoi_cells, tiles_for  # noqa: E402


def test_every_cell_has_its_parent_tile_and_counts_add_up():
    # a 20 x 15 km rectangle in EPSG:28992 around Utrecht
    aoi = gpd.GeoDataFrame(geometry=[box(128000, 448000, 148000, 463000)], crs=28992)
    cells = aoi_cells(aoi)
    tiles = tiles_for(cells)
    assert cells and all(h3.cell_to_parent(c, 5) in tiles for c in cells)
    assert sum(tiles.values()) == len(cells)
    # tiling partitions the cells: children of different tiles never overlap
    seen = set()
    for t in tiles:
        part = {c for c in cells if h3.cell_to_parent(c, 5) == t}
        assert not (part & seen)
        seen |= part
    assert seen == cells


def test_aoi_cells_equal_the_geometric_overlap_for_a_multi_part_aoi():
    """Several rows that share borders, an islet smaller than a cell and a hole: the cells are exactly those whose
    hexagon intersects the land in EPSG:28992. The rule may not depend on a union made after the reprojection
    (reprojected provinces are not always valid polygons, and such a union differs between machines)."""
    from shapely.geometry import Point, Polygon

    from m3_utils import cells_gdf

    west = Polygon([(128000, 448000), (138000, 448000), (138000, 463000), (128000, 463000)],
                   [[(131000, 452000), (134000, 452000), (134000, 456000), (131000, 456000)]])       # with a lake
    east = box(138000, 448000, 148000, 463000)                                                      # shares a border
    islet = Point(151000, 455000).buffer(15)                                                        # ~700 m2
    # vertices every 50 m, like a real boundary: H3 joins vertices by straight lines in lon/lat, so a 15 km edge with
    # two vertices would sit about half a metre off the same edge in EPSG:28992
    aoi = gpd.GeoDataFrame(geometry=[shapely.segmentize(g, 50) for g in (west, east, islet)], crs=28992)
    cells = aoi_cells(aoi)
    land = aoi.geometry.union_all()
    # candidates: every cell within two rings of a found cell, so cells the rule missed would show up
    cand = sorted({n for c in cells for n in h3.grid_disk(c, 2)})
    g = cells_gdf(cand)
    truth = {c for c, hit in zip(cand, g.geometry.intersects(land)) if hit}
    assert cells == truth
    assert any(h3.latlng_to_cell(lat, lng, 9) in cells for lng, lat in
               gpd.GeoSeries([islet.centroid], crs=28992).to_crs(4326).apply(lambda p: (p.x, p.y)))   # the islet counts
    # row order and how the land is split into rows do not change the result
    assert aoi_cells(aoi.iloc[::-1]) == cells
    assert aoi_cells(gpd.GeoDataFrame(geometry=[land], crs=28992)) == cells


def test_land_area_in_blocks_equals_the_one_shot_intersection():
    """build_cells.land_area cuts the land into squares first (speed); the areas must be those of the plain
    intersection, also for cells that straddle a square edge, lie in a lake, or lie outside the land."""
    import numpy as np
    from shapely.geometry import Polygon

    import build_cells as bc
    from m3_utils import cells_gdf

    land = Polygon([(128000, 448000), (148000, 448500), (147000, 463000), (129000, 462000)],
                   [[(131000, 452000), (134000, 452000), (134000, 456000), (131000, 456000)]])
    aoi = gpd.GeoDataFrame(geometry=[shapely.segmentize(land, 50)], crs=28992)
    found = aoi_cells(aoi)
    cells = sorted({n for c in found for n in h3.grid_disk(c, 3)})          # with cells in the lake and outside
    g = cells_gdf(cells)
    one_shot = g.geometry.intersection(aoi.geometry.iloc[0]).area.to_numpy()
    for block in (2500, 10000):                                             # many squares, and few
        got = bc.land_area(g.geometry, aoi.geometry.iloc[0], block_m=block)
        assert np.allclose(got, one_shot, rtol=0, atol=1e-6), float(np.abs(got - one_shot).max())
    assert (one_shot == 0).any() and (one_shot > 0).any() and (np.isclose(one_shot, g.geometry.area)).any()
    cov = (bc.land_area(g.geometry, aoi.geometry.iloc[0]) / g.geometry.area)
    assert cov.between(0, 1 + 1e-12).all() and set(g.loc[cov > 0, "h3_id"]) == found
