"""randstad_tiles rule: tiles are the H3 parents of the AOI res 9 cells (not hexagon geometry)."""
import sys
from pathlib import Path

import geopandas as gpd
import h3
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
