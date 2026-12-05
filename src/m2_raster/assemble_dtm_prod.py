"""assemble_dtm_prod.py - M2 prod: assemble ONLY the DTM 5 m mosaic (no DSM, no nDSM).

Same logic as export_ahn_prod.py (grid_jobs, assemble, fill in strips with margin), copied so this
script does not import that module. Reads the 1,050 prod windows from the bronze folder using the job
list computed from the prod bbox (never a glob), so the 178 old files are ignored.

Output: <out-dir>/dtm_5m.tif  (plain tiled GeoTIFF, float32, EPSG:28992, nodata -9999)
        <out-dir>/dtm_5m_notes.json

STATUS: written but NOT yet run on the full bbox.

Usage:
  .venv\\Scripts\\python.exe src\\m2_raster\\assemble_dtm_prod.py
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.fill import fillnodata
from rasterio.transform import from_origin
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import BRONZE, CRS, NODATA, WORK  # noqa: E402

RES = 5
TILE_PX = 1024
FILL_DISTANCE_PX = 8
STRIP_ROWS = 2048
MARGIN_ROWS = 2 * FILL_DISTANCE_PX
DEFAULT_BBOX = (46230, 407370, 198150, 581520)  # must equal export_ahn_prod.py
COV = "dtm_05m"


def grid_jobs(bbox):
    minx, miny, maxx, maxy = bbox
    width, height = int(round((maxx - minx) / RES)), int(round((maxy - miny) / RES))
    jobs = [(r, c, min(TILE_PX, height - r), min(TILE_PX, width - c))
            for r in range(0, height, TILE_PX) for c in range(0, width, TILE_PX)]
    return width, height, jobs


def tile_path(tiles_dir, x0, y1, h, w):
    return tiles_dir / f"{COV}_x{int(x0)}_y{int(y1)}_{h}x{w}.tif"


def _profile(width, height, transform):
    return dict(driver="GTiff", width=width, height=height, count=1, dtype="float32", crs=CRS,
                transform=transform, nodata=NODATA, tiled=True, blockxsize=512, blockysize=512,
                compress="deflate", BIGTIFF="YES")


def assemble(jobs, bbox, tiles_dir, out_path, width, height):
    minx, _, _, maxy = bbox
    transform = from_origin(minx, maxy, RES, RES)
    with rasterio.open(out_path, "w", **_profile(width, height, transform)) as dst:
        for k, (r, c, h, w) in enumerate(jobs, 1):
            x0, y1 = minx + c * RES, maxy - r * RES
            f = tile_path(tiles_dir, x0, y1, h, w)
            if not f.exists():
                sys.exit(f"missing tile {f.name} - stop (never turned into zero/NoData silently)")
            with rasterio.open(f) as ds:
                arr = ds.read(1).astype("float32")
                if arr.shape != (h, w):
                    sys.exit(f"{f.name}: got {arr.shape}, expected {(h, w)}")
                if abs(ds.transform.c - x0) > 1e-6 or abs(ds.transform.f - y1) > 1e-6:
                    sys.exit(f"{f.name}: grid shifted")
            arr = np.where(np.isfinite(arr) & (arr < 1e30), arr, NODATA).astype("float32")
            dst.write(arr, 1, window=Window(c, r, w, h))
            if k % 100 == 0 or k == len(jobs):
                print(f"  assembled {k}/{len(jobs)}", flush=True)


def fill_strips(dtm_raw, dtm_out, width, height, transform):
    st = dict(px_total=0, valid_raw=0, valid_filled=0, zmin=None, zmax=None)
    with rasterio.open(dtm_raw) as sd, \
            rasterio.open(dtm_out, "w", **_profile(width, height, transform)) as od:
        for r0 in range(0, height, STRIP_ROWS):
            r1 = min(height, r0 + STRIP_ROWS)
            a, b = max(0, r0 - MARGIN_ROWS), min(height, r1 + MARGIN_ROWS)
            dtm = sd.read(1, window=Window(0, a, width, b - a)).astype("float32")
            dtm[dtm == NODATA] = np.nan
            valid = np.isfinite(dtm)
            filled = fillnodata(np.where(valid, dtm, 0).astype("float32"), mask=valid.astype("uint8"),
                                max_search_distance=FILL_DISTANCE_PX, smoothing_iterations=0)
            dtm_f = np.where(valid, dtm, filled).astype("float32")
            dtm_f[~valid & (filled == 0)] = np.nan  # same rule as export_ahn.py
            s, e = r0 - a, r0 - a + (r1 - r0)
            core = dtm_f[s:e]
            fin = np.isfinite(core)
            st["px_total"] += core.size
            st["valid_raw"] += int(valid[s:e].sum())
            st["valid_filled"] += int(fin.sum())
            if fin.any():
                lo, hi = float(core[fin].min()), float(core[fin].max())
                st["zmin"] = lo if st["zmin"] is None else min(st["zmin"], lo)
                st["zmax"] = hi if st["zmax"] is None else max(st["zmax"], hi)
            od.write(np.where(fin, core, NODATA).astype("float32"), 1, window=Window(0, r0, width, r1 - r0))
            print(f"  strip rows {r0}-{r1} of {height}", flush=True)
    return st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(WORK / "dtm_prod"))
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()

    bbox = DEFAULT_BBOX
    tiles_dir = BRONZE / "ahn_prod_tiles"
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    width, height, jobs = grid_jobs(bbox)
    print(f"bbox {bbox}: {width} x {height} px, {len(jobs)} DTM windows", flush=True)

    # fail fast before writing anything
    absent = [j for j in jobs
              if not tile_path(tiles_dir, bbox[0] + j[1] * RES, bbox[3] - j[0] * RES, j[2], j[3]).exists()]
    if absent:
        sys.exit(f"{len(absent)} DTM windows missing in {tiles_dir}; first: {absent[0]}")

    t0 = time.time()
    transform = from_origin(bbox[0], bbox[3], RES, RES)
    dtm_raw, dtm_out = out_dir / "dtm_raw.tif", out_dir / "dtm_5m.tif"
    for p in (dtm_raw, dtm_out):
        if p.exists():
            p.unlink()

    assemble(jobs, bbox, tiles_dir, dtm_raw, width, height)
    print("fill in strips ...", flush=True)
    st = fill_strips(dtm_raw, dtm_out, width, height, transform)
    if not a.keep_raw:
        dtm_raw.unlink()

    tot = max(st["px_total"], 1)
    notes = {
        "bbox_28992": list(bbox), "windows": len(jobs), "px_total": st["px_total"],
        "dtm_valid_pct_raw": round(100 * st["valid_raw"] / tot, 2),
        "dtm_valid_pct_after_fill": round(100 * st["valid_filled"] / tot, 2),
        "dtm_min_m": st["zmin"], "dtm_max_m": st["zmax"],
        "seconds": round(time.time() - t0),
    }
    (out_dir / "dtm_5m_notes.json").write_text(json.dumps(notes, indent=2), encoding="utf-8")
    print(json.dumps(notes, indent=2))


if __name__ == "__main__":
    main()
