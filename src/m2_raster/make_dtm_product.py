"""Build the prod dtm product (M3/M5): AOI + 500 m mask, COG, dtm.json sidecar, qa_report.json.

Local only: no network, no upload. The input DTM is not modified.
Default output: data/m2/work/prod_products/dtm/{dtm.tif, dtm.json, qa_report.json}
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
from raster_utils import write_sidecar  # noqa: E402

ROWS = 1024
DEFAULT_SRC = WORK / "dtm_prod" / "dtm_5m.tif"
DEFAULT_NOTES = WORK / "dtm_prod" / "dtm_5m_notes.json"
DEFAULT_OUT = WORK / "prod_products" / "dtm"


def build_dtm_product(src_path=DEFAULT_SRC, notes_path=DEFAULT_NOTES, out_dir=DEFAULT_OUT,
                      aoi=None, buffered=None):
    src_path, notes_path, out_dir = Path(src_path), Path(notes_path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw, final = out_dir / "dtm_raw.tif", out_dir / "dtm.tif"
    if aoi is None:
        aoi = load_aoi()
    if buffered is None:
        buffered = fine_geometry(aoi)

    n_aoi = n_aoi_valid = n_buf = n_buf_valid = n_low = 0
    lo, hi = np.inf, -np.inf

    with rasterio.open(src_path) as src:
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
                tr = src.window_transform(win)
                keep = inside_mask(buffered, tr, a.shape)
                land = inside_mask(aoi, tr, a.shape)
                ok = np.isfinite(a) & (a != src.nodata)
                out = np.where(keep & ok, a, NODATA).astype("float32")
                dst.write(out, 1, window=win)
                valid = out != NODATA
                n_aoi += int(land.sum())
                n_aoi_valid += int((land & valid).sum())
                n_buf += int(keep.sum())
                n_buf_valid += int(valid.sum())
                if valid.any():
                    v = out[valid]
                    lo, hi = min(lo, float(v.min())), max(hi, float(v.max()))
                    n_low += int((v < -7).sum())

    cog_translate(str(raw), str(final), cog_profiles.get("deflate"), nodata=NODATA,
                  overview_resampling="average", in_memory=False, quiet=True)
    raw.unlink()
    cog_ok = bool(cog_validate(str(final), quiet=True)[0])
    with rasterio.open(final) as m:
        crs, dtype, nodata = m.crs.to_string(), m.dtypes[0], m.nodata

    assembled = datetime.fromtimestamp(src_path.stat().st_mtime, timezone.utc).date().isoformat()
    write_sidecar(
        final,
        source_resolution_m=5,
        output_resolution_m=5,
        resampling_method="none after download (0.5 m aggregated to 5 m by the PDOK server)",
        acquisition_period=f"AHN as served by PDOK WCS (dtm_05m), mosaic assembled {assembled}; "
                           "flight years per AHN release",
        processing_steps=[
            "input: AHN DTM windows from PDOK WCS at 5 m over bbox (46230, 407370, 198150, 581520)",
            "windows mosaicked; small gaps (<= 8 px) filled, processed in strips",
            "NoData outside randstad_land + 500 m",
            "written as COG (deflate, average overviews)",
        ],
        effective_resolution_note="Bare-earth terrain on a 5 m grid; same grid as flow_acc and bluespot_depth. "
                                  "Larger gaps (e.g. where AHN has no ground return) stay NoData.",
    )

    pct = lambda a, b: round(100 * a / b, 3) if b else None
    report = {
        "product": "dtm",
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "checks": {"cog_valid": cog_ok, "crs": crs, "dtype": dtype, "nodata": nodata,
                   "min": None if not np.isfinite(lo) else round(lo, 3),
                   "max": None if not np.isfinite(hi) else round(hi, 3),
                   "sidecar_present": True},
        "coverage": {"mask": "randstad_land + 500 m",
                     "valid_pct_of_aoi": pct(n_aoi_valid, n_aoi),
                     "valid_pct_of_aoi_plus_500m": pct(n_buf_valid, n_buf),
                     "aoi_pixels": n_aoi, "aoi_pixels_without_value": n_aoi - n_aoi_valid},
        "notes": [f"{n_low} pixels below -7 m kept as in the source; not verified whether real pits or AHN artifacts"],
        "source_notes": json.loads(notes_path.read_text(encoding="utf-8")) if notes_path.exists() else {},
    }
    (out_dir / "qa_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--notes", default=str(DEFAULT_NOTES))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    a = ap.parse_args()
    rep = build_dtm_product(a.src, a.notes, a.out_dir)
    print(json.dumps({k: rep[k] for k in ("checks", "coverage", "notes")}, indent=2))


if __name__ == "__main__":
    main()
