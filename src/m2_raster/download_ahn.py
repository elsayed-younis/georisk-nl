"""Download AHN DTM (PDOK WCS, coverage dtm_05m) at 5 m, in tiles, into bronze (raw, unmodified).

The coverage is 0.5 m natively; the 5 m grid is produced server-side with WCS SCALESIZE.
Area = Utrecht AOI bbox snapped to the 10 m team grid + 1 km buffer (for flow accumulation).

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\download_ahn.py
"""
import math
import time

import geopandas as gpd
import rasterio
import requests

from config import AOI_PATH, DATA_DIR

URL = "https://service.pdok.nl/rws/ahn/wcs/v1_0"
COVERAGE = "dtm_05m"
RES = 5            # metres, requested via SCALESIZE
TILE_M = 6000      # tile size in metres (1200 x 1200 px at 5 m)
BUFFER_M = 1000
GRID = 10          # team grid, so the buffered bbox stays aligned with it
RETRIES = 3

OUT_DIR = DATA_DIR / "bronze" / "ahn_dtm_5m"
OUT_DIR.mkdir(parents=True, exist_ok=True)

gdf = gpd.read_file(AOI_PATH)
minx, miny, maxx, maxy = gdf.total_bounds
minx = math.floor(minx / GRID) * GRID - BUFFER_M
miny = math.floor(miny / GRID) * GRID - BUFFER_M
maxx = math.ceil(maxx / GRID) * GRID + BUFFER_M
maxy = math.ceil(maxy / GRID) * GRID + BUFFER_M
print("Buffered bbox:", (minx, miny, maxx, maxy))


def tile_ok(path, x0, y0, x1, y1):
    """True if the file exists, opens, and matches the requested size and bounds."""
    if not path.exists():
        return False
    try:
        with rasterio.open(path) as s:
            return (
                s.width == (x1 - x0) // RES
                and s.height == (y1 - y0) // RES
                and abs(s.bounds.left - x0) < 1e-6
                and abs(s.bounds.bottom - y0) < 1e-6
            )
    except Exception:
        return False


tiles = []
for x0 in range(minx, maxx, TILE_M):
    for y0 in range(miny, maxy, TILE_M):
        tiles.append((x0, y0, min(x0 + TILE_M, maxx), min(y0 + TILE_M, maxy)))
print("Tiles:", len(tiles))

total = 0
for i, (x0, y0, x1, y1) in enumerate(tiles, 1):
    path = OUT_DIR / f"ahn_dtm_5m_x{x0}_y{y0}.tif"
    if tile_ok(path, x0, y0, x1, y1):
        print(f"[{i}/{len(tiles)}] exists, skipped: {path.name}")
        total += path.stat().st_size
        continue

    nx, ny = (x1 - x0) // RES, (y1 - y0) // RES
    params = [
        ("SERVICE", "WCS"),
        ("VERSION", "2.0.1"),
        ("REQUEST", "GetCoverage"),
        ("COVERAGEID", COVERAGE),
        ("FORMAT", "image/tiff"),
        ("SUBSET", f"x({x0},{x1})"),
        ("SUBSET", f"y({y0},{y1})"),
        ("SCALESIZE", f"x({nx}),y({ny})"),
    ]
    for attempt in range(1, RETRIES + 1):
        try:
            r = requests.get(URL, params=params, timeout=600)
            r.raise_for_status()
            if "tiff" not in (r.headers.get("Content-Type") or "").lower():
                raise RuntimeError("Not a TIFF: " + r.text[:500])
            path.write_bytes(r.content)
            if not tile_ok(path, x0, y0, x1, y1):
                raise RuntimeError("Downloaded tile does not match requested size/bounds")
            break
        except Exception as e:
            print(f"   attempt {attempt}/{RETRIES} failed: {e}")
            if attempt == RETRIES:
                raise
            time.sleep(5 * attempt)
    total += path.stat().st_size
    print(f"[{i}/{len(tiles)}] ok: {path.name} | {nx} x {ny} px | {path.stat().st_size / 1e6:.1f} MB")
    time.sleep(1)

print(f"Done. {len(tiles)} tiles, {total / 1e6:.1f} MB total in {OUT_DIR}")
