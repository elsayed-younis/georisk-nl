"""M2 prod: NDVI 10 m from Sentinel-2 SR Harmonized (GEE) over a big bbox.

Same logic as export_ndvi.py (Jun-Aug 2022-2026 median, SCL 3/8/9/10/11 removed, same 620 px
windows) but it never holds the whole mosaic in RAM: every window goes to disk (raw tiles kept
in bronze), the mosaic is assembled window by window, and a re-run reuses finished windows.
A window that cannot be downloaded stops the run: missing is never turned into zero.
No AOI clipping is applied here.

Usage:
  # test on the Golden Tile bbox (no --confirm-prod needed)
  python src/m2_raster/export_ndvi_prod.py --bbox 125580 443190 150120 466020 --out-dir data/m2/work/ndvi_prod_test
  # full prod bbox
  python src/m2_raster/export_ndvi_prod.py --confirm-prod
"""
import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import ee
import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import BRONZE, CRS, NODATA, WORK, prod_bbox  # noqa: E402
from export_ndvi import END, RES, START, mask_scl  # noqa: E402
from gee_utils import MIN_TILE_PX, MemoryLimit, _download_tile  # noqa: E402
from raster_utils import check_raster, write_cog, write_sidecar  # noqa: E402

TILE_PX = 620
BLOCK = 512


def windows(width, height, tile_px=TILE_PX):
    return [(r, c, min(tile_px, height - r), min(tile_px, width - c))
            for r in range(0, height, tile_px) for c in range(0, width, tile_px)]


def split(r, c, h, w):
    h2, w2 = max(h // 2, 1), max(w // 2, 1)
    parts = [(r, c, h2, w2), (r, c + w2, h2, w - w2),
             (r + h2, c, h - h2, w2), (r + h2, c + w2, h - h2, w - w2)]
    return [p for p in parts if p[2] > 0 and p[3] > 0]


def fetch_window(download, image, bbox, tiles_dir, win, prefix="ndvi"):
    """Download one window (splitting it if GEE refuses). Returns [(window, path), ...]."""
    r, c, h, w = win
    out = tiles_dir / f"{prefix}_r{r}_c{c}_{h}x{w}.tif"
    marker = out.with_suffix(".split")
    if out.exists():
        return [(win, out)]
    if not marker.exists():
        minx, maxy = bbox[0] + c * RES, bbox[3] - r * RES
        part = out.with_suffix(".part")
        try:
            download(image, (minx, maxy - h * RES, minx + w * RES, maxy), RES, prefix, part)
        except MemoryLimit:
            if h <= MIN_TILE_PX and w <= MIN_TILE_PX:
                raise RuntimeError("GEE memory limit even on a tiny tile")
            marker.touch()  # a re-run goes straight to the 4 parts
        else:
            part.replace(out)
            return [(win, out)]
    return [done for p in split(r, c, h, w)
            for done in fetch_window(download, image, bbox, tiles_dir, p, prefix=prefix)]


def download_all(download, image, bbox, tiles_dir, workers, res=RES, tile_px=TILE_PX, prefix="ndvi"):
    width = int(round((bbox[2] - bbox[0]) / res))
    height = int(round((bbox[3] - bbox[1]) / res))
    jobs = windows(width, height, tile_px=tile_px)
    tiles_dir.mkdir(parents=True, exist_ok=True)
    print(f"grid {width} x {height} px ({width * height / 1e6:.0f} M), {len(jobs)} windows, {workers} workers", flush=True)
    tiles, failed, t0 = [], [], time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(fetch_window_res, download, image, bbox, tiles_dir, j, res, prefix): j for j in jobs}
        for k, f in enumerate(as_completed(futures), 1):
            try:
                tiles += f.result()
            except Exception as e:
                failed.append((futures[f], str(e)[:200]))
                print(f"  FAILED window {futures[f]}: {str(e)[:200]}", flush=True)
            if k % 25 == 0 or k == len(jobs):
                print(f"  {k}/{len(jobs)} ({time.time() - t0:.0f} s, {len(failed)} failed)", flush=True)
    if failed:
        raise SystemExit(f"{len(failed)} windows failed. Run the same command again to retry only those.")
    return tiles, width, height


def fetch_window_res(download, image, bbox, tiles_dir, win, res=RES, prefix="ndvi"):
    """Download one window at arbitrary resolution `res` (splitting if GEE refuses)."""
    r, c, h, w = win
    out = tiles_dir / f"{prefix}_r{r}_c{c}_{h}x{w}.tif"
    marker = out.with_suffix(".split")
    if out.exists():
        return [(win, out)]
    if not marker.exists():
        minx, maxy = bbox[0] + c * res, bbox[3] - r * res
        part = out.with_suffix(".part")
        try:
            download(image, (minx, maxy - h * res, minx + w * res, maxy), res, prefix, part)
        except MemoryLimit:
            if h <= MIN_TILE_PX and w <= MIN_TILE_PX:
                raise RuntimeError("GEE memory limit even on a tiny tile")
            marker.touch()
        else:
            part.replace(out)
            return [(win, out)]
    return [done for p in split(r, c, h, w)
            for done in fetch_window_res(download, image, bbox, tiles_dir, p, res=res, prefix=prefix)]


