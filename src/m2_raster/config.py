"""Central configuration for M2 (raster engineer).

Everything here is derived from the shared contracts (docs/SCHEMA.md v1.1) and
config/golden_tile.yaml. The Golden Tile cells come from src/common/tiles.py
(single source of truth, 12 contiguous H3 res-6 cells). No secrets are stored
here (they live in .env).
"""
import math
import os
import sys
from pathlib import Path

import h3
import yaml
from dotenv import load_dotenv
from pyproj import Transformer
from shapely.geometry import Polygon
from shapely.ops import transform, unary_union

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

# make `import common...` work when a script is run directly from src/m2_raster
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from common.tiles import golden_cells  # noqa: E402

# ---- run mode -------------------------------------------------------------
RUN_MODE = os.getenv("RUN_MODE", "sample").strip().lower()
if RUN_MODE not in ("sample", "prod"):
    raise RuntimeError(f"RUN_MODE must be 'sample' or 'prod', got {RUN_MODE!r}")

# ---- raster contract (SCHEMA.md section 2) --------------------------------
CRS = "EPSG:28992"
NODATA = -9999.0
DTYPE = "float32"
GRID_SNAP_M = 30  # multiple of 5, 10 and 30 -> all native grids share one origin

# ---- prod target area (design rev 2.4) -------------------------------------
# Bounds of silver/aoi/randstad_land (M1, run 20261121T212022536Z-0afb),
# (minx, miny, maxx, maxy) in EPSG:28992, measured from the parquet.
PROD_AOI_BOUNDS = (46752.0, 407884.0, 197632.0, 581000.0)
PROD_AOI_MARGIN_M = 500

# LST valid range in degrees C. M0 widened it to [-10, 70] (applies in prod);
# the Golden Tile was published with [-10, 60] and is not re-run.
# NOTE: not wired into export_lst.py yet (that file has its own range).
LST_VALID_RANGE_C = {"sample": (-10.0, 60.0), "prod": (-10.0, 70.0)}[RUN_MODE]

# ---- local folders (data/ is git-ignored) ---------------------------------
DATA = ROOT / "data" / "m2"
BRONZE = DATA / "bronze"
WORK = DATA / "work"
SILVER = DATA / "silver" / "rasters"
for _p in (BRONZE, WORK, SILVER):
    _p.mkdir(parents=True, exist_ok=True)


def _snap_out(bounds, step=GRID_SNAP_M):
    minx, miny, maxx, maxy = bounds
    return (
        math.floor(minx / step) * step,
        math.floor(miny / step) * step,
        math.ceil(maxx / step) * step,
        math.ceil(maxy / step) * step,
    )


def golden_tile():
    """Return dict with the H3 cells, bbox (EPSG:28992, snapped) and area of the Golden Tile.

    Cells come from common.tiles.golden_cells(), using the parameters in
    config/golden_tile.yaml (center.lat/lng, h3_resolution, cell_count).
    """
    with open(ROOT / "config" / "golden_tile.yaml", encoding="utf-8") as f:
        g = yaml.safe_load(f)
    cells = sorted(golden_cells(
        lat=g["center"]["lat"],
        lng=g["center"]["lng"],
        res=g["h3_resolution"],
        count=g["cell_count"],
    ))

    to_rd = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
    polys = []
    for c in cells:
        ring = [(lng, lat) for lat, lng in h3.cell_to_boundary(c)]  # h3 v4 returns (lat, lng)
        polys.append(transform(to_rd, Polygon(ring)))
    union = unary_union(polys)

    approx = g.get("approx_area_km2")
    expected = (approx * 0.9, approx * 1.1) if approx else (0.0, float("inf"))  # +-10% (assumption)
    return {
        "cells": cells,
        "bbox": _snap_out(union.bounds),
        "area_km2": union.area / 1e6,
        "expected_area_km2_range": expected,
    }


def prod_bbox():
    """AOI bounds + margin, snapped outward to GRID_SNAP_M (EPSG:28992).

    Pure computation, no I/O. Expected: (46230, 407370, 198150, 581520).
    """
    minx, miny, maxx, maxy = PROD_AOI_BOUNDS
    m = PROD_AOI_MARGIN_M
    return _snap_out((minx - m, miny - m, maxx + m, maxy + m))


def target_area():
    """Area every export script should process, chosen by RUN_MODE.

    sample -> the Golden Tile (unchanged). prod -> blocked until M0 gives the go
    (use prod_bbox() directly only for planning and checks).
    """
    if RUN_MODE == "sample":
        return golden_tile()
    raise NotImplementedError(
        "RUN_MODE=prod is not enabled: waiting for M0's go "
        "(see docs/m2_prod_design.md section 3)."
    )


if __name__ == "__main__":
    t = golden_tile()
    lo, hi = t["expected_area_km2_range"]
    w = (t["bbox"][2] - t["bbox"][0]) / 1000
    h = (t["bbox"][3] - t["bbox"][1]) / 1000
    print("RUN_MODE      :", RUN_MODE)
    print("cells         :", len(t["cells"]))
    print("tile area km2 :", round(t["area_km2"], 1), f"(expected {lo:.1f}-{hi:.1f})")
    print("bbox 28992    :", t["bbox"])
    print("bbox size km  :", round(w, 1), "x", round(h, 1))
    print("data folder   :", DATA)
    pb = prod_bbox()
    pw, ph = pb[2] - pb[0], pb[3] - pb[1]
    print("prod bbox     :", pb, f"({pw / 1000:.1f} x {ph / 1000:.1f} km)")
    for res in (5, 10, 30):
        print(f"prod pixels {res:>2} m:", f"{(pw / res) * (ph / res) / 1e6:.0f} M")
