"""Hydrology for ONE H3 res 5 tile (prod design rev 2.4, section 13). Building block of the tile driver.

Same steps as hydro_bluespot.py (float32 variant): fill_pits -> fill_depressions -> resolve_flats ->
flowdir -> accumulation; bluespot_depth = filled - original (>= 2 cm, else 0); components larger than
1 ha removed (apply_filters is imported, not copied). NoData stays -9999.

Per tile:
  1. window = hex bounding box + buffer (9 km, seam test) clipped to the DTM mosaic, cut out to a temp tif
  2. hydrology on the whole window (buffer included, so flow paths are not cut at the tile edge)
  3. keep only the CORE: pixels whose centre lies inside the hexagon (rasterize, pixel-centre rule);
     every pixel belongs to exactly one tile because neighbouring hexagons share their vertices
  4. write flow_acc.tif and bluespot_depth.tif (core bbox, NoData outside the hexagon), then _done.json LAST
Stitching tiles into one mosaic = take each tile's valid pixels (a later step).

Untested on real AHN data and on coastal tiles (sea = NoData). RAM must be measured on Linux in the dry-run.

CLI (one tile per process, so Python releases all memory between tiles):
  .venv\\Scripts\\python.exe src\\m2_raster\\hydro_core.py --dtm <dtm_mosaic.tif> --tile <h3_res5_id>
"""
import argparse
import gc
import json
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).parent))

from config import CRS, NODATA, WORK, _snap_out
from hydro_bluespot import MIN_DEPTH_M, PIXEL_AREA_M2, apply_filters
from hydro_tiles_plan import BUFFER_M, clip, hex_polygon_rd

MAX_AREA_HA = 1.0
PIXEL = 5


def tile_geometry(h3_id, mosaic_bounds, buffer_m=BUFFER_M):
    """Return (hexagon in EPSG:28992, core bbox, window bbox), both snapped to 30 m and clipped to the mosaic."""
    to_rd = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
    poly = hex_polygon_rd(h3_id, to_rd)
    core = _snap_out(poly.bounds)
    window = _snap_out(clip((core[0] - buffer_m, core[1] - buffer_m, core[2] + buffer_m, core[3] + buffer_m),
                            mosaic_bounds))
    return poly, clip(core, window), window


def core_mask(poly, bbox):
    """True where the pixel centre lies inside the hexagon. bbox = (minx, miny, maxx, maxy), 5 m pixels."""
    shape = (round((bbox[3] - bbox[1]) / PIXEL), round((bbox[2] - bbox[0]) / PIXEL))
    transform = from_origin(bbox[0], bbox[3], PIXEL, PIXEL)
    m = rasterize([(poly, 1)], out_shape=shape, transform=transform, fill=0, all_touched=False, dtype="uint8")
    return m.astype(bool)


def extract_window(mosaic_path, bbox, out_path):
    with rasterio.open(mosaic_path) as src:
        res = src.res[0]
        col0 = round((bbox[0] - src.bounds.left) / res)
        row0 = round((src.bounds.top - bbox[3]) / res)
        w = round((bbox[2] - bbox[0]) / res)
        h = round((bbox[3] - bbox[1]) / res)
        if col0 < 0 or row0 < 0 or col0 + w > src.width or row0 + h > src.height:
            raise ValueError(f"window {bbox} is outside the mosaic {tuple(src.bounds)}")
        data = src.read(1, window=Window(col0, row0, w, h))
        prof = src.profile.copy()
    for k in ("blockxsize", "blockysize"):
        prof.pop(k, None)
    prof.update(driver="GTiff", width=w, height=h, transform=from_origin(bbox[0], bbox[3], res, res),
                tiled=False, compress="none")
    with rasterio.open(out_path, "w", **prof) as dst:
        dst.write(data, 1)
    return h, w


def compute_window(dtm_path, max_area_ha=MAX_AREA_HA):
    """flow_acc (m2) and bluespot_depth (m) for a whole DTM window, float32, NoData = -9999."""
    from pysheds.grid import Grid

    with rasterio.open(dtm_path) as src:
        orig = src.read(1).astype("float32")
        nod = src.nodata
    valid = np.isfinite(orig) if nod is None else (orig != nod) & np.isfinite(orig)

    grid = Grid.from_raster(str(dtm_path))
    dem = grid.read_raster(str(dtm_path))
    flooded = grid.fill_depressions(grid.fill_pits(dem))
    inflated = grid.resolve_flats(flooded)
    fdir = grid.flowdir(inflated)
    acc = grid.accumulation(fdir)
    flooded_np = np.asarray(flooded, dtype="float32")
    acc_np = np.asarray(acc, dtype="float32")
    del grid, dem, inflated, fdir, acc, flooded
    gc.collect()

    depth = (flooded_np - orig).astype("float32")
    del flooded_np
    depth = np.where(valid & np.isfinite(depth), depth, 0.0).astype("float32")
    depth[depth < MIN_DEPTH_M] = 0.0
    depth = apply_filters(depth, valid, max_area_ha, None)

    flow_m2 = acc_np * np.float32(PIXEL_AREA_M2)
    flow_out = np.where(valid & np.isfinite(flow_m2), flow_m2, NODATA).astype("float32")
    depth_out = np.where(valid, depth, NODATA).astype("float32")
    return flow_out, depth_out


