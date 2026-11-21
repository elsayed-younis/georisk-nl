"""Shared GEE helper for M2: download an ee.Image over a bbox in parallel windows.

GEE refuses big requests ("User memory limit exceeded"), so the area is cut into
windows. Windows are downloaded in parallel (several workers); a window that GEE
refuses is split into 4 and retried. Raw GEE tiles are kept as-is in bronze, and a
re-run reuses tiles that were already downloaded.
"""
import io
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ee
import numpy as np
import rasterio
import requests
from rasterio.transform import from_origin

from config import CRS

MIN_TILE_PX = 100


class MemoryLimit(Exception):
    pass


def _download_tile(image, bbox, res, name, out_tif, retries=4):
    minx, miny, maxx, maxy = bbox
    d = res * 0.05  # inset: a region exactly on pixel edges can make GEE return an extra pixel
    params = {
        "name": name,
        "format": "GEO_TIFF",
        "crs": CRS,
        "crs_transform": [res, 0, minx, 0, -res, maxy],
        "region": ee.Geometry.Rectangle([minx + d, miny + d, maxx - d, maxy - d], proj=CRS, geodesic=False),
    }
    last = None
    for attempt in range(1, retries + 1):
        try:
            url = image.getDownloadURL(params)
            r = requests.get(url, timeout=600)
            if r.status_code != 200:
                if "memory limit" in r.text.lower():
                    raise MemoryLimit(r.text[:200])
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
            data = r.content
            if data[:2] == b"PK":  # GEE sometimes returns a zip
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    tif_name = [n for n in z.namelist() if n.lower().endswith(".tif")][0]
                    data = z.read(tif_name)
            out_tif.write_bytes(data)
            return
        except MemoryLimit:
            raise
        except Exception as e:  # network hiccups, rate limits, etc.
            last = e
            time.sleep(4 * attempt)
    raise RuntimeError(f"tile download failed after {retries} tries: {last}")


def _fetch(ctx, row0, col0, h, w):
    res, minx, maxy = ctx["res"], ctx["minx"], ctx["maxy"]
    x0 = minx + col0 * res
    y1 = maxy - row0 * res
    bbox = (x0, y1 - h * res, x0 + w * res, y1)
    out = ctx["tiles_dir"] / f"{ctx['prefix']}_r{row0}_c{col0}_{h}x{w}.tif"
    try:
        if not out.exists():
            _download_tile(ctx["image"], bbox, res, ctx["prefix"], out)
            with ctx["lock"]:
                ctx["n_new"] += 1
                print(f"  tile r{row0} c{col0} ({h}x{w}) downloaded", flush=True)
    except MemoryLimit:
        if h <= MIN_TILE_PX and w <= MIN_TILE_PX:
            raise RuntimeError("GEE memory limit even on a tiny tile")
        with ctx["lock"]:
            print(f"  tile r{row0} c{col0} ({h}x{w}) too big for GEE -> splitting", flush=True)
        h2, w2 = max(h // 2, 1), max(w // 2, 1)
        for (r, c, hh, ww) in [(row0, col0, h2, w2), (row0, col0 + w2, h2, w - w2),
                               (row0 + h2, col0, h - h2, w2), (row0 + h2, col0 + w2, h - h2, w - w2)]:
            if hh > 0 and ww > 0:
                _fetch(ctx, r, c, hh, ww)
        return
    with rasterio.open(out) as ds:
        arr = ds.read(1)
    assert arr.shape == (h, w), f"{out.name}: got {arr.shape}, expected {(h, w)}"
    ctx["mosaic"][row0:row0 + h, col0:col0 + w] = arr


def download_mosaic(image, bbox, res, tiles_dir, prefix, nodata, dtype="float32",
                    tile_px=620, workers=4):
    """Download `image` over `bbox` (EPSG:28992) at `res` m. Returns (array, rasterio transform)."""
    minx, miny, maxx, maxy = bbox
    width = int(round((maxx - minx) / res))
    height = int(round((maxy - miny) / res))
    tiles_dir = Path(tiles_dir)
    tiles_dir.mkdir(parents=True, exist_ok=True)
    ctx = {
        "image": image, "res": res, "minx": minx, "maxy": maxy, "tiles_dir": tiles_dir,
        "prefix": prefix, "lock": threading.Lock(), "n_new": 0,
        "mosaic": np.full((height, width), nodata, dtype=dtype),
    }
    jobs = []
    for row0 in range(0, height, tile_px):
        for col0 in range(0, width, tile_px):
            jobs.append((row0, col0, min(tile_px, height - row0), min(tile_px, width - col0)))
    print(f"grid {width} x {height} px, {len(jobs)} windows, {workers} parallel workers", flush=True)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for f in [ex.submit(_fetch, ctx, *j) for j in jobs]:
            f.result()  # re-raises any worker error
    print(f"download done in {time.time() - t0:.0f} s ({ctx['n_new']} new tiles)", flush=True)
    mosaic = ctx["mosaic"]
    if np.issubdtype(mosaic.dtype, np.floating):
        mosaic[~np.isfinite(mosaic)] = nodata
    return mosaic, from_origin(minx, maxy, res, res)
