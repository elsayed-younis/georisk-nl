"""export_ahn_prod.py - M2 prod: DTM 5 m (intermediate) and nDSM 5 m (product) over a big bbox.

Same logic as export_ahn.py (PDOK AHN WCS, server-side 0.5 m -> 5 m, DTM gap fill, nDSM = DSM - DTM,
negatives -> 0, NoData -9999) but built so that it never holds a whole mosaic in RAM:
  1. download 1024x1024 px WCS windows (threads, retries, resume; raw tiles stay in bronze)
  2. assemble DTM and DSM mosaics on DISK (window by window)
  3. fill gaps + compute nDSM in row strips (with a margin so the fill is the same as on the full array)
  4. nDSM -> COG + sidecar

Outputs (NOT in silver; the sample files are not touched):
  <out-dir>/dtm_5m.tif   plain tiled GeoTIFF, filled DTM, input for hydro_core.py
  <out-dir>/ndsm.tif     COG, product
  <out-dir>/ndsm.json    sidecar
  <out-dir>/ndsm_qa_notes.json

Missing windows are never turned into zero: a window that cannot be downloaded stops the run, unless
--allow-missing-windows is given (then it stays NoData and is listed in ndsm_qa_notes.json).

Usage:
  # test on a small bbox (here: the Golden Tile) - no --confirm-prod needed for a non-default bbox
  python src/m2_raster/export_ahn_prod.py --bbox 125580 443190 150120 466020 --out-dir data/m2/work/ahn_prod_test
  # full prod bbox
  python src/m2_raster/export_ahn_prod.py --confirm-prod

STATUS: written but NOT yet run (PDOK WCS, big windows and the real prod bbox are all untested).
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.fill import fillnodata
from rasterio.transform import from_origin
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import BRONZE, CRS, NODATA, WORK  # noqa: E402
from raster_utils import write_sidecar  # noqa: E402

URL = "https://service.pdok.nl/rws/ahn/wcs/v1_0"
RES = 5
TILE_PX = 1024            # multiple of the 512 output block, so every block is written once
WORKERS = 3
FILL_DISTANCE_PX = 8
STRIP_ROWS = 2048         # multiple of 512
MARGIN_ROWS = 2 * FILL_DISTANCE_PX
# prod bbox from the AOI (+500 m, snapped to 30 m), see docs/m2_prod_design.md rev 2.5
DEFAULT_BBOX = (46230, 407370, 198150, 581520)
COVERAGES = ("dtm_05m", "dsm_05m")


def grid_jobs(bbox):
    minx, miny, maxx, maxy = bbox
    width, height = int(round((maxx - minx) / RES)), int(round((maxy - miny) / RES))
    jobs = [(r, c, min(TILE_PX, height - r), min(TILE_PX, width - c))
            for r in range(0, height, TILE_PX) for c in range(0, width, TILE_PX)]
    return width, height, jobs


def tile_path(tiles_dir, cov, x0, y1, h, w):
    return tiles_dir / f"{cov}_x{int(x0)}_y{int(y1)}_{h}x{w}.tif"


def download_window(cov, x0, y1, h, w, out, retries=4):
    """Returns None on success (or cached), else an error string. Never raises."""
    if out.exists():
        return None
    bbox = f"{x0},{y1 - h * RES},{x0 + w * RES},{y1}"
    last = None
    for attempt in range(1, retries + 1):
        try:
            r = requests.get(URL, params={
                "SERVICE": "WCS", "VERSION": "1.0.0", "REQUEST": "GetCoverage", "COVERAGE": cov,
                "CRS": CRS, "RESPONSE_CRS": CRS, "BBOX": bbox, "WIDTH": w, "HEIGHT": h,
                "FORMAT": "GEOTIFF"}, timeout=300)
            if r.status_code != 200 or "tiff" not in r.headers.get("content-type", ""):
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            part = out.with_suffix(".part")
            part.write_bytes(r.content)
            os.replace(part, out)  # a half-written download never looks like a finished tile
            return None
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(4 * attempt)
    return f"{type(last).__name__}: {last}"


def download_layer(cov, jobs, minx, maxy, tiles_dir, workers):
    failures, done, t0 = [], 0, time.time()

    def one(job):
        r, c, h, w = job
        x0, y1 = minx + c * RES, maxy - r * RES
        return job, download_window(cov, x0, y1, h, w, tile_path(tiles_dir, cov, x0, y1, h, w))

    print(f"{cov}: {len(jobs)} windows", flush=True)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for job, err in ex.map(one, jobs):
            done += 1
            if err:
                failures.append((job, err))
                print(f"  FAILED window r{job[0]} c{job[1]}: {err}", flush=True)
            if done % 50 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)} ({time.time() - t0:.0f} s, {len(failures)} failed)", flush=True)
    return failures


def _profile(width, height, transform):
    return dict(driver="GTiff", width=width, height=height, count=1, dtype="float32", crs=CRS,
                transform=transform, nodata=NODATA, tiled=True, blockxsize=512, blockysize=512,
                compress="deflate", BIGTIFF="YES")


def assemble(cov, jobs, bbox, tiles_dir, out_path, width, height, allow_missing, missing):
    minx, _, _, maxy = bbox
    transform = from_origin(minx, maxy, RES, RES)
    with rasterio.open(out_path, "w", **_profile(width, height, transform)) as dst:
        for k, (r, c, h, w) in enumerate(jobs, 1):
            x0, y1 = minx + c * RES, maxy - r * RES
            f = tile_path(tiles_dir, cov, x0, y1, h, w)
            if f.exists():
                with rasterio.open(f) as ds:
                    arr = ds.read(1).astype("float32")
                    if arr.shape != (h, w):
                        sys.exit(f"{f.name}: got {arr.shape}, expected {(h, w)}")
                    if abs(ds.transform.c - x0) > 1e-6 or abs(ds.transform.f - y1) > 1e-6:
                        sys.exit(f"{f.name}: grid shifted")
                arr = np.where(np.isfinite(arr) & (arr < 1e30), arr, NODATA).astype("float32")  # WCS nodata 3.4e38
            else:
                if not allow_missing:
                    sys.exit(f"missing tile {f.name} (use --allow-missing-windows to keep it NoData)")
                missing.append({"coverage": cov, "row": r, "col": c, "h": h, "w": w})
                arr = np.full((h, w), NODATA, dtype="float32")
            dst.write(arr, 1, window=Window(c, r, w, h))
            if k % 100 == 0 or k == len(jobs):
                print(f"  {cov}: assembled {k}/{len(jobs)}", flush=True)


def _to_nan(a):
    a = a.astype("float32")
    a[a == NODATA] = np.nan
    return a


def process_strips(dtm_raw, dsm_raw, dtm_out, ndsm_raw, width, height, transform):
    st = dict(px_total=0, dtm_valid_raw=0, dtm_valid_filled=0, ndsm_valid=0, neg=0,
              neg_min=0.0, ndsm_min=None, ndsm_max=None)
    with rasterio.open(dtm_raw) as sd, rasterio.open(dsm_raw) as ss, \
            rasterio.open(dtm_out, "w", **_profile(width, height, transform)) as od, \
            rasterio.open(ndsm_raw, "w", **_profile(width, height, transform)) as on:
        for r0 in range(0, height, STRIP_ROWS):
            r1 = min(height, r0 + STRIP_ROWS)
            a, b = max(0, r0 - MARGIN_ROWS), min(height, r1 + MARGIN_ROWS)
            win = Window(0, a, width, b - a)
            dtm, dsm = _to_nan(sd.read(1, window=win)), _to_nan(ss.read(1, window=win))
            valid = np.isfinite(dtm)
            filled = fillnodata(np.where(valid, dtm, 0).astype("float32"), mask=valid.astype("uint8"),
                                max_search_distance=FILL_DISTANCE_PX, smoothing_iterations=0)
            dtm_f = np.where(valid, dtm, filled).astype("float32")
            dtm_f[~valid & (filled == 0)] = np.nan  # same rule as export_ahn.py (fillnodata leaves 0 where it could not fill)
            s, e = r0 - a, r0 - a + (r1 - r0)
            dtm_core, dsm_core, raw_core = dtm_f[s:e], dsm[s:e], valid[s:e]
            ndsm = dsm_core - dtm_core
            ok = np.isfinite(ndsm)
            neg = ok & (ndsm < 0)
            ndsm[neg] = 0.0
            ok_vals = ndsm[ok]
            st["px_total"] += ndsm.size
            st["dtm_valid_raw"] += int(raw_core.sum())
            st["dtm_valid_filled"] += int(np.isfinite(dtm_core).sum())
            st["ndsm_valid"] += int(ok.sum())
            st["neg"] += int(neg.sum())
            if neg.any():
                st["neg_min"] = min(st["neg_min"], float((dsm_core - dtm_core)[neg].min()))
            if ok_vals.size:
                lo, hi = float(ok_vals.min()), float(ok_vals.max())
                st["ndsm_min"] = lo if st["ndsm_min"] is None else min(st["ndsm_min"], lo)
                st["ndsm_max"] = hi if st["ndsm_max"] is None else max(st["ndsm_max"], hi)
            win_out = Window(0, r0, width, r1 - r0)
            od.write(np.where(np.isfinite(dtm_core), dtm_core, NODATA).astype("float32"), 1, window=win_out)
            on.write(np.where(ok, ndsm, NODATA).astype("float32"), 1, window=win_out)
            print(f"  strip rows {r0}-{r1} of {height}", flush=True)
    return st


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bbox", nargs=4, type=float, metavar=("MINX", "MINY", "MAXX", "MAXY"),
                    default=list(DEFAULT_BBOX), help="EPSG:28992, multiples of 5 m (default: prod bbox)")
    ap.add_argument("--out-dir", default=str(WORK / "ahn_prod"))
    ap.add_argument("--confirm-prod", action="store_true", help="required for the default prod bbox")
    ap.add_argument("--workers", type=int, default=WORKERS)
    ap.add_argument("--download-only", action="store_true")
    ap.add_argument("--allow-missing-windows", action="store_true")
    ap.add_argument("--keep-intermediate", action="store_true")
    ap.add_argument("--mask-aoi", action=argparse.BooleanOptionalAction, default=None,
                    help="mask nDSM outside randstad_land + 500 m (default: True for prod bbox, False for --bbox)")
    a = ap.parse_args()

    bbox = tuple(int(v) if float(v).is_integer() else v for v in a.bbox)
    minx, miny, maxx, maxy = bbox
    if (maxx - minx) % RES or (maxy - miny) % RES or minx % RES or miny % RES:
        sys.exit("bbox must be on the 5 m grid (all coordinates multiples of 5)")
    if bbox == DEFAULT_BBOX and not a.confirm_prod:
        sys.exit("default prod bbox needs --confirm-prod")
    do_mask = (bbox == DEFAULT_BBOX) if a.mask_aoi is None else a.mask_aoi

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    guard = out_dir / "bbox.json"
    if guard.exists() and json.loads(guard.read_text(encoding="utf-8")) != list(bbox):
        sys.exit(f"{out_dir} was used with another bbox; choose another --out-dir")
    guard.write_text(json.dumps(list(bbox)), encoding="utf-8")

    tiles_dir = BRONZE / "ahn_prod_tiles"
    tiles_dir.mkdir(parents=True, exist_ok=True)
    width, height, jobs = grid_jobs(bbox)
    print(f"bbox {bbox}: {width} x {height} px ({width * height / 1e6:.0f} M px), "
          f"{len(jobs)} windows per coverage", flush=True)
    t0 = time.time()

    failures = []
    for cov in COVERAGES:
        failures += [(cov, j, e) for j, e in download_layer(cov, jobs, minx, maxy, tiles_dir, a.workers)]
    if failures and not a.allow_missing_windows:
        print(f"\n{len(failures)} windows failed. Re-run the same command to retry only those.")
        sys.exit(1)
    if a.download_only:
        print("download done")
        return

    transform = from_origin(minx, maxy, RES, RES)
    dtm_raw, dsm_raw = out_dir / "dtm_raw.tif", out_dir / "dsm_raw.tif"
    dtm_out, ndsm_raw, ndsm_out = out_dir / "dtm_5m.tif", out_dir / "ndsm_raw.tif", out_dir / "ndsm.tif"
    for p in (dtm_raw, dsm_raw, dtm_out, ndsm_raw, ndsm_out):
        if p.exists():
            p.unlink()

    missing = []
    assemble("dtm_05m", jobs, bbox, tiles_dir, dtm_raw, width, height, a.allow_missing_windows, missing)
    assemble("dsm_05m", jobs, bbox, tiles_dir, dsm_raw, width, height, a.allow_missing_windows, missing)
    print("fill + nDSM in strips ...", flush=True)
    st = process_strips(dtm_raw, dsm_raw, dtm_out, ndsm_raw, width, height, transform)

    total = max(st["px_total"], 1)
    notes = {
        "bbox_28992": list(bbox), "px_total": st["px_total"],
        "negative_pixels": st["neg"],
        "negative_pct_of_valid": round(100 * st["neg"] / max(st["ndsm_valid"], 1), 3),
        "negative_min_m": st["neg_min"],
        "dtm_valid_pct_raw": round(100 * st["dtm_valid_raw"] / total, 2),
        "dtm_valid_pct_after_fill": round(100 * st["dtm_valid_filled"] / total, 2),
        "ndsm_valid_pct": round(100 * st["ndsm_valid"] / total, 2),
        "ndsm_min_m": st["ndsm_min"], "ndsm_max_m": st["ndsm_max"],
        "ndsm_max_over_400m": bool(st["ndsm_max"] is not None and st["ndsm_max"] > 400),
        "missing_windows": missing,
        "failed_downloads": [{"coverage": c, "row": j[0], "col": j[1], "error": e} for c, j, e in failures],
    }
    (out_dir / "ndsm_qa_notes.json").write_text(json.dumps(notes, indent=2), encoding="utf-8")

    steps = [
        f"PDOK AHN WCS 1.0.0 coverages dsm_05m and dtm_05m, EPSG:28992, requested at 5 m in {TILE_PX}x{TILE_PX} px windows",
        f"DTM gaps filled with rasterio fillnodata in row strips (max search {FILL_DISTANCE_PX} px = {FILL_DISTANCE_PX * RES} m); larger gaps (water) stay nodata",
        "ndsm = DSM - DTM at 5 m (buildings not removed)",
        f"negative values set to 0: {notes['negative_pixels']} pixels ({notes['negative_pct_of_valid']}% of valid)",
        f"windows left NoData (missing): {len(missing)}",
    ]
    cov_stats = None
    if do_mask:
        from prod_common import mask_tif_to_cog, write_prod_qa
        print("masking nDSM to randstad_land + 500 m & writing COG ...", flush=True)
        cov_stats = mask_tif_to_cog(ndsm_raw, ndsm_out)
        steps.append("masked to NoData (-9999) outside randstad_land + 500 m, converted to COG")
    else:
        from rio_cogeo.cogeo import cog_translate
        from rio_cogeo.profiles import cog_profiles
        cog_translate(str(ndsm_raw), str(ndsm_out), cog_profiles.get("deflate"), nodata=NODATA,
                      overview_resampling="average", in_memory=False, quiet=True)
        steps.append("nodata -9999 where DSM or DTM is missing, converted to COG")

    write_sidecar(
        ndsm_out,
        source_resolution_m=0.5,
        output_resolution_m=5,
        resampling_method=("aggregation 0.5 m -> 5 m done by the PDOK WCS server (checked against block average "
                           "of 0.5 m on the Golden Tile: MAE 0.44 m DSM and 0.03 m DTM)"),
        acquisition_period=f"AHN as served by PDOK WCS (dsm_05m, dtm_05m), retrieved {date.today().isoformat()}; "
                           "flight years per AHN release",
        processing_steps=steps,
        effective_resolution_note=("Native 0.5 m; delivered at 5 m (M0 decision) to keep the Randstad run feasible. "
                                   "DTM and DSM are intermediate and not delivered."),
    )
    if cov_stats is not None:
        write_prod_qa("ndsm", ndsm_out, cov_stats, "randstad_land + 500 m", vmin=0.0,
                      extra={"ndsm_qa_notes": notes})

    if not a.keep_intermediate:
        for p in (dtm_raw, dsm_raw, ndsm_raw):
            p.unlink()
    print(f"\nOK -> {ndsm_out}\n   -> {dtm_out} (intermediate, input for hydro_core)")
    print(json.dumps({k: v for k, v in notes.items() if k not in ("missing_windows", "failed_downloads")}, indent=2))
    print(f"missing windows: {len(missing)} | TOTAL time {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
