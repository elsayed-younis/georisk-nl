from pathlib import Path
import geopandas as gpd
import numpy as np


def qa_vector(gdf: gpd.GeoDataFrame, name: str, id_col: str, aoi_buffered_rd=None) -> dict:
    assert gdf.crs is not None and gdf.crs.to_epsg() == 28992, f"{name}: CRS must be EPSG:28992"
    assert len(gdf) > 0, f"{name}: empty"
    assert gdf.geometry.notna().all() and (~gdf.geometry.is_empty).all(), f"{name}: null/empty geometry"
    assert gdf.geometry.is_valid.all(), f"{name}: invalid geometry"
    assert gdf[id_col].notna().all() and gdf[id_col].is_unique, f"{name}: {id_col} must be unique"
    assert not gdf.geometry.has_z.any(), f"{name}: drop Z (use gdf.force_2d())"
    return {
        "name": name,
        "status": "PASS",
        "rows": int(len(gdf)),
        "crs": "EPSG:28992",
        "unique_id": "PASS",
        "has_z": False,
        "geom_types": sorted(gdf.geom_type.unique().tolist()),
    }


def qa_raster(
    path: str | Path,
    name: str,
    expected_dtype: str = "float32",
    expected_nodata: float = -9999.0,
    value_range: tuple[float, float] | None = None,
) -> dict:
    import rasterio
    from rasterio.windows import Window
    from rio_cogeo.cogeo import cog_validate

    path = Path(path)
    cog_ok, cog_errors, _ = cog_validate(str(path), quiet=True)
    assert cog_ok, f"{name}: invalid COG ({cog_errors})"

    with rasterio.open(path) as src:
        assert src.crs is not None and src.crs.to_epsg() == 28992, f"{name}: CRS must be EPSG:28992"
        actual_dtype = src.dtypes[0]
        assert actual_dtype == expected_dtype, f"{name}: dtype {actual_dtype} != {expected_dtype}"
        assert src.nodata == expected_nodata, f"{name}: nodata {src.nodata} != {expected_nodata}"

        total_px = int(src.height) * int(src.width)

        if total_px <= 25_000_000:
            arr = src.read(1)
            valid_mask = (
                (arr != expected_nodata) & (~np.isnan(arr))
                if np.issubdtype(arr.dtype, np.floating)
                else (arr != expected_nodata)
            )
            valid_px = int(valid_mask.sum())
            stats = {}
            if valid_px > 0:
                vals = arr[valid_mask].astype("float64")
                vmin, vmax = float(np.min(vals)), float(np.max(vals))
                if value_range is not None:
                    lo, hi = value_range
                    if lo is not None:
                        assert vmin >= lo, f"{name}: min {vmin} < {lo}"
                    if hi is not None:
                        assert vmax <= hi, f"{name}: max {vmax} > {hi}"
                stats = {
                    "min": round(vmin, 4),
                    "max": round(vmax, 4),
                    "mean": round(float(np.mean(vals)), 4),
                    "p50": round(float(np.percentile(vals, 50)), 4),
                    "p95": round(float(np.percentile(vals, 95)), 4),
                }
        else:
            strip_rows = 2048
            sample_stride = max(1, total_px // 2_000_000)
            valid_px = 0
            sum_val = 0.0
            vmin = None
            vmax = None
            samples = []

            for r0 in range(0, src.height, strip_rows):
                h = min(strip_rows, src.height - r0)
                arr = src.read(1, window=Window(0, r0, src.width, h))
                valid_mask = (
                    (arr != expected_nodata) & (~np.isnan(arr))
                    if np.issubdtype(arr.dtype, np.floating)
                    else (arr != expected_nodata)
                )
                n_v = int(valid_mask.sum())
                if n_v == 0:
                    continue
                vals = arr[valid_mask]
                valid_px += n_v
                sum_val += float(np.sum(vals, dtype="float64"))
                cur_min = float(np.min(vals))
                cur_max = float(np.max(vals))
                vmin = cur_min if vmin is None else min(vmin, cur_min)
                vmax = cur_max if vmax is None else max(vmax, cur_max)
                samples.append(vals[::sample_stride].astype("float64"))

            stats = {}
            if valid_px > 0:
                if value_range is not None:
                    lo, hi = value_range
                    if lo is not None:
                        assert vmin >= lo, f"{name}: min {vmin} < {lo}"
                    if hi is not None:
                        assert vmax <= hi, f"{name}: max {vmax} > {hi}"
                sample_arr = np.concatenate(samples) if samples else np.array([], dtype="float64")
                p50, p95 = (
                    (float(np.percentile(sample_arr, 50)), float(np.percentile(sample_arr, 95)))
                    if sample_arr.size > 0
                    else (vmin, vmax)
                )
                stats = {
                    "min": round(vmin, 4),
                    "max": round(vmax, 4),
                    "mean": round(sum_val / valid_px, 4),
                    "p50": round(p50, 4),
                    "p95": round(p95, 4),
                }

        valid_pct = round((valid_px / total_px) * 100.0, 4) if total_px > 0 else 0.0

        return {
            "name": name,
            "status": "PASS",
            "cog_valid": True,
            "crs": "EPSG:28992",
            "dtype": actual_dtype,
            "nodata": src.nodata,
            "shape": [int(src.height), int(src.width)],
            "resolution_m": [round(float(src.res[0]), 4), round(float(src.res[1]), 4)],
            "total_pixels": total_px,
            "valid_pixels": valid_px,
            "valid_pixel_pct": valid_pct,
            "nodata_pct": round(100.0 - valid_pct, 4),
            "stats": stats,
        }
