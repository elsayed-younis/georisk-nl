"""Shared prod helpers for M2: strip-wise AOI masking, COG output, and windowed QA."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window
from rio_cogeo.cogeo import cog_translate, cog_validate
from rio_cogeo.profiles import cog_profiles

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aoi_mask import fine_geometry, inside_mask, load_aoi  # noqa: E402
from config import NODATA  # noqa: E402

DEFAULT_ROWS = 1024


def mask_tif_to_cog(src_path, dst_path, aoi=None, buffered=None, coarse=False,
                    nodata=NODATA, overview_resampling="average", rows_per_strip=DEFAULT_ROWS):
    """Mask src_path outside AOI (+500 m for fine, all_touched=True for coarse) and write a COG.

    Processes in row strips so large 5 m / 10 m mosaics never exceed memory.
    Returns a dict of windowed coverage and value statistics.
    """
    src_path, dst_path = Path(src_path), Path(dst_path)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if aoi is None:
        aoi = load_aoi()
    keep_geom = aoi if coarse else (buffered if buffered is not None else fine_geometry(aoi))

    raw = dst_path.with_name(f"{dst_path.stem}_masked_tmp.tif")
    if raw.exists():
        raw.unlink()

    n_aoi = n_aoi_valid = n_keep = n_keep_valid = 0
    lo, hi, total_sum = np.inf, -np.inf, 0.0

    with rasterio.open(src_path) as src:
        dtype = src.dtypes[0]
        src_nodata = src.nodata
        profile = dict(
            driver="GTiff", width=src.width, height=src.height, count=1, dtype=dtype,
            crs=src.crs, transform=src.transform, nodata=nodata, tiled=True,
            blockxsize=min(512, max(16, (src.width // 16) * 16 or 16)),
            blockysize=min(512, max(16, (src.height // 16) * 16 or 16)),
            compress="deflate", BIGTIFF="IF_SAFER",
        )
        if src.width < 512 or src.height < 512:
            profile["tiled"] = False
            profile.pop("blockxsize")
            profile.pop("blockysize")

        with rasterio.open(raw, "w", **profile) as dst:
            for r in range(0, src.height, rows_per_strip):
                h = min(rows_per_strip, src.height - r)
                win = Window(0, r, src.width, h)
                arr = src.read(1, window=win)
                tr = src.window_transform(win)
                keep = inside_mask(keep_geom, tr, arr.shape, all_touched=coarse)
                land = keep if coarse else inside_mask(aoi, tr, arr.shape, all_touched=False)

                if np.issubdtype(arr.dtype, np.floating):
                    ok = np.isfinite(arr)
                    if src_nodata is not None and np.isfinite(src_nodata):
                        ok &= (arr != src_nodata)
                else:
                    ok = np.ones(arr.shape, dtype=bool) if src_nodata is None else (arr != src_nodata)

                out = np.where(keep & ok, arr, nodata).astype(dtype)
                dst.write(out, 1, window=win)

                valid = out != nodata
                if np.issubdtype(out.dtype, np.floating):
                    valid &= np.isfinite(out)
                n_aoi += int(land.sum())
                n_aoi_valid += int((land & valid).sum())
                n_keep += int(keep.sum())
                n_keep_valid += int((keep & valid).sum())
                if valid.any():
                    vals = out[valid].astype("float64")
                    lo = min(lo, float(vals.min()))
                    hi = max(hi, float(vals.max()))
                    total_sum += float(vals.sum())

    cog_translate(
        str(raw), str(dst_path), cog_profiles.get("deflate"),
        nodata=nodata, overview_resampling=overview_resampling, in_memory=False, quiet=True,
    )
    raw.unlink()

    pct = lambda a, b: round(100.0 * a / b, 3) if b else None
    return {
        "valid_pixels": n_keep_valid,
        "valid_pct_of_aoi": pct(n_aoi_valid, n_aoi),
        "valid_pct_of_mask": pct(n_keep_valid, n_keep),
        "aoi_pixels": n_aoi,
        "aoi_valid_pixels": n_aoi_valid,
        "aoi_pixels_without_value": n_aoi - n_aoi_valid,
        "min": None if not np.isfinite(lo) else round(lo, 4),
        "max": None if not np.isfinite(hi) else round(hi, 4),
        "mean": round(total_sum / n_keep_valid, 4) if n_keep_valid else None,
    }


def write_prod_qa(product_name, tif_path, stats, mask_label, vmin=None, vmax=None, notes=None, extra=None):
    """Validate COG + contract metadata and write qa_report.json next to tif_path."""
    tif_path = Path(tif_path)
    ok = bool(cog_validate(str(tif_path), quiet=True)[0])
    with rasterio.open(tif_path) as ds:
        crs, dtype, nodata = ds.crs.to_string(), ds.dtypes[0], ds.nodata
        shape = [int(ds.height), int(ds.width)]
        res = [round(float(ds.res[0]), 4), round(float(ds.res[1]), 4)]

    lo, hi = stats.get("min"), stats.get("max")
    in_range = True
    if lo is not None and vmin is not None:
        in_range &= (lo >= vmin)
    if hi is not None and vmax is not None:
        in_range &= (hi <= vmax)

    report = {
        "product": product_name,
        "run_mode": "prod",
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "checks": {
            "cog_valid": ok,
            "crs": crs,
            "dtype": dtype,
            "nodata": nodata,
            "shape": shape,
            "resolution_m": res,
            "min": lo,
            "max": hi,
            "mean": stats.get("mean"),
            "range_ok": bool(in_range and lo is not None),
            "sidecar_present": tif_path.with_suffix(".json").exists(),
        },
        "coverage": {
            "mask": mask_label,
            "valid_pixels": stats.get("valid_pixels"),
            "valid_pct_of_aoi": stats.get("valid_pct_of_aoi"),
            "valid_pct_of_mask": stats.get("valid_pct_of_mask"),
            "aoi_pixels": stats.get("aoi_pixels"),
            "aoi_pixels_without_value": stats.get("aoi_pixels_without_value"),
        },
        "notes": notes or [],
    }
    if extra:
        report.update(extra)
    out = tif_path.with_name("qa_report.json")
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
