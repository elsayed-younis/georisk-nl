"""M2-6: DTM and DSM at 5 m from PDOK AHN WCS, then nDSM (delivered product).

- dtm_5m / dsm_5m are INTERMEDIATE (data/m2/work), not delivered (M0 decision).
- ndsm = DSM - DTM at 5 m (M0 decision: 5 m, not 0.5 m), delivered in silver/rasters/ndsm.
- The WCS server downsizes 0.5 m -> 5 m itself (checked: close to the block average of 0.5 m).
- Small DTM gaps (under buildings) are filled; large gaps (water) stay nodata.
- Negative nDSM (DSM < DTM) are set to 0 and counted (data/m2/work/ndsm_qa_notes.json).
RUN_MODE=sample -> Golden Tile only. Raw WCS tiles stay untouched in bronze.
"""
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.fill import fillnodata
from rasterio.transform import from_origin

from config import BRONZE, CRS, NODATA, RUN_MODE, SILVER, WORK, golden_tile
from raster_utils import check_raster, write_cog, write_sidecar

URL = "https://service.pdok.nl/rws/ahn/wcs/v1_0"
RES = 5
TILE_PX = 1000
WORKERS = 3
FILL_DISTANCE_PX = 8  # fill gaps up to ~80 m wide (40 m from valid data on each side)


def fetch_window(cov, row0, col0, h, w, minx, maxy, tiles_dir, mosaic, lock, counter, retries=3):
    x0 = minx + col0 * RES
    y1 = maxy - row0 * RES
    bbox = f"{x0},{y1 - h * RES},{x0 + w * RES},{y1}"
    out = tiles_dir / f"{cov}_r{row0}_c{col0}_{h}x{w}.tif"
    if not out.exists():
        last = None
        for attempt in range(1, retries + 1):
            try:
                r = requests.get(URL, params={
                    "SERVICE": "WCS", "VERSION": "1.0.0", "REQUEST": "GetCoverage", "COVERAGE": cov,
                    "CRS": CRS, "RESPONSE_CRS": CRS, "BBOX": bbox, "WIDTH": w, "HEIGHT": h,
                    "FORMAT": "GEOTIFF"}, timeout=300)
                if r.status_code != 200 or "tiff" not in r.headers.get("content-type", ""):
                    raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
                out.write_bytes(r.content)
                break
            except Exception as e:
                last = e
                time.sleep(4 * attempt)
        else:
            raise RuntimeError(f"{cov} window r{row0} c{col0} failed after {retries} tries: {last}")
        with lock:
            counter["n"] += 1
            print(f"  {cov} window r{row0} c{col0} ({h}x{w}) downloaded", flush=True)
    with rasterio.open(out) as ds:
        arr = ds.read(1).astype("float32")
        assert arr.shape == (h, w), f"{out.name}: got {arr.shape}, expected {(h, w)}"
        assert abs(ds.transform.c - x0) < 1e-6 and abs(ds.transform.f - y1) < 1e-6, f"{out.name}: grid shifted"
    arr[(~np.isfinite(arr)) | (arr > 1e30)] = np.nan  # WCS nodata is 3.4e38
    mosaic[row0:row0 + h, col0:col0 + w] = arr


def fetch_layer(cov, bbox):
    minx, miny, maxx, maxy = bbox
    width, height = int((maxx - minx) / RES), int((maxy - miny) / RES)
    tiles_dir = BRONZE / "ahn_sample_tiles"
    tiles_dir.mkdir(parents=True, exist_ok=True)
    mosaic = np.full((height, width), np.nan, dtype="float32")
    lock, counter = threading.Lock(), {"n": 0}
    jobs = [(r, c, min(TILE_PX, height - r), min(TILE_PX, width - c))
            for r in range(0, height, TILE_PX) for c in range(0, width, TILE_PX)]
    print(f"{cov}: {width} x {height} px at {RES} m, {len(jobs)} windows", flush=True)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for f in [ex.submit(fetch_window, cov, r, c, h, w, minx, maxy, tiles_dir, mosaic, lock, counter)
                  for (r, c, h, w) in jobs]:
            f.result()
    print(f"  done in {time.time() - t0:.0f} s ({counter['n']} new tiles)", flush=True)
    return mosaic


