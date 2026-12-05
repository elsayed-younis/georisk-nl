"""M2 prod: imperviousness (Copernicus CLMS Imperviousness Density 2024, 10 m) via CLMS API.

Splits prod_bbox() into sub-requests (resumable in bronze/imperviousness_api/prod/),
deduplicates the returned 100x100 km EPSG:3035 tiles, reprojects in row strips onto the
10 m EPSG:28992 grid (nearest neighbour), sets codes > 100 (including 255) to NoData (-9999),
masks outside randstad_land + 500 m, and writes COG + sidecar + qa_report.json.

Usage:
  # download + process full prod bbox (requires CLMS_SERVICE_KEY_FILE)
  .venv\\Scripts\\python.exe src\\m2_raster\\export_imperviousness_prod.py --confirm-prod
  # process already-extracted EPSG:3035 tiles from a folder (no API call)
  .venv\\Scripts\\python.exe src\\m2_raster\\export_imperviousness_prod.py --tiles-dir <dir> --confirm-prod
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from rasterio.windows import Window
from rio_cogeo.cogeo import cog_translate
from rio_cogeo.profiles import cog_profiles

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aoi_mask import fine_geometry, inside_mask, load_aoi  # noqa: E402
from clms_client import Client, extract_all, now_utc, sha256_of  # noqa: E402
from config import BRONZE, CRS, NODATA, WORK, prod_bbox  # noqa: E402
from prod_common import write_prod_qa  # noqa: E402
from raster_utils import write_sidecar  # noqa: E402

RES = 10.0
SRC_NODATA = 255
STRIP_ROWS = 2048  # ~31 MB uint8 per strip at full Randstad width


def bbox_rd_to_wnes(bbox_rd, pad_deg=0.002):
    """EPSG:28992 (minx, miny, maxx, maxy) -> CLMS [lon_min, lat_max, lon_max, lat_min]."""
    minx, miny, maxx, maxy = bbox_rd
    tr = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
    pts = []
    for i in range(11):
        t = i / 10
        x, y = minx + (maxx - minx) * t, miny + (maxy - miny) * t
        pts += [(x, miny), (x, maxy), (minx, y), (maxx, y)]
    lons, lats = zip(*[tr.transform(x, y) for x, y in pts])
    return [round(min(lons) - pad_deg, 6), round(max(lats) + pad_deg, 6),
            round(max(lons) + pad_deg, 6), round(min(lats) - pad_deg, 6)]


def split_bbox(bbox_rd, nx=2, ny=2):
    minx, miny, maxx, maxy = bbox_rd
    dx, dy = (maxx - minx) / nx, (maxy - miny) / ny
    return [(minx + ix * dx, miny + iy * dy, minx + (ix + 1) * dx, miny + (iy + 1) * dy)
            for iy in range(ny) for ix in range(nx)]


def fetch_prod_tiles(bbox_rd, bronze_root, nx=2, ny=2):
    """Download CLMS 10 m tiles in chunks with resume state; returns deduplicated .tif paths."""
    bronze_root = Path(bronze_root)
    bronze_root.mkdir(parents=True, exist_ok=True)
    state_path = bronze_root / "prod_requests.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"chunks": {}}

    client = None
    by_name = {}
    for idx, sub in enumerate(split_bbox(bbox_rd, nx, ny)):
        key = f"chunk_{idx}"
        entry = state["chunks"].get(key, {})
        if entry.get("status") != "done":
            client = client or Client()
            if entry.get("status") == "submitted" and entry.get("task_id"):
                task_id = entry["task_id"]
                print(f"[{key}] resuming task {task_id}")
            else:
                wnes = bbox_rd_to_wnes(sub)
                print(f"[{key}] submitting bbox {wnes}")
                task_id, body = client.submit(wnes)
                entry = {"status": "submitted", "task_id": task_id, "submitted_utc": now_utc(),
                         "bbox_rd": list(sub), "request_body": body}
                state["chunks"][key] = entry
                state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

            st = client.wait(task_id)
            url = st.get("DownloadURL")
            if not url:
                raise RuntimeError(f"{key}: Finished_ok but no DownloadURL")
            zip_path = bronze_root / f"task_{task_id}.zip"
            client.download(url, zip_path, st.get("FileSize"))
            tifs = extract_all(zip_path, bronze_root / f"task_{task_id}")
            entry.update({
                "status": "done", "finished_utc": now_utc(), "zip": zip_path.name,
                "zip_sha256": sha256_of(zip_path),
                "tifs": [str(t) for t in tifs],
            })
            state["chunks"][key] = entry
            state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        for p in entry.get("tifs", []):
            tp = Path(p)
            if tp.exists():
                by_name.setdefault(tp.name, tp)
    return sorted(by_name.values(), key=lambda p: p.name)


def reproject_mask_to_cog(tif_paths, bbox_rd, out_tif, aoi=None, buffered=None, do_mask=True):
    """Reproject EPSG:3035 uint8 tiles -> 10 m EPSG:28992 float32 COG in row strips."""
    out_tif = Path(out_tif)
    out_tif.parent.mkdir(parents=True, exist_ok=True)
    if do_mask and aoi is None:
        aoi = load_aoi()
    if do_mask and buffered is None:
        buffered = fine_geometry(aoi)

    minx, miny, maxx, maxy = bbox_rd
    width = int(round((maxx - minx) / RES))
    height = int(round((maxy - miny) / RES))
    raw = out_tif.with_name(f"{out_tif.stem}_raw_tmp.tif")
    if raw.exists():
        raw.unlink()

    tiled = width >= 512 and height >= 512
    profile = dict(driver="GTiff", width=width, height=height, count=1, dtype="float32",
                   crs=CRS, transform=from_origin(minx, maxy, RES, RES), nodata=NODATA,
                   tiled=tiled, compress="deflate", BIGTIFF="IF_SAFER")
    if tiled:
        profile.update(blockxsize=512, blockysize=512)

    n_aoi = n_aoi_valid = n_keep = n_keep_valid = n_over_100 = 0
    lo, hi, total_sum = np.inf, -np.inf, 0.0

    src_handles = [rasterio.open(p) for p in tif_paths]
    try:
        with rasterio.open(raw, "w", **profile) as dst_ds:
            for r0 in range(0, height, STRIP_ROWS):
                sh = min(STRIP_ROWS, height - r0)
                tr = from_origin(minx, maxy - r0 * RES, RES, RES)
                strip_u8 = np.full((sh, width), SRC_NODATA, dtype="uint8")
                for src in src_handles:
                    reproject(
                        source=rasterio.band(src, 1),
                        destination=strip_u8,
                        dst_transform=tr,
                        dst_crs=CRS,
                        resampling=Resampling.nearest,
                        src_nodata=SRC_NODATA,
                        dst_nodata=SRC_NODATA,
                        init_dest_nodata=False,
                    )
                over = (strip_u8 > 100) & (strip_u8 < SRC_NODATA)
                n_over_100 += int(over.sum())
                out = strip_u8.astype("float32")
                out[strip_u8 > 100] = NODATA

                if do_mask:
                    keep = inside_mask(buffered, tr, (sh, width))
                    land = inside_mask(aoi, tr, (sh, width))
                    out = np.where(keep, out, NODATA).astype("float32")
                else:
                    keep = np.ones((sh, width), dtype=bool)
                    land = keep

                dst_ds.write(out, 1, window=Window(0, r0, width, sh))
                valid = out != NODATA
                n_aoi += int(land.sum())
                n_aoi_valid += int((land & valid).sum())
                n_keep += int(keep.sum())
                n_keep_valid += int((keep & valid).sum())
                if valid.any():
                    vals = out[valid].astype("float64")
                    lo = min(lo, float(vals.min()))
                    hi = max(hi, float(vals.max()))
                    total_sum += float(vals.sum())
                print(f"  strip rows {r0}-{r0 + sh} of {height}", flush=True)
    finally:
        for src in src_handles:
            src.close()

    cog_translate(str(raw), str(out_tif), cog_profiles.get("deflate"),
                  nodata=NODATA, overview_resampling="average", in_memory=False, quiet=True)
    raw.unlink()

    pct = lambda a, b: round(100.0 * a / b, 3) if b else None
    return {
        "valid_pixels": n_keep_valid,
        "valid_pct_of_aoi": pct(n_aoi_valid, n_aoi),
        "valid_pct_of_mask": pct(n_keep_valid, n_keep),
        "aoi_pixels": n_aoi,
        "aoi_valid_pixels": n_aoi_valid,
        "aoi_pixels_without_value": n_aoi - n_aoi_valid,
        "codes_101_to_254_set_to_nodata": n_over_100,
        "min": None if not np.isfinite(lo) else round(lo, 4),
        "max": None if not np.isfinite(hi) else round(hi, 4),
        "mean": round(total_sum / n_keep_valid, 4) if n_keep_valid else None,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bbox", nargs=4, type=int, metavar=("MINX", "MINY", "MAXX", "MAXY"))
    ap.add_argument("--out-dir", default=str(WORK / "prod_products" / "imperviousness"))
    ap.add_argument("--tiles-dir", default=None, help="use already-extracted EPSG:3035 .tif tiles here instead of API")
    ap.add_argument("--confirm-prod", action="store_true", help="required for the default prod bbox")
    ap.add_argument("--mask-aoi", action=argparse.BooleanOptionalAction, default=None)
    a = ap.parse_args()
    if a.bbox is None and not a.confirm_prod:
        raise SystemExit("the default is the full prod bbox: add --confirm-prod")
    bbox = tuple(int(v) for v in (a.bbox or prod_bbox()))
    if any(v % int(RES) for v in bbox):
        raise SystemExit(f"bad bbox {bbox}: need multiples of {int(RES)} m")
    do_mask = (a.bbox is None) if a.mask_aoi is None else a.mask_aoi

    t0 = time.time()
    if a.tiles_dir:
        tifs = sorted(Path(a.tiles_dir).rglob("*.tif"))
    else:
        tifs = fetch_prod_tiles(bbox, BRONZE / "imperviousness_api" / "prod")
    if not tifs:
        raise SystemExit("no imperviousness source tiles found")
    print(f"using {len(tifs)} unique EPSG:3035 tiles:", [t.name for t in tifs])

    out_dir = Path(a.out_dir)
    out = out_dir / "imperviousness.tif"
    stats = reproject_mask_to_cog(tifs, bbox, out, do_mask=do_mask)

    steps = [
        "CLMS API download of Imperviousness Density 2024 (10 m, EPSG:3035), deduplicated 100x100 km tiles",
        f"Reprojected EPSG:3035 -> EPSG:28992 (nearest) in {STRIP_ROWS}-row strips onto the 10 m grid",
        f"Codes > 100 (including 255 outside area; {stats['codes_101_to_254_set_to_nodata']} px in 101..254) -> NoData (-9999)",
    ]
    if do_mask:
        steps.append("Masked to NoData (-9999) outside randstad_land + 500 m")
    steps.append("Converted to float32 COG (deflate)")

    write_sidecar(
        out,
        source_resolution_m=10,
        output_resolution_m=10,
        resampling_method="nearest (EPSG:3035 -> EPSG:28992)",
        acquisition_period="2024 (CLMS Imperviousness Density 2024)",
        processing_steps=steps,
        effective_resolution_note=("Native 10 m; reprojected with nearest neighbour, "
                                   "so pixels are not 1:1 with the source EPSG:3035 grid."),
    )
    mask_label = "randstad_land + 500 m" if do_mask else "bbox (unmasked)"
    qa = write_prod_qa("imperviousness", out, stats, mask_label, vmin=0.0, vmax=100.0)
    print("OK ->", out, "| QA checks:", qa["checks"], f"| {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
