"""Apply the AOI mask (randstad_land + 500 m) to prod hydrology mosaics and write sidecars + QA.

Local only: no network, no upload. The input mosaics are not modified.
Default output: data/m2/work/hydro_tiles/_masked/<name>/{<name>.tif, <name>.json, qa_report.json}

Usage:
  .venv\\Scripts\\python.exe src\\m2_raster\\mask_hydro_prod.py
  .venv\\Scripts\\python.exe src\\m2_raster\\mask_hydro_prod.py --sidecars-only
"""
import argparse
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
from config import NODATA, WORK  # noqa: E402
from hydro_core import MAX_AREA_HA  # noqa: E402
from raster_utils import write_sidecar  # noqa: E402

ROWS = 1024
DEFAULT_TILES = WORK / "hydro_tiles"
DEFAULT_DTM = WORK / "dtm_prod" / "dtm_5m.tif"
DEFAULT_DTM_JSON = WORK / "prod_products" / "dtm" / "dtm.json"


def outside_tiles(tiles_dir):
    out = []
    for f in sorted(Path(tiles_dir).glob("*/_done.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("status") == "outside_mosaic":
            out.append({"h3_id": d["h3_id"], "valid_pixels": 0, "reason": "hexagon outside the DTM mosaic"})
    return out


def dtm_period(dtm_json_path=DEFAULT_DTM_JSON):
    p = Path(dtm_json_path)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8")).get("acquisition_period", "AHN as served by PDOK WCS (dtm_05m)")
    return "AHN as served by PDOK WCS (dtm_05m)"


def write_hydro_sidecar(name, tif_path, period, outside_ids, max_area_ha=MAX_AREA_HA):
    common = [
        "input: prod dtm_5m (AHN DTM from PDOK WCS at 5 m, gaps <= 8 px filled)",
        "processed in 76 H3 res-5 tiles with 9 km buffer (float32, stitched on the DTM 5 m grid)",
        "pysheds: fill_pits -> fill_depressions -> resolve_flats -> flowdir (D8)",
    ]
    if outside_ids:
        common.append(f"tiles outside DTM mosaic skipped (0 valid px): {', '.join(outside_ids)}")
    if name == "flow_acc":
        steps = common + [
            "accumulation (cell count) x 25 m2 = contributing area in m2",
            "computed on DTM after fill_depressions; NOT filtered by area/depth",
            "NoData (-9999) where DTM is NoData or outside randstad_land + 500 m",
            "written as COG (deflate, nearest overviews)",
        ]
        note = ("Computed on the native 5 m DTM grid. Flow paths inside polders follow "
                "the depression-filled DTM, so they are indicative only.")
    else:
        steps = common + [
            "depth = filled DTM - original DTM; depth < 0.02 m set to 0",
            f"components larger than {max_area_ha} ha set to 0 (macro-depressions / polders; ADR-019)",
            "no depth cap applied (deepest cells visually reviewed with caveats)",
            "NoData (-9999) where DTM is NoData or outside randstad_land + 500 m",
            "written as COG (deflate, nearest overviews)",
        ]
        note = ("Native 5 m grid. Large depressions (polders) are removed by a 1 ha area "
                "threshold, so this shows local micro-depressions only.")
    return write_sidecar(
        tif_path,
        source_resolution_m=5,
        output_resolution_m=5,
        resampling_method="none (computed on native 5 m grid)",
        acquisition_period=period,
        processing_steps=steps,
        effective_resolution_note=note,
    )


def write_sidecars_only(masked_root, tiles_dir, dtm_json=DEFAULT_DTM_JSON):
    """Write <name>.json sidecars for already-masked COGs and set sidecar_present=True in qa_report.json."""
    masked_root = Path(masked_root)
    outside_ids = [t["h3_id"] for t in outside_tiles(tiles_dir)]
    period = dtm_period(dtm_json)
    for name in ("flow_acc", "bluespot_depth"):
        out_dir = masked_root / name
        tif = out_dir / f"{name}.tif"
        if not tif.exists():
            raise SystemExit(f"missing {tif}")
        sidecar = write_hydro_sidecar(name, tif, period, outside_ids)
        qa_path = out_dir / "qa_report.json"
        if qa_path.exists():
            qa = json.loads(qa_path.read_text(encoding="utf-8"))
            qa.setdefault("checks", {})["sidecar_present"] = True
            qa_path.write_text(json.dumps(qa, indent=2), encoding="utf-8")
        print(f"sidecar OK -> {sidecar}")


def process(name, aoi, buffered, empty, tiles_dir, dtm_path, masked_root, period):
    src_path = Path(tiles_dir) / "_mosaic" / f"{name}.tif"
    out_dir = Path(masked_root) / name
    out_dir.mkdir(parents=True, exist_ok=True)
    raw, final = out_dir / f"{name}_raw.tif", out_dir / f"{name}.tif"
    n = dict(aoi=0, aoi_dtm=0, aoi_valid=0, buf=0, buf_dtm=0, buf_valid=0, gt0=0, gt5=0)
    lo, hi, deep = np.inf, -np.inf, {}

    with rasterio.open(src_path) as src, rasterio.open(dtm_path) as dtm:
        if src.shape != dtm.shape or src.transform != dtm.transform:
            sys.exit(f"{name}: grid differs from the DTM")
        tiled = src.width >= 512 and src.height >= 512
        profile = dict(driver="GTiff", width=src.width, height=src.height, count=1, dtype="float32",
                       crs=src.crs, transform=src.transform, nodata=NODATA, tiled=tiled,
                       compress="deflate", BIGTIFF="IF_SAFER")
        if tiled:
            profile.update(blockxsize=512, blockysize=512)
        with rasterio.open(raw, "w", **profile) as dst:
            for r in range(0, src.height, ROWS):
                win = Window(0, r, src.width, min(ROWS, src.height - r))
                a = src.read(1, window=win)
                z = dtm.read(1, window=win)
                tr = src.window_transform(win)
                keep = inside_mask(buffered, tr, a.shape)
                land = inside_mask(aoi, tr, a.shape)
                out = np.where(keep, a, NODATA).astype("float32")
                dst.write(out, 1, window=win)

                valid = np.isfinite(out) & (out != NODATA)
                has_dtm = np.isfinite(z) & (z != dtm.nodata)
                for key, area in (("aoi", land), ("buf", keep)):
                    n[key] += int(area.sum())
                    n[key + "_dtm"] += int((area & has_dtm).sum())
                    n[key + "_valid"] += int((area & valid).sum())
                if valid.any():
                    v = out[valid]
                    lo, hi = min(lo, float(v.min())), max(hi, float(v.max()))
                if name == "bluespot_depth":
                    n["gt0"] += int((valid & (out > 0)).sum())
                    rows, cols = np.nonzero(valid & (out > 5))
                    n["gt5"] += rows.size
                    for row, col in zip(rows.tolist(), cols.tolist()):
                        x, y = src.xy(r + row, col)
                        cell = (int(x // 1000), int(y // 1000))
                        d = float(out[row, col])
                        if d > deep.get(cell, (0,))[0]:
                            deep[cell] = (d, round(x), round(y))

    cog_translate(str(raw), str(final), cog_profiles.get("deflate"), nodata=NODATA,
                  overview_resampling="nearest", in_memory=False, quiet=True)
    raw.unlink()
    write_hydro_sidecar(name, final, period, [t["h3_id"] for t in empty])
    ok = bool(cog_validate(str(final), quiet=True)[0])
    with rasterio.open(final) as m:
        crs, dtype, nodata = m.crs.to_string(), m.dtypes[0], m.nodata

    pct = lambda a, b: round(100 * a / b, 3) if b else None
    report = {
        "product": name,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "checks": {
            "cog_valid": ok, "crs": crs, "dtype": dtype, "nodata": nodata,
            "min": None if not np.isfinite(lo) else round(lo, 3),
            "max": None if not np.isfinite(hi) else round(hi, 3),
            "range_non_negative": bool(np.isfinite(lo) and lo >= 0),
            "sidecar_present": (out_dir / f"{name}.json").exists(),
        },
        "coverage": {
            "mask": "randstad_land + 500 m",
            "valid_pct_of_aoi": pct(n["aoi_valid"], n["aoi"]),
            "valid_pct_of_aoi_plus_500m": pct(n["buf_valid"], n["buf"]),
            "aoi_pixels": n["aoi"], "aoi_valid_pixels": n["aoi_valid"],
            "aoi_pixels_with_dtm_but_no_value": n["aoi_dtm"] - n["aoi_valid"],
            "aoi_pixels_without_dtm": n["aoi"] - n["aoi_dtm"],
            "buffered_pixels_with_dtm_but_no_value": n["buf_dtm"] - n["buf_valid"],
        },
        "notes": [f"tile {t['h3_id']}: {t['reason']}, 0 valid pixels" for t in empty],
        "tiles_outside_dtm": empty,
    }
    if name == "bluespot_depth":
        top = sorted(deep.values(), reverse=True)[:10]
        report["depth_review"] = {
            "status": "pending visual review",
            "pct_valid_depth_gt0": pct(n["gt0"], n["buf_valid"]),
            "pixels_gt_5m": n["gt5"],
            "deepest_per_1km_cell": [{"depth_m": round(d, 3), "x": x, "y": y} for d, x, y in top],
        }
    (out_dir / "qa_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tiles-dir", default=str(DEFAULT_TILES))
    ap.add_argument("--dtm", default=str(DEFAULT_DTM))
    ap.add_argument("--dtm-json", default=str(DEFAULT_DTM_JSON))
    ap.add_argument("--out-root", default=None, help="default: <tiles-dir>/_masked")
    ap.add_argument("--sidecars-only", action="store_true",
                    help="only write <name>.json sidecars and update sidecar_present in existing qa_report.json")
    a = ap.parse_args()

    masked_root = Path(a.out_root) if a.out_root else (Path(a.tiles_dir) / "_masked")
    if a.sidecars_only:
        write_sidecars_only(masked_root, a.tiles_dir, a.dtm_json)
        return

    aoi = load_aoi()
    buffered = fine_geometry(aoi)
    empty = outside_tiles(a.tiles_dir)
    period = dtm_period(a.dtm_json)
    print("tiles outside the DTM:", [t["h3_id"] for t in empty])
    for name in ("flow_acc", "bluespot_depth"):
        rep = process(name, aoi, buffered, empty, a.tiles_dir, a.dtm, masked_root, period)
        print(json.dumps({k: rep[k] for k in ("product", "checks", "coverage") if k in rep}, indent=2))


if __name__ == "__main__":
    main()
