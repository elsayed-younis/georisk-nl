"""hydro_tiles.py - driver for the prod hydrology run (M2).

Loops over the H3 res-5 tiles listed in data/m2/work/hydro_tiles_plan.json and runs
hydro_core.py ONCE PER TILE in its own subprocess (so RAM is released between tiles).
Resume: a tile with <out>/<h3_id>/_done.json is skipped.
Then stitches the valid core pixels of every tile into one mosaic COG per product
(flow_acc, bluespot_depth).

Examples:
  # dry-run on two tiles (inland + coastal) and measure peak RAM (use Linux for real numbers)
  python src/m2_raster/hydro_tiles.py --dtm <dtm_mosaic.tif> --tiles 85196807fffffff <coastal_id> --no-stitch

  # full run
  python src/m2_raster/hydro_tiles.py --dtm <dtm_mosaic.tif>

  # stitch only (all tiles must be done)
  python src/m2_raster/hydro_tiles.py --stitch-only

STATUS: written but NOT yet run on real data.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import CRS, NODATA, WORK  # noqa: E402

PRODUCTS = ("flow_acc", "bluespot_depth")
RES_M = 5.0
HERE = Path(__file__).resolve().parent
CORE_SCRIPT = HERE / "hydro_core.py"
DEFAULT_PLAN = WORK / "hydro_tiles_plan.json"
DEFAULT_OUT = WORK / "hydro_tiles"
STRIP = 512


def load_plan(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    ids = [t["h3_id"] for t in d["tiles"]]
    if len(ids) != len(set(ids)):
        sys.exit("plan has duplicate h3_id")
    return ids


def is_done(out_root, h3_id):
    return (Path(out_root) / h3_id / "_done.json").exists()


def run_one(h3_id, dtm, out_root, buffer_m):
    """Run one tile in a subprocess. Returns (returncode, seconds, peak_rss_mib or None)."""
    cmd = [sys.executable, str(CORE_SCRIPT), "--dtm", str(dtm), "--tile", h3_id, "--out", str(out_root)]
    if buffer_m is not None:
        cmd += ["--buffer-m", str(buffer_m)]
    t0 = time.time()
    p = subprocess.Popen(cmd)
    peak = None
    if hasattr(os, "wait4"):  # Linux/macOS: per-child peak RSS (ru_maxrss is KiB on Linux)
        _, status, ru = os.wait4(p.pid, 0)
        rc = os.waitstatus_to_exitcode(status)
        peak = round(ru.ru_maxrss / 1024, 1)
    else:  # Windows: no per-child RSS here (use measure_peak_ram.py instead)
        rc = p.wait()
    return rc, round(time.time() - t0, 1), peak


def run_tiles(ids, dtm, out_root, buffer_m):
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    log = out_root / "driver_log.jsonl"
    failed, skipped, ran = [], 0, 0
    for i, h in enumerate(ids, 1):
        if is_done(out_root, h):
            skipped += 1
            print(f"[{i}/{len(ids)}] {h} already done - skip")
            continue
        print(f"[{i}/{len(ids)}] {h} running ...", flush=True)
        rc, sec, peak = run_one(h, dtm, out_root, buffer_m)
        ok = rc == 0 and is_done(out_root, h)
        rec = {"h3_id": h, "returncode": rc, "ok": ok, "seconds": sec, "peak_rss_mib": peak}
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        print(f"    -> ok={ok} rc={rc} {sec}s peak_rss_mib={peak}")
        if ok:
            ran += 1
        else:
            failed.append(h)
    print(f"\nran={ran} skipped={skipped} failed={len(failed)}")
    if failed:
        print("FAILED tiles:", *failed, sep="\n  ")
    return failed


def stitch(ids, out_root, mosaic_dir, keep_raw=False, grid_bounds=None):
    from rio_cogeo.cogeo import cog_translate
    from rio_cogeo.profiles import cog_profiles

    out_root, mosaic_dir = Path(out_root), Path(mosaic_dir)
    mosaic_dir.mkdir(parents=True, exist_ok=True)
    missing = [h for h in ids if not is_done(out_root, h)]
    if missing:
        sys.exit(f"cannot stitch: {len(missing)} tiles not done, e.g. {missing[:3]}")
    empty = [h for h in ids
             if '"outside_mosaic"' in (out_root / h / "_done.json").read_text(encoding="utf-8")]
    if empty:
        print("skipping tiles outside the DTM mosaic:", ", ".join(empty))
        ids = [h for h in ids if h not in empty]

    for product in PRODUCTS:
        files = [out_root / h / f"{product}.tif" for h in ids]
        for fp in files:
            if not fp.exists():
                sys.exit(f"missing {fp}")

        # grid = union of tile bounds, must be on one 5 m grid
        lefts, bottoms, rights, tops = [], [], [], []
        for fp in files:
            with rasterio.open(fp) as s:
                if s.crs is None or s.crs.to_string() != CRS:
                    sys.exit(f"{fp}: crs {s.crs} != {CRS}")
                if abs(s.res[0] - RES_M) > 1e-6 or abs(s.res[1] - RES_M) > 1e-6:
                    sys.exit(f"{fp}: res {s.res} != {RES_M}")
                if s.dtypes[0] != "float32" or s.nodata != NODATA:
                    sys.exit(f"{fp}: dtype/nodata {s.dtypes[0]}/{s.nodata}")
                b = s.bounds
                lefts.append(b.left); bottoms.append(b.bottom); rights.append(b.right); tops.append(b.top)
        minx, miny, maxx, maxy = min(lefts), min(bottoms), max(rights), max(tops)
        if grid_bounds is not None:
            gx0, gy0, gx1, gy1 = grid_bounds
            if minx < gx0 or miny < gy0 or maxx > gx1 or maxy > gy1:
                sys.exit("tiles extend outside the DTM grid")
            minx, miny, maxx, maxy = gx0, gy0, gx1, gy1
        width = int(round((maxx - minx) / RES_M))
        height = int(round((maxy - miny) / RES_M))
        print(f"\n{product}: mosaic {width} x {height} px ({width * height / 1e6:.0f} M px)")

        raw = mosaic_dir / f"{product}_raw.tif"
        final = mosaic_dir / f"{product}.tif"
        for p in (raw, final):
            if p.exists():
                p.unlink()

        profile = dict(driver="GTiff", width=width, height=height, count=1, dtype="float32",
                       crs=CRS, transform=from_origin(minx, maxy, RES_M, RES_M), nodata=NODATA,
                       tiled=True, blockxsize=STRIP, blockysize=STRIP, compress="deflate",
                       BIGTIFF="YES")
        overlap_px = 0
        with rasterio.open(raw, "w", **profile) as dst:
            # pre-fill with NoData so unwritten areas are NoData (not 0)
            fill = np.full((STRIP, width), NODATA, dtype="float32")
            for r in range(0, height, STRIP):
                h = min(STRIP, height - r)
                dst.write(fill[:h], 1, window=Window(0, r, width, h))
        with rasterio.open(raw, "r+") as dst:  # 'w' mode is write-only, so reopen to read+write
            for k, fp in enumerate(files, 1):
                with rasterio.open(fp) as s:
                    data = s.read(1)
                    col = (s.bounds.left - minx) / RES_M
                    row = (maxy - s.bounds.top) / RES_M
                    if abs(col - round(col)) > 1e-6 or abs(row - round(row)) > 1e-6:
                        sys.exit(f"{fp}: not aligned to the 5 m grid")
                    win = Window(int(round(col)), int(round(row)), s.width, s.height)
                valid = np.isfinite(data) & (data != NODATA)
                cur = dst.read(1, window=win)
                overlap_px += int(np.count_nonzero(valid & (cur != NODATA)))
                dst.write(np.where(valid, data, cur).astype("float32"), 1, window=win)
                print(f"  [{k}/{len(files)}] merged {fp.parent.name}", flush=True)
        print(f"  overlapping valid pixels between tiles: {overlap_px} (expected 0)")

        cog_translate(str(raw), str(final), cog_profiles.get("deflate"), nodata=NODATA,
                      overview_resampling="nearest", in_memory=False, quiet=True)
        if not keep_raw:
            raw.unlink()
        print(f"  wrote {final}")
    print("\nnext: validate with `rio cogeo validate`, then M2 publish step (needs M0 go for prod).")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dtm", help="DTM mosaic (5 m, EPSG:28992, NoData -9999). Required unless --stitch-only")
    ap.add_argument("--plan", default=str(DEFAULT_PLAN))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--mosaic-dir", default=None, help="default: <out>/_mosaic")
    ap.add_argument("--tiles", nargs="*", help="run only these h3 ids (dry-run)")
    ap.add_argument("--buffer-m", type=float, default=None, help="override hydro_core BUFFER_M")
    ap.add_argument("--no-stitch", action="store_true")
    ap.add_argument("--stitch-only", action="store_true")
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()

    all_ids = load_plan(a.plan)
    ids = a.tiles if a.tiles else all_ids
    unknown = [h for h in ids if h not in all_ids]
    if unknown:
        sys.exit(f"not in plan: {unknown}")
    mosaic_dir = a.mosaic_dir or str(Path(a.out) / "_mosaic")

    if not a.stitch_only:
        if not a.dtm:
            sys.exit("--dtm is required")
        if not Path(a.dtm).exists():
            sys.exit(f"DTM not found: {a.dtm}")
        failed = run_tiles(ids, a.dtm, a.out, a.buffer_m)
        if failed:
            sys.exit(1)
    if a.no_stitch:
        return
    if a.tiles:
        sys.exit("stitch needs all tiles: run without --tiles (or use --no-stitch for a dry-run)")
    grid_bounds = None
    if a.dtm:
        with rasterio.open(a.dtm) as src:
            grid_bounds = tuple(src.bounds)
    stitch(all_ids, a.out, mosaic_dir, a.keep_raw, grid_bounds)


if __name__ == "__main__":
    main()
