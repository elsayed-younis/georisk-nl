"""export_canopy_prod.py - M2 prod: canopy_fraction (10 m) from nDSM 5 m, in row strips (low RAM).

Same logic as export_canopy.py: canopy_fraction = mean of (nDSM > 2 m) over each 2x2 block of 5 m pixels;
a 10 m pixel is NoData if fewer than 2 of its 4 source pixels are valid. Buildings are NOT removed
(M3 removes them with the M1 mask). Blocks are independent, so strips need no overlap.

Input : <ndsm.tif> from export_ahn_prod.py (default data/m2/work/ahn_prod/ndsm.tif)
Output: <out-dir>/canopy_fraction.tif (COG) + canopy_fraction.json. Silver is NOT touched.

Usage:
  # test on the Golden Tile output and compare with the sample product
  python src/m2_raster/export_canopy_prod.py --ndsm data/m2/work/ahn_prod_test/ndsm.tif \
      --compare data/m2/silver/rasters/canopy_fraction/canopy_fraction.tif
  # prod
  python src/m2_raster/export_canopy_prod.py

STATUS: written but NOT yet run.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import Affine
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import NODATA, WORK  # noqa: E402
from raster_utils import write_sidecar  # noqa: E402

HEIGHT_THRESHOLD_M = 2.0
MIN_VALID_OF_4 = 2
STRIP_ROWS = 2048  # even, and 1024 output rows = 2 blocks of 512


def compare(sample_path, prod_path):
    print("\n== compare with sample ==")
    with rasterio.open(sample_path) as a, rasterio.open(prod_path) as b:
        print("  shape sample", a.shape, "| prod", b.shape, "| transform equal:",
              a.transform.almost_equals(b.transform), "| crs equal:", a.crs == b.crs)
        if a.shape != b.shape:
            print("  shapes differ, no pixel comparison")
            return
        x, y = a.read(1).astype("float64"), b.read(1).astype("float64")
    vx, vy = x != NODATA, y != NODATA
    both = vx & vy
    d = np.abs(x[both] - y[both])
    print(f"  valid px sample {vx.sum():,} | prod {vy.sum():,} | valid in only one: {(vx ^ vy).sum():,}")
    print(f"  common valid px {both.sum():,}: max |diff| = {d.max():.8f}, px with diff > 1e-6: {(d > 1e-6).sum():,}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ndsm", default=str(WORK / "ahn_prod" / "ndsm.tif"))
    ap.add_argument("--out-dir", default=None, help="default: the folder of --ndsm")
    ap.add_argument("--compare", default=None, help="sample canopy_fraction.tif to compare with (small bbox only)")
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--mask-aoi", action=argparse.BooleanOptionalAction, default=None,
                    help="mask outside randstad_land + 500 m (default: True unless --compare is set)")
    a = ap.parse_args()
    do_mask = (a.compare is None) if a.mask_aoi is None else a.mask_aoi

    t0 = time.time()
    ndsm = Path(a.ndsm)
    if not ndsm.exists():
        sys.exit(f"missing {ndsm}")
    out_dir = Path(a.out_dir) if a.out_dir else ndsm.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    raw, out = out_dir / "canopy_fraction_raw.tif", out_dir / "canopy_fraction.tif"
    for p in (raw, out):
        if p.exists():
            p.unlink()

    with rasterio.open(ndsm) as src:
        h, w, tr, crs, nod = src.height, src.width, src.transform, src.crs, src.nodata
        if h % 2 or w % 2:
            sys.exit(f"nDSM shape {(h, w)} is not even, cannot aggregate 2x2")
        if abs(tr.a - 5.0) > 1e-6:
            sys.exit(f"expected 5 m pixels, got {tr.a}")
        print(f"nDSM: {w} x {h}, nodata={nod}", flush=True)

        tr10 = Affine(10.0, 0, tr.c, 0, -10.0, tr.f)
        profile = dict(driver="GTiff", dtype="float32", count=1, nodata=NODATA, width=w // 2, height=h // 2,
                       crs=crs, transform=tr10, tiled=True, blockxsize=512, blockysize=512,
                       compress="deflate", BIGTIFF="IF_SAFER")
        n_px = n_valid_px = n_zero = n_one = 0
        s_sum, s_min, s_max = 0.0, None, None
        with rasterio.open(raw, "w", **profile) as dst:
            for r0 in range(0, h, STRIP_ROWS):
                r1 = min(h, r0 + STRIP_ROWS)
                sh = r1 - r0
                arr = src.read(1, window=Window(0, r0, w, sh))
                valid = np.isfinite(arr) if nod is None else (arr != nod) & np.isfinite(arr)
                tree = (arr > HEIGHT_THRESHOLD_M) & valid
                n_valid = valid.astype("int32").reshape(sh // 2, 2, w // 2, 2).sum(axis=(1, 3))
                n_tree = tree.astype("int32").reshape(sh // 2, 2, w // 2, 2).sum(axis=(1, 3))
                frac = np.where(n_valid >= MIN_VALID_OF_4, n_tree / np.maximum(n_valid, 1), NODATA).astype("float32")
                dst.write(frac, 1, window=Window(0, r0 // 2, w // 2, sh // 2))
                v = frac[frac != NODATA]
                n_px += frac.size
                n_valid_px += v.size
                if v.size:
                    s_sum += float(v.sum(dtype="float64"))
                    n_zero += int((v == 0).sum())
                    n_one += int((v == 1).sum())
                    lo, hi = float(v.min()), float(v.max())
                    s_min = lo if s_min is None else min(s_min, lo)
                    s_max = hi if s_max is None else max(s_max, hi)
                print(f"  strip rows {r0}-{r1} of {h}", flush=True)

    steps = [
        "input: ndsm (5 m, negatives already set to 0)",
        f"binary canopy = nDSM > {HEIGHT_THRESHOLD_M} m on valid pixels",
        "2x2 block mean -> 10 m fraction in [0, 1], computed in row strips",
        f"NoData where fewer than {MIN_VALID_OF_4} of 4 source pixels are valid",
        "buildings NOT removed (M3 applies the M1 building mask)",
    ]
    cov_stats = None
    if do_mask:
        from prod_common import mask_tif_to_cog, write_prod_qa
        print("masking canopy_fraction to randstad_land + 500 m & writing COG ...", flush=True)
        cov_stats = mask_tif_to_cog(raw, out)
        steps.append("masked to NoData (-9999) outside randstad_land + 500 m, converted to COG")
    else:
        from rio_cogeo.cogeo import cog_translate
        from rio_cogeo.profiles import cog_profiles
        cog_translate(str(raw), str(out), cog_profiles.get("deflate"), nodata=NODATA,
                      overview_resampling="average", in_memory=False, quiet=True)

    period = "AHN (see ndsm.json)"
    nj = ndsm.with_suffix(".json")
    if nj.exists():
        period = json.loads(nj.read_text(encoding="utf-8")).get("acquisition_period", period)
    write_sidecar(
        out,
        source_resolution_m=5,
        output_resolution_m=10,
        resampling_method="2x2 block mean of binary (nDSM > 2 m)",
        acquisition_period=period,
        processing_steps=steps,
        effective_resolution_note=("Computed from 5 m nDSM; 10 m is the 2x2 aggregation. "
                                   "Includes buildings taller than 2 m."),
    )
    if cov_stats is not None:
        write_prod_qa("canopy_fraction", out, cov_stats, "randstad_land + 500 m", vmin=0.0, vmax=1.0)
    if not a.keep_raw:
        raw.unlink()

    print(f"\nsize: {w // 2} x {h // 2}")
    if n_valid_px:
        print(f"valid pixels: {100 * n_valid_px / n_px:.1f}%")
        print(f"min/mean/max: {s_min:.3f} / {s_sum / n_valid_px:.3f} / {s_max:.3f}")
        print(f"fraction == 0: {100 * n_zero / n_valid_px:.1f}% | fraction == 1: {100 * n_one / n_valid_px:.1f}%")
    else:
        print("no valid pixels")
    print(f"saved: {out}\ntime: {time.time() - t0:.1f} s")
    if a.compare:
        compare(a.compare, out)


if __name__ == "__main__":
    main()
