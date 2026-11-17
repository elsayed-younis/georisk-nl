"""Central configuration for M2 (raster engineer).

Everything here is derived from the shared contracts (docs/SCHEMA.md) and
config/golden_tile.yaml. No secrets are stored here (they live in .env).
"""
import math
import os
from pathlib import Path

import h3
import yaml
from dotenv import load_dotenv
from pyproj import Transformer
from shapely.geometry import Polygon
from shapely.ops import transform, unary_union

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

# ---- run mode -------------------------------------------------------------
RUN_MODE = os.getenv("RUN_MODE", "sample").strip().lower()
if RUN_MODE not in ("sample", "prod"):
    raise RuntimeError(f"RUN_MODE must be 'sample' or 'prod', got {RUN_MODE!r}")

# ---- raster contract (SCHEMA.md section 2) --------------------------------
CRS = "EPSG:28992"
NODATA = -9999.0
DTYPE = "float32"
GRID_SNAP_M = 30  # multiple of 5, 10 and 30 -> all native grids share one origin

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
    """Return dict with the H3 cells, bbox (EPSG:28992, snapped) and area of the Golden Tile."""
    with open(ROOT / "config" / "golden_tile.yaml", encoding="utf-8") as f:
        g = yaml.safe_load(f)["golden_tile"]
    center = h3.latlng_to_cell(g["center_lat"], g["center_lng"], g["resolution"])
    cells = sorted(h3.grid_disk(center, g["ring"]))

    to_rd = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
    polys = []
    for c in cells:
        ring = [(lng, lat) for lat, lng in h3.cell_to_boundary(c)]  # h3 v4 returns (lat, lng)
        polys.append(transform(to_rd, Polygon(ring)))
    union = unary_union(polys)
    return {
        "cells": cells,
        "bbox": _snap_out(union.bounds),
        "area_km2": union.area / 1e6,
        "expected_area_km2_range": g["expected_area_km2_range"],
    }


if __name__ == "__main__":
    t = golden_tile()
    lo, hi = t["expected_area_km2_range"]
    w = (t["bbox"][2] - t["bbox"][0]) / 1000
    h = (t["bbox"][3] - t["bbox"][1]) / 1000
    print("RUN_MODE      :", RUN_MODE)
    print("cells         :", len(t["cells"]))
    print("tile area km2 :", round(t["area_km2"], 1), f"(expected {lo}-{hi})")
    print("bbox 28992    :", t["bbox"])
    print("bbox size km  :", round(w, 1), "x", round(h, 1))
    print("data folder   :", DATA)
