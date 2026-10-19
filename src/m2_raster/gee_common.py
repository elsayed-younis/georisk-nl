"""Shared Google Earth Engine helpers for the M2 export scripts.

- team grid (Utrecht AOI bbox snapped to 10 m, EPSG:28992)
- common CLI (--out, --force)
- direct GeoTIFF download on that exact grid, with a stats printout
"""
import argparse
import math
from pathlib import Path

import ee
import geopandas as gpd
import numpy as np
import rasterio
import requests

from config import AOI_PATH, DATA_DIR, GEE_PROJECT_ID, TARGET_CRS
from raster_utils import NODATA

RES = 10
START_YEAR, END_YEAR = 2022, 2026
MAX_DIRECT_MB = 45          # GEE direct download limit is about 48 MB
BRONZE = DATA_DIR / "bronze"


def parse_args(default_name):
    p = argparse.ArgumentParser(description=f"Export raw layer to {default_name}")
    p.add_argument("--out", type=Path, default=BRONZE / default_name,
                   help="output GeoTIFF (default: data/m2/bronze/%s)" % default_name)
    p.add_argument("--force", action="store_true", help="overwrite if the output exists")
    return p.parse_args()


def should_skip(args):
    if args.out.exists() and not args.force:
        print(f"exists, skipped (use --force to overwrite): {args.out}")
        return True
    return False


def init_ee():
    if not GEE_PROJECT_ID:
        raise SystemExit("GEE_PROJECT_ID is missing: put it in .env")
    ee.Initialize(project=GEE_PROJECT_ID)


def team_grid():
    """AOI bbox snapped outward to the 10 m grid."""
    minx, miny, maxx, maxy = gpd.read_file(AOI_PATH).total_bounds
    minx, miny = math.floor(minx / RES) * RES, math.floor(miny / RES) * RES
    maxx, maxy = math.ceil(maxx / RES) * RES, math.ceil(maxy / RES) * RES
    grid = {
        "bounds": (minx, miny, maxx, maxy),
        "width": int((maxx - minx) // RES),
        "height": int((maxy - miny) // RES),
        "region": ee.Geometry.Rectangle([minx, miny, maxx, maxy], proj=TARGET_CRS, geodesic=False),
    }
    print("Team grid bounds:", grid["bounds"], "|", grid["width"], "x", grid["height"], "px")
    return grid


def summer_filter():
    """June-August of every year from START_YEAR to END_YEAR."""
    return ee.Filter.Or(*[
        ee.Filter.date(f"{y}-06-01", f"{y}-09-01") for y in range(START_YEAR, END_YEAR + 1)
    ])


def print_stats(path):
    with rasterio.open(path) as s:
        a = s.read(1)
        print("size:", s.width, "x", s.height, "| crs:", s.crs, "| bounds:", tuple(s.bounds))
    v = a[np.isfinite(a) & (a != NODATA)]
    print(f"valid px: {v.size} of {a.size} | min/max/mean: {v.min():.3f} / {v.max():.3f} / {v.mean():.3f}")


def download_layer(image, out, grid):
    """Download `image` as GeoTIFF on the team grid. Masked pixels become -9999, float32."""
    minx, _, _, maxy = grid["bounds"]
    width, height = grid["width"], grid["height"]
    expected_mb = width * height * 4 / 1e6
    print(f"Expected size: {width} x {height} px = ~{expected_mb:.1f} MB")
    assert expected_mb < MAX_DIRECT_MB, "Too big for direct download"

    url = image.unmask(NODATA).toFloat().getDownloadURL({
        "crs": TARGET_CRS,
        "crs_transform": [RES, 0, minx, 0, -RES, maxy],
        "dimensions": f"{width}x{height}",
        "format": "GEO_TIFF",
    })
    r = requests.get(url, timeout=900)
    if r.status_code != 200:
        raise RuntimeError(f"GEE download failed ({r.status_code}): {r.text[:500]}")
    print("Content-Type:", r.headers.get("Content-Type"), "| bytes:", len(r.content))

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(r.content)
    print("saved:", out)
    print_stats(out)