def _write(path, arr, bbox):
    prof = dict(driver="GTiff", dtype="float32", nodata=NODATA, count=1, compress="deflate", tiled=True,
                blockxsize=512, blockysize=512, crs=CRS, width=arr.shape[1], height=arr.shape[0],
                transform=from_origin(bbox[0], bbox[3], PIXEL, PIXEL))
    with rasterio.open(path, "w", **prof) as dst:
        dst.write(arr.astype("float32"), 1)


def process_tile(h3_id, mosaic_path, out_root, work_dir, buffer_m=BUFFER_M, max_area_ha=MAX_AREA_HA):
    out_dir = Path(out_root) / h3_id
    done = out_dir / "_done.json"
    if done.exists():
        print("skip (already done):", h3_id)
        return json.loads(done.read_text(encoding="utf-8"))

    t0 = time.time()
    with rasterio.open(mosaic_path) as src:
        mosaic_bounds = tuple(src.bounds)
    poly, core, window = tile_geometry(h3_id, mosaic_bounds, buffer_m)
    out_dir.mkdir(parents=True, exist_ok=True)
    if core[0] >= core[2] or core[1] >= core[3]:
        # hexagon does not overlap the mosaic (only its buffer does): no rasters are written
        info = {"h3_id": h3_id, "status": "outside_mosaic", "hex_pixels": 0, "valid_pixels": 0,
                "bluespot_pixels": 0, "seconds": round(time.time() - t0, 1)}
        done.write_text(json.dumps(info, indent=1), encoding="utf-8")
        print(f"{h3_id}: outside the DTM mosaic, skipped (no rasters)")
        return info
    Path(work_dir).mkdir(parents=True, exist_ok=True)
    tmp = Path(work_dir) / f"window_{h3_id}.tif"

    h, w = extract_window(mosaic_path, window, tmp)
    flow, depth = compute_window(tmp, max_area_ha)
    tmp.unlink()

    r0 = round((window[3] - core[3]) / PIXEL)
    c0 = round((core[0] - window[0]) / PIXEL)
    ch = round((core[3] - core[1]) / PIXEL)
    cw = round((core[2] - core[0]) / PIXEL)
    inside = core_mask(poly, core)
    flow_c = np.where(inside, flow[r0:r0 + ch, c0:c0 + cw], NODATA).astype("float32")
    depth_c = np.where(inside, depth[r0:r0 + ch, c0:c0 + cw], NODATA).astype("float32")
    del flow, depth
    gc.collect()

    _write(out_dir / "flow_acc.tif", flow_c, core)
    _write(out_dir / "bluespot_depth.tif", depth_c, core)
    n_hex = int(inside.sum())
    n_valid = int((flow_c != NODATA).sum())
    info = {
        "h3_id": h3_id, "core_bbox": core, "window_bbox": window, "window_px": [h, w],
        "hex_pixels": n_hex, "valid_pixels": n_valid,
        "bluespot_pixels": int((depth_c >= MIN_DEPTH_M).sum()),
        "buffer_m": buffer_m, "max_area_ha": max_area_ha, "seconds": round(time.time() - t0, 1),
    }
    done.write_text(json.dumps(info, indent=1), encoding="utf-8")   # written LAST (resume marker)
    print(f"{h3_id}: window {h}x{w}, hex px {n_hex:,}, valid {n_valid:,}, {info['seconds']} s")
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dtm", required=True, help="DTM mosaic (5 m, EPSG:28992, NoData -9999)")
    ap.add_argument("--tile", required=True, help="H3 res 5 id")
    ap.add_argument("--out", default=str(WORK / "hydro_tiles"))
    ap.add_argument("--buffer-m", type=float, default=BUFFER_M)
    a = ap.parse_args()
    process_tile(a.tile, a.dtm, a.out, WORK / "hydro_tmp", a.buffer_m)


if __name__ == "__main__":
    main()