def assemble(tiles, bbox, width, height, out_tif, res=RES):
    profile = dict(driver="GTiff", width=width, height=height, count=1, dtype="float32", crs=CRS,
                   transform=from_origin(bbox[0], bbox[3], res, res), nodata=NODATA, tiled=True,
                   blockxsize=BLOCK, blockysize=BLOCK, compress="deflate", BIGTIFF="IF_SAFER")
    covered = 0
    with rasterio.open(out_tif, "w", **profile) as dst:
        for (r, c, h, w), path in sorted(tiles):
            with rasterio.open(path) as s:
                arr = s.read(1).astype("float32")
            if arr.shape != (h, w):
                raise SystemExit(f"{path.name}: got {arr.shape}, expected {(h, w)} - delete it and re-run")
            arr[~np.isfinite(arr)] = NODATA
            dst.write(arr, 1, window=Window(c, r, w, h))
            covered += h * w
    if covered != width * height:
        raise SystemExit(f"windows cover {covered} px, expected {width * height}")


def main():
    from prod_common import mask_tif_to_cog, write_prod_qa

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bbox", nargs=4, type=int, metavar=("MINX", "MINY", "MAXX", "MAXY"))
    ap.add_argument("--out-dir", default=str(WORK / "prod_products" / "ndvi"))
    ap.add_argument("--confirm-prod", action="store_true", help="required for the default prod bbox")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--mask-aoi", action=argparse.BooleanOptionalAction, default=None,
                    help="mask outside randstad_land + 500 m (default: True for prod bbox, False for --bbox)")
    a = ap.parse_args()
    if a.bbox is None and not a.confirm_prod:
        raise SystemExit("the default is the full prod bbox: add --confirm-prod")
    bbox = [int(v) for v in (a.bbox or prod_bbox())]
    if any(v % RES for v in bbox) or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
        raise SystemExit(f"bad bbox {bbox}: need multiples of {RES} m")
    do_mask = (a.bbox is None) if a.mask_aoi is None else a.mask_aoi

    t_start = time.time()
    ee.Initialize(project=os.getenv("GEE_PROJECT_ID"))
    region = ee.Geometry.Rectangle(bbox, proj=CRS, geodesic=False)
    raw = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
           .filterBounds(region)
           .filterDate(START, END)
           .filter(ee.Filter.calendarRange(6, 8, "month")))
    n_scenes = raw.size().getInfo()
    print("bbox:", bbox, "| scenes (Jun-Aug 2022-2026):", n_scenes)
    image = (raw.map(mask_scl)
             .map(lambda i: i.normalizedDifference(["B8", "B4"]).rename("ndvi"))
             .median()
             .toFloat()
             .unmask(NODATA))

    tiles_dir = BRONZE / "ndvi_prod_tiles" / "_".join(map(str, bbox))
    tiles, width, height = download_all(_download_tile, image, bbox, tiles_dir, a.workers)

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp, out = out_dir / "ndvi_mosaic_tmp.tif", out_dir / "ndvi.tif"
    print("assembling mosaic ...", flush=True)
    assemble(tiles, bbox, width, height, tmp)
    steps = [
        "COPERNICUS/S2_SR_HARMONIZED, months 6-8 of 2022-2026",
        f"{n_scenes} scenes over the area",
        "cloud mask: SCL classes 3, 8, 9, 10, 11 removed",
        "NDVI = (B8 - B4) / (B8 + B4)",
        "per-pixel median over all valid observations",
        "exported by GEE to EPSG:28992 at 10 m in windows, mosaicked on disk, nodata -9999",
    ]
    if do_mask:
        print("masking to randstad_land + 500 m & writing COG ...", flush=True)
        cov_stats = mask_tif_to_cog(tmp, out)
        steps.append("masked to NoData (-9999) outside randstad_land + 500 m, converted to COG")
    else:
        print("writing COG ...", flush=True)
        write_cog(tmp, out)
        cov_stats = None
    tmp.unlink()

    write_sidecar(
        out,
        source_resolution_m=10,
        output_resolution_m=10,
        resampling_method="nearest (GEE default when reprojecting to EPSG:28992)",
        acquisition_period="2022-06-01/2026-08-31 (summers Jun-Aug)",
        processing_steps=steps,
        effective_resolution_note="Native 10 m; no resolution change.",
    )
    if cov_stats is not None:
        qa = write_prod_qa("ndvi", out, cov_stats, "randstad_land + 500 m", vmin=-1.0, vmax=1.0)
        print("OK ->", out, "| QA checks:", qa["checks"])
    else:
        stats = check_raster(out, vmin=-1, vmax=1)
        print("\nOK ->", out)
        for k, v in stats.items():
            print(f"  {k}: {v}")
    print(f"TOTAL time: {time.time() - t_start:.0f} s")


if __name__ == "__main__":
    main()
