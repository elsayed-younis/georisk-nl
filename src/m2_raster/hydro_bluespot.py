"""M2-7: flow_acc + bluespot_depth from dtm_5m.tif (pysheds, D8).

Order (per charter): fill_pits -> fill_depressions -> resolve_flats -> flowdir -> accumulation.
bluespot_depth = filled DTM - original DTM (>= 2 cm, else 0). NoData stays -9999.

First run: NO filter. Prints diagnostics so we can decide thresholds.
Optional filters (only after looking at diagnostics):
    --max-area-ha X   ignore bluespot components larger than X hectares
    --max-depth-m Y   ignore pixels deeper than Y metres

Outputs (raw, not COG yet) in data/m2/work/:
    flow_acc_raw.tif, bluespot_depth_raw.tif

Run from C:\\Users\\compumarts\\georisk-nl:
    .venv\\Scripts\\python.exe src\\m2_raster\\hydro_bluespot.py
"""
import argparse
import time
from pathlib import Path

import numpy as np
import rasterio
from scipy import ndimage

from config import NODATA, WORK

MIN_DEPTH_M = 0.02
PIXEL_M = 5.0
PIXEL_AREA_M2 = PIXEL_M * PIXEL_M
HA_PER_PIXEL = PIXEL_AREA_M2 / 10_000.0


def _t(label, t0):
    print(f"  {label:<28}: {time.time() - t0:7.1f} s", flush=True)
    return time.time()


def _write(path: Path, arr: np.ndarray, profile: dict):
    prof = profile.copy()
    prof.update(
        driver="GTiff", dtype="float32", nodata=NODATA, count=1,
        compress="deflate", tiled=True, blockxsize=512, blockysize=512,
    )
    with rasterio.open(path, "w", **prof) as dst:
        dst.write(arr.astype("float32"), 1)


def diagnostics(depth: np.ndarray, valid: np.ndarray):
    d = np.where(valid, depth, 0.0)
    bs = d >= MIN_DEPTH_M
    n_valid = int(valid.sum())
    n_bs = int(bs.sum())
    print("\n=== Bluespot diagnostics ===")
    print(f"valid pixels            : {n_valid:,}")
    print(f"bluespot pixels (>=2cm) : {n_bs:,} ({100 * n_bs / max(n_valid, 1):.2f}% of valid)")
    if n_bs == 0:
        print("no bluespots found")
        return
    vals = d[bs]
    print(f"depth p50/p95/max (m)   : {np.percentile(vals, 50):.3f} / "
          f"{np.percentile(vals, 95):.3f} / {vals.max():.3f}")
    print(f"pixels deeper than 1 m  : {100 * (vals > 1).mean():.2f}% of bluespot pixels")
    print(f"pixels deeper than 2 m  : {100 * (vals > 2).mean():.2f}% of bluespot pixels")

    labels, n_comp = ndimage.label(bs)
    idx = np.arange(1, n_comp + 1)
    sizes = ndimage.sum(bs, labels, idx)
    maxd = ndimage.maximum(d, labels, idx)
    area_ha = sizes * HA_PER_PIXEL
    print(f"components              : {n_comp:,}")
    order = np.argsort(area_ha)[::-1][:5]
    print("top 5 components (area ha / max depth m):")
    for i in order:
        print(f"   #{idx[i]:>7}: {area_ha[i]:10.2f} ha / {maxd[i]:.2f} m")
    total = area_ha.sum()
    for thr in (1, 2, 5, 20, 100):
        share = area_ha[area_ha > thr].sum() / total * 100
        print(f"bluespot area in components > {thr:>3} ha: {share:.1f}%")


def apply_filters(depth, valid, max_area_ha, max_depth_m):
    out = depth.copy()
    if max_depth_m is not None:
        out[out > max_depth_m] = 0.0
    if max_area_ha is not None:
        bs = (out >= MIN_DEPTH_M) & valid
        labels, n = ndimage.label(bs)
        if n:
            idx = np.arange(1, n + 1)
            area_ha = ndimage.sum(bs, labels, idx) * HA_PER_PIXEL
            big = idx[area_ha > max_area_ha]
            out[np.isin(labels, big)] = 0.0
            print(f"filter: removed {len(big):,} components larger than {max_area_ha} ha")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-area-ha", type=float, default=None)
    ap.add_argument("--max-depth-m", type=float, default=None)
    args = ap.parse_args()

    dtm_path = WORK / "dtm_5m.tif"
    if not dtm_path.exists():
        raise SystemExit(f"missing {dtm_path} (run export_ahn.py first)")

    import pysheds
    from pysheds.grid import Grid
    print("pysheds version:", getattr(pysheds, "__version__", "unknown"))

    with rasterio.open(dtm_path) as src:
        profile = src.profile
        print(f"DTM: {src.width} x {src.height}, nodata={src.nodata}, crs={src.crs}")
        orig = src.read(1).astype("float64")
        nod = src.nodata
    valid = np.isfinite(orig) if nod is None else (orig != nod) & np.isfinite(orig)
    print(f"valid DTM pixels: {100 * valid.mean():.1f}%")

    t = time.time()
    print("\n=== Timing ===")
    grid = Grid.from_raster(str(dtm_path))
    dem = grid.read_raster(str(dtm_path))
    t = _t("read", t)
    pit_filled = grid.fill_pits(dem)
    t = _t("fill_pits", t)
    flooded = grid.fill_depressions(pit_filled)
    t = _t("fill_depressions", t)
    inflated = grid.resolve_flats(flooded)
    t = _t("resolve_flats", t)
    fdir = grid.flowdir(inflated)
    acc = grid.accumulation(fdir)
    t = _t("flowdir + accumulation", t)

    flooded_np = np.asarray(flooded, dtype="float64")
    acc_np = np.asarray(acc, dtype="float64")

    depth = flooded_np - orig
    depth = np.where(valid & np.isfinite(depth), depth, 0.0)
    depth[depth < MIN_DEPTH_M] = 0.0

    diagnostics(depth, valid)
    depth = apply_filters(depth, valid, args.max_area_ha, args.max_depth_m)
    if args.max_area_ha is not None or args.max_depth_m is not None:
        print("\n##### AFTER FILTER #####")
        diagnostics(depth, valid)

    flow_m2 = acc_np * PIXEL_AREA_M2
    flow_out = np.where(valid & np.isfinite(flow_m2), flow_m2, NODATA)
    depth_out = np.where(valid, depth, NODATA)

    _write(WORK / "flow_acc_raw.tif", flow_out, profile)
    _write(WORK / "bluespot_depth_raw.tif", depth_out, profile)
    _t("write", t)

    fv = flow_out[flow_out != NODATA]
    print("\n=== flow_acc (m2) ===")
    print(f"min/median/max: {fv.min():.0f} / {np.median(fv):.0f} / {fv.max():.0f}")
    print("\nsaved:", WORK / "flow_acc_raw.tif")
    print("saved:", WORK / "bluespot_depth_raw.tif")
    print("filters used:", f"max_area_ha={args.max_area_ha}, max_depth_m={args.max_depth_m}")


if __name__ == "__main__":
    main()