def write_plain(path, arr, transform):
    out = np.where(np.isfinite(arr), arr, NODATA).astype("float32")
    with rasterio.open(path, "w", driver="GTiff", height=out.shape[0], width=out.shape[1], count=1,
                       dtype="float32", crs=CRS, transform=transform, nodata=NODATA,
                       compress="deflate", tiled=True) as dst:
        dst.write(out, 1)


def main():
    if RUN_MODE != "sample":
        raise NotImplementedError("prod mode needs M0 approval and the VM - not built yet")
    t_start = time.time()
    bbox = golden_tile()["bbox"]
    minx, miny, maxx, maxy = bbox
    transform = from_origin(minx, maxy, RES, RES)

    dtm = fetch_layer("dtm_05m", bbox)
    dsm = fetch_layer("dsm_05m", bbox)
    valid_dtm_raw = float(np.isfinite(dtm).mean() * 100)

    # fill small DTM gaps (under buildings); large gaps (water) stay nodata
    valid = np.isfinite(dtm)
    filled = fillnodata(np.where(valid, dtm, 0).astype("float32"), mask=valid.astype("uint8"),
                        max_search_distance=FILL_DISTANCE_PX, smoothing_iterations=0)
    dtm_f = np.where(valid, dtm, filled).astype("float32")
    dtm_f[~valid & (filled == 0)] = np.nan  # fillnodata leaves 0 where it could not fill
    valid_dtm_filled = float(np.isfinite(dtm_f).mean() * 100)

    write_plain(WORK / "dtm_5m.tif", dtm_f, transform)
    write_plain(WORK / "dsm_5m.tif", dsm, transform)

    ndsm = dsm - dtm_f
    ok = np.isfinite(ndsm)
    neg = ok & (ndsm < 0)
    notes = {
        "negative_pixels": int(neg.sum()),
        "negative_pct_of_valid": round(float(100 * neg.sum() / max(ok.sum(), 1)), 3),
        "negative_min_m": float(ndsm[neg].min()) if neg.any() else 0.0,
        "dtm_valid_pct_raw": round(valid_dtm_raw, 2),
        "dtm_valid_pct_after_fill": round(valid_dtm_filled, 2),
    }
    ndsm[neg] = 0.0
    (WORK / "ndsm_qa_notes.json").write_text(json.dumps(notes, indent=2), encoding="utf-8")

    tmp = WORK / "ndsm_tmp.tif"
    write_plain(tmp, ndsm, transform)
    out = SILVER / "ndsm" / "ndsm.tif"
    write_cog(tmp, out)
    tmp.unlink()
    stats = check_raster(out, vmin=0, vmax=400)

    write_sidecar(
        out,
        source_resolution_m=0.5,
        output_resolution_m=5,
        resampling_method=("aggregation 0.5 m -> 5 m done by the PDOK WCS server (checked against block average "
                           "of 0.5 m: MAE 0.44 m DSM and 0.03 m DTM; nearest would be 1.25 m and 0.05 m)"),
        acquisition_period="AHN as served by PDOK WCS (dsm_05m, dtm_05m), retrieved 2026-11-17; flight years per AHN release",
        processing_steps=[
            "PDOK AHN WCS 1.0.0 coverages dsm_05m and dtm_05m, EPSG:28992, requested at 5 m in 1000x1000 px windows",
            f"DTM gaps filled with rasterio fillnodata (max search {FILL_DISTANCE_PX} px = {FILL_DISTANCE_PX * RES} m); larger gaps (water) stay nodata",
            "ndsm = DSM - DTM at 5 m (buildings not removed)",
            f"negative values set to 0: {notes['negative_pixels']} pixels ({notes['negative_pct_of_valid']}% of valid)",
            "nodata -9999 where DSM or DTM is missing, converted to COG",
        ],
        effective_resolution_note=("Native 0.5 m; delivered at 5 m (M0 decision) to keep the Randstad run feasible. "
                                   "DTM and DSM are intermediate and not delivered."),
    )
    print("\nOK ->", out)
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print("  notes:", notes)
    print(f"\nTOTAL time: {time.time() - t_start:.0f} s (limit: 300 s)")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
