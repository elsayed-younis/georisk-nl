"""Shared raster helpers for M2: COG writing, contract checks, sidecar JSON.

Contract: docs/SCHEMA.md section 2 (COG valid, EPSG:28992, float32, nodata -9999).
Exception approved by M0: categorical masks (water_mask) are uint8 with nodata 255.
"""
import hashlib
import json
from pathlib import Path

import numpy as np
import rasterio
from rio_cogeo.cogeo import cog_translate, cog_validate
from rio_cogeo.profiles import cog_profiles

from config import CRS, NODATA


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_cog(src, dst, nodata=NODATA, overview_resampling="average") -> Path:
    """Convert src GeoTIFF to a deflate-compressed COG at dst."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cog_translate(
        str(src),
        str(dst),
        cog_profiles.get("deflate"),
        nodata=nodata,
        overview_resampling=overview_resampling,
        in_memory=False,
        quiet=True,
    )
    return dst


def check_raster(path, vmin=None, vmax=None, dtype="float32", nodata=NODATA, allowed=None) -> dict:
    """Validate a delivered raster against the contract. Raises AssertionError on failure.

    allowed: optional set of allowed values (for categorical masks, nodata included).
    Uses strip-wise scanning when pixel count >= 100M so prod 5m/10m COGs never OOM.
    """
    from rasterio.windows import Window

    path = Path(path)
    ok, errors, _ = cog_validate(str(path))
    assert ok, f"{path.name}: not a valid COG: {errors}"
    with rasterio.open(path) as ds:
        assert ds.crs is not None and ds.crs.to_epsg() == 28992, f"{path.name}: CRS must be EPSG:28992"
        assert ds.dtypes[0] == dtype, f"{path.name}: dtype must be {dtype}, got {ds.dtypes[0]}"
        assert ds.nodata == nodata, f"{path.name}: nodata must be {nodata}, got {ds.nodata}"
        res = ds.res
        bounds = tuple(ds.bounds)
        shape = ds.shape
        total_px = ds.height * ds.width

        if total_px < 100_000_000:
            raw = ds.read(1)
            arr = ds.read(1, masked=True)
            assert arr.count() > 0, f"{path.name}: no valid pixels"
            if allowed is not None:
                extra = set(np.unique(raw).tolist()) - set(allowed)
                assert not extra, f"{path.name}: unexpected values {sorted(extra)}"
            vals = arr.compressed()
            stats = {
                "file": path.name,
                "shape": shape,
                "res_m": res,
                "bounds": bounds,
                "valid_pct": round(100.0 * arr.count() / arr.size, 2),
                "min": float(vals.min()),
                "max": float(vals.max()),
                "mean": float(vals.mean()),
                "p1": float(np.percentile(vals, 1)),
                "p99": float(np.percentile(vals, 99)),
                "cog_valid": True,
            }
        else:
            valid_px = 0
            lo, hi, total_sum = np.inf, -np.inf, 0.0
            samples = []
            allowed_set = set(allowed) if allowed is not None else None
            for r0 in range(0, ds.height, 1024):
                h = min(1024, ds.height - r0)
                raw = ds.read(1, window=Window(0, r0, ds.width, h))
                if allowed_set is not None:
                    extra = set(np.unique(raw).tolist()) - allowed_set
                    assert not extra, f"{path.name}: unexpected values {sorted(extra)}"
                valid = (raw != nodata) & np.isfinite(raw) if np.issubdtype(raw.dtype, np.floating) else (raw != nodata)
                cnt = int(valid.sum())
                if cnt:
                    v = raw[valid].astype("float64")
                    valid_px += cnt
                    lo = min(lo, float(v.min()))
                    hi = max(hi, float(v.max()))
                    total_sum += float(v.sum())
                    samples.append(v[::max(1, v.size // 4096)])
            assert valid_px > 0, f"{path.name}: no valid pixels"
            samp = np.concatenate(samples)
            stats = {
                "file": path.name,
                "shape": shape,
                "res_m": res,
                "bounds": bounds,
                "valid_pct": round(100.0 * valid_px / total_px, 2),
                "min": float(lo),
                "max": float(hi),
                "mean": float(total_sum / valid_px),
                "p1": float(np.percentile(samp, 1)),
                "p99": float(np.percentile(samp, 99)),
                "cog_valid": True,
            }
    if vmin is not None:
        assert stats["min"] >= vmin, f"{path.name}: min {stats['min']} < {vmin}"
    if vmax is not None:
        assert stats["max"] <= vmax, f"{path.name}: max {stats['max']} > {vmax}"
    return stats


def write_sidecar(tif, source_resolution_m, output_resolution_m, resampling_method,
                  acquisition_period, processing_steps, effective_resolution_note,
                  nodata=NODATA) -> Path:
    """Write <name>.json next to the tif using exactly the fields required by SCHEMA.md 2.2."""
    tif = Path(tif)
    with rasterio.open(tif) as ds:
        origin = [ds.transform.c, ds.transform.f]
    meta = {
        "source_resolution_m": source_resolution_m,
        "output_resolution_m": output_resolution_m,
        "resampling_method": resampling_method,
        "pixel_grid_origin": origin,
        "nodata": nodata,
        "crs": CRS,
        "acquisition_period": acquisition_period,
        "processing_steps": processing_steps,
        "effective_resolution_note": effective_resolution_note,
        "checksum_sha256": sha256(tif),
    }
    out = tif.with_suffix(".json")
    out.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return out
