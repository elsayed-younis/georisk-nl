import h3

def golden_cells(lat: float = 52.0907, lng: float = 5.1214, res: int = 6):
    """Returns 12 contiguous H3 res 6 cells around Utrecht (Golden Tile)."""
    center = h3.latlng_to_cell(lat, lng, res)
    cells = list(h3.grid_disk(center, 2))
    return sorted(cells)[:12]

def sample_tile(lat: float = 52.0907, lng: float = 5.1214, tile_res: int = 5):
    """Returns a single Res 5 processing tile."""
    return h3.latlng_to_cell(lat, lng, tile_res)
