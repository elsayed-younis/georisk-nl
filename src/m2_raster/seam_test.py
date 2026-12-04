"""M2 seam test: hydrology on the Golden Tile DTM as ONE block (monolithic, already done)
versus TWO side-by-side blocks with a buffer. Compares flow_acc and bluespot_depth.

Purpose: measure how big the seam artifacts are (M0 requirement, docs/m2_prod_design.md 4.5).
Read-only on the published products. Writes only temporary block DTMs and a report in data/m2/work/seam/.

Needs (already in data/m2/work/): dtm_5m.tif, flow_acc_raw.tif, bluespot_depth_raw.tif
(raw outputs of `hydro_bluespot.py --max-area-ha 1`).

Run from C:\\Users\\compumarts\\georisk-nl:
    .venv\\Scripts\\python.exe src\\m2_raster\\seam_test.py
Options: --buffers-m 0,3000   --max-area-ha 1
"""
import argparse
import json
import time

import numpy as np
import rasterio
from rasterio.windows import Window

from config import NODATA, WORK
from hydro_bluespot import MIN_DEPTH_M, PIXEL_AREA_M2, apply_filters

PIXEL_M = 5.0
BINS_M = [(0, 500), (500, 1000), (1000, 3000), (3000, None)]


def run_block(path):
    """Same pysheds sequence as hydro_bluespot.py. Returns (filled DTM, accumulation) as float64."""
    from pysheds.grid import Grid
    grid = Grid.from_raster(str(path))
    dem = grid.read_raster(str(path))
    pit_filled = grid.fill_pits(dem)
    flooded = grid.fill_depressions(pit_filled)
    inflated = grid.resolve_flats(flooded)
    fdir = grid.flowdir(inflated)
    acc = grid.accumulation(fdir)
    return np.asarray(flooded, dtype="float64"), np.asarray(acc, dtype="float64")


def block_outputs(src, col0, col1, tmp_path, max_area_ha):
    """Run the hydrology on columns [col0, col1) of the DTM. Returns float32 (flow_out, depth_out)."""
    window = Window(col0, 0, col1 - col0, src.height)
    data = src.read(1, window=window)
    profile = {
        "driver": "GTiff", "dtype": str(data.dtype), "nodata": src.nodata, "count": 1,
        "crs": src.crs, "transform": src.window_transform(window),
        "width": col1 - col0, "height": src.height, "compress": "deflate",
    }
    with rasterio.open(tmp_path, "w", **profile) as dst:
        dst.write(data, 1)

    orig = data.astype("float64")
    nod = src.nodata
    valid = np.isfinite(orig) if nod is None else (orig != nod) & np.isfinite(orig)

    flooded, acc = run_block(tmp_path)

    depth = flooded - orig
    depth = np.where(valid & np.isfinite(depth), depth, 0.0)
    depth[depth < MIN_DEPTH_M] = 0.0
    depth = apply_filters(depth, valid, max_area_ha, None)

    flow_m2 = acc * PIXEL_AREA_M2
    flow_out = np.where(valid & np.isfinite(flow_m2), flow_m2, NODATA)
    depth_out = np.where(valid, depth, NODATA)
    return flow_out.astype("float32"), depth_out.astype("float32")


def stitch(west, east, cut, b_px, width):
    """West block starts at col 0; east block starts at col (cut - b_px). Keep only each block's core."""
    full = np.full((west.shape[0], width), NODATA, dtype="float32")
    full[:, :cut] = west[:, :cut]
    full[:, cut:] = east[:, b_px:b_px + (width - cut)]
    return full


