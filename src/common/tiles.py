import math
import h3

DEFAULT_LAT = 52.0907
DEFAULT_LNG = 5.1214
DEFAULT_RES = 6
DEFAULT_COUNT = 12


def golden_cells(
    lat: float = DEFAULT_LAT,
    lng: float = DEFAULT_LNG,
    res: int = DEFAULT_RES,
    count: int = DEFAULT_COUNT,
) -> list[str]:
    """Returns exactly 12 spatially contiguous H3 res 6 cells around Utrecht."""
    center = h3.latlng_to_cell(lat, lng, res)
    core = list(h3.grid_disk(center, 1))  # 7 contiguous cells (center + ring 1)
    if count <= len(core):
        return sorted(core)[:count]

    ring2 = set(h3.grid_disk(center, 2)) - set(core)

    def _bearing(cell: str) -> float:
        clat, clng = h3.cell_to_latlng(cell)
        return math.atan2(clat - lat, clng - lng)

    ring2_arc = sorted(ring2, key=_bearing)
    needed = count - len(core)
    return sorted(core) + ring2_arc[:needed]


def sample_tile(
    lat: float = DEFAULT_LAT,
    lng: float = DEFAULT_LNG,
    tile_res: int = 5,
) -> str:
    """Returns a single Res 5 processing tile."""
    return h3.latlng_to_cell(lat, lng, tile_res)