def compare(mono, blk, dist_m, is_flow):
    rows = []
    for lo, hi in BINS_M:
        cols = (dist_m >= lo) & ((dist_m < hi) if hi else True)
        a = mono[:, cols].astype("float64")
        b = blk[:, cols].astype("float64")
        va, vb = a != NODATA, b != NODATA
        both = va & vb
        d = np.where(both, np.abs(b - a), 0.0)
        row = {
            "from_m": lo, "to_m": hi,
            "valid_pixels": int(va.sum()),
            "changed": int((d > 0).sum()),
            "max_diff": float(d.max()) if d.size else 0.0,
            "nodata_mismatch": int((va != vb).sum()),
        }
        if is_flow:
            row["changed_over_1pct"] = int((both & (d > 0.01 * np.abs(a))).sum())
        else:
            row["changed_over_1cm"] = int((both & (d > 0.01)).sum())
            row["bluespot_status_flips"] = int(
                (both & ((a >= MIN_DEPTH_M) != (b >= MIN_DEPTH_M))).sum())
        rows.append(row)
    return rows


def show(title, rows, is_flow):
    big = "changed_over_1pct" if is_flow else "changed_over_1cm"
    print(f"\n{title}")
    print(f"  {'distance to cut':<16}{'valid px':>12}{'changed':>12}{'big':>10}{'max diff':>14}{'nodata mism.':>14}")
    for r in rows:
        lab = f"{r['from_m']}-{r['to_m'] if r['to_m'] else 'end'} m"
        extra = "" if is_flow else f"   flips={r['bluespot_status_flips']}"
        print(f"  {lab:<16}{r['valid_pixels']:>12,}{r['changed']:>12,}{r[big]:>10,}"
              f"{r['max_diff']:>14.3f}{r['nodata_mismatch']:>14,}{extra}")
    print("  (big = >1% relative for flow_acc, >1 cm for bluespot_depth)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--buffers-m", default="0,3000")
    ap.add_argument("--max-area-ha", type=float, default=1.0)
    args = ap.parse_args()
    buffers = [int(x) for x in args.buffers_m.split(",") if x.strip()]

    dtm = WORK / "dtm_5m.tif"
    mono_flow_p = WORK / "flow_acc_raw.tif"
    mono_bs_p = WORK / "bluespot_depth_raw.tif"
    for p in (dtm, mono_flow_p, mono_bs_p):
        if not p.exists():
            raise SystemExit(f"missing {p}")
    out_dir = WORK / "seam"
    out_dir.mkdir(exist_ok=True)

    with rasterio.open(mono_flow_p) as s:
        mono_flow = s.read(1)
    with rasterio.open(mono_bs_p) as s:
        mono_bs = s.read(1)

    report = {"max_area_ha": args.max_area_ha, "runs": {}}
    with rasterio.open(dtm) as src:
        width, height = src.width, src.height
        cut = width // 2
        print(f"DTM {width} x {height}; cut between columns {cut - 1} and {cut} "
              f"(x about {src.transform * (cut, 0)})")
        dist_m = np.abs(np.arange(width) + 0.5 - cut) * PIXEL_M

        for b_m in buffers:
            b_px = int(round(b_m / PIXEL_M))
            print(f"\n##### buffer {b_m} m ({b_px} px) #####", flush=True)
            t0 = time.time()
            wf, wd = block_outputs(src, 0, min(width, cut + b_px),
                                   out_dir / f"west_{b_m}.tif", args.max_area_ha)
            print(f"  west block done: {time.time() - t0:.0f} s", flush=True)
            t0 = time.time()
            ef, ed = block_outputs(src, cut - b_px, width,
                                   out_dir / f"east_{b_m}.tif", args.max_area_ha)
            print(f"  east block done: {time.time() - t0:.0f} s", flush=True)

            flow_blk = stitch(wf, ef, cut, b_px, width)
            bs_blk = stitch(wd, ed, cut, b_px, width)
            rf = compare(mono_flow, flow_blk, dist_m, True)
            rb = compare(mono_bs, bs_blk, dist_m, False)
            show(f"flow_acc, buffer {b_m} m", rf, True)
            show(f"bluespot_depth, buffer {b_m} m", rb, False)
            report["runs"][str(b_m)] = {"flow_acc": rf, "bluespot_depth": rb}

    (out_dir / "seam_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\nreport:", out_dir / "seam_report.json")


if __name__ == "__main__":
    main()
