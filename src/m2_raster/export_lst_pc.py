"""lst_c without Google Earth Engine: same method as export_lst.py, data from Microsoft Planetary Computer.

Source: Landsat 8/9 Collection 2 Level-2, Tier 1 (`landsat-c2-l2`, USGS data mirrored by Microsoft,
no account needed). Same steps as export_lst.py:
  - months 6-8 of 2022-2026, Landsat 8 + 9, Tier 1 only
  - mask QA_PIXEL bit 0 (fill), bit 3 (cloud), bit 4 (cloud shadow) and ST_B10 = 0 (fill)
  - LST_C = ST_B10 * 0.00341802 + 149.0 - 273.15
  - per-pixel median over all valid observations, 30 m grid of the Golden Tile (EPSG:28992)
  - values outside the SCHEMA v1.1 range [-10, 70] C -> NoData (never clipped)
Each scene is warped onto the 30 m Golden Tile grid with nearest neighbour (GEE default as well).

Run from the repo root:  .venv/bin/python src/m2_raster/export_lst_pc.py
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import numpy as np
import planetary_computer
import pystac_client
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from pyproj import Transformer

from config import CRS, NODATA, RUN_MODE, SILVER, WORK, golden_tile
from raster_utils import check_raster, write_cog, write_sidecar

RES = 30
YEARS = range(2022, 2027)
LST_MIN, LST_MAX = -10.0, 70.0           # SCHEMA.md v1.1 section 2.1
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"


def search(bbox_rd):
    to_wgs = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True).transform
    x0, y0 = to_wgs(bbox_rd[0], bbox_rd[1])
    x1, y1 = to_wgs(bbox_rd[2], bbox_rd[3])
    cat = pystac_client.Client.open(STAC, modifier=planetary_computer.sign_inplace)
    items = []
    for y in YEARS:
        items += cat.search(
            collections=["landsat-c2-l2"], bbox=[x0, y0, x1, y1], datetime=f"{y}-06-01/{y}-08-31",
            query={"platform": {"in": ["landsat-8", "landsat-9"]},
                   "landsat:collection_category": {"eq": "T1"}},
        ).item_collection().items
    return sorted({i.id: i for i in items}.values(), key=lambda i: i.id)


def read_on_grid(href, transform, shape, dtype):
    with rasterio.open(href) as src:
        with WarpedVRT(src, crs=CRS, transform=transform, width=shape[1], height=shape[0],
                       resampling=Resampling.nearest, src_nodata=None, nodata=None) as vrt:
            return vrt.read(1, out_dtype=dtype)


def main():
    if RUN_MODE != "sample":
        raise NotImplementedError("prod mode needs M0 approval and the VM - not built yet")
    t0 = time.time()
    bbox = golden_tile()["bbox"]
    shape = (int((bbox[3] - bbox[1]) / RES), int((bbox[2] - bbox[0]) / RES))
    transform = Affine(RES, 0, bbox[0], 0, -RES, bbox[3])
    items = search(bbox)
    print("scenes (Landsat 8+9 T1, Jun-Aug 2022-2026):", len(items), flush=True)

    cache = WORK / "lst_pc_scenes"
    cache.mkdir(parents=True, exist_ok=True)
    stack, used = [], []
    for k, it in enumerate(items, 1):
        f = cache / f"{it.id}.npy"
        if f.exists():
            lst = np.load(f)
        else:
            for attempt in range(4):
                try:
                    st = read_on_grid(it.assets["lwir11"].href, transform, shape, "uint16")
                    qa = read_on_grid(it.assets["qa_pixel"].href, transform, shape, "uint16")
                    break
                except rasterio.errors.RasterioIOError as e:
                    print("  retry", it.id, e, flush=True)
                    time.sleep(5 * (attempt + 1))
                    it = planetary_computer.sign(it)
            else:
                raise SystemExit(f"cannot read {it.id}; run again to resume")
            bad = (qa & 1).astype(bool) | ((qa >> 3) & 1).astype(bool) | ((qa >> 4) & 1).astype(bool) | (st == 0)
            lst = np.where(bad, np.nan, st * 0.00341802 + 149.0 - 273.15).astype("float32")
            np.save(f, lst)
        n = int(np.isfinite(lst).sum())
        if n:
            stack.append(lst)
            used.append(it.id)
        print(f"[{k}/{len(items)}] {it.id} valid px {n}", flush=True)

    med = np.nanmedian(np.stack(stack), axis=0).astype("float32")
    valid = np.isfinite(med)
    bad = valid & ((med < LST_MIN) | (med > LST_MAX))
    notes = {"plausible_range_c": [LST_MIN, LST_MAX], "valid_pixels_before": int(valid.sum()),
             "pixels_out_of_range_set_to_nodata": int(bad.sum()),
             "max_c": float(np.nanmax(med)), "min_c": float(np.nanmin(med))}
    mosaic = np.where(valid & ~bad, med, np.float32(NODATA)).astype("float32")
    (WORK / "lst_qa_notes.json").write_text(json.dumps(notes, indent=2), encoding="utf-8")
    print("qa notes:", notes, flush=True)

    tmp = WORK / "lst_tmp.tif"
    with rasterio.open(tmp, "w", driver="GTiff", height=shape[0], width=shape[1], count=1,
                       dtype="float32", crs=CRS, transform=transform, nodata=NODATA) as dst:
        dst.write(mosaic, 1)
    out = SILVER / "lst_c" / "lst_c.tif"
    write_cog(tmp, out)
    tmp.unlink()
    stats = check_raster(out, vmin=LST_MIN, vmax=LST_MAX)
    write_sidecar(
        out, source_resolution_m=100, output_resolution_m=30,
        resampling_method="nearest; the 30 m ST product is already resampled from 100 m TIRS by USGS",
        acquisition_period="2022-06-01/2026-08-31 (summers Jun-Aug)",
        processing_steps=[
            "Microsoft Planetary Computer STAC landsat-c2-l2 (USGS Landsat 8/9 C2 L2), Tier 1, months 6-8 of 2022-2026",
            f"{len(items)} scenes found, {len(used)} with valid pixels over the tile",
            "each scene warped to the Golden Tile 30 m grid (EPSG:28992) with nearest neighbour",
            "cloud mask from QA_PIXEL: bit 0 (fill), bit 3 (cloud), bit 4 (cloud shadow); ST_B10 = 0 is fill",
            "LST_C = ST_B10 * 0.00341802 + 149.0 - 273.15",
            "per-pixel median over all valid observations",
            f"{int(bad.sum())} pixels outside the SCHEMA v1.1 range [{LST_MIN}, {LST_MAX}] C set to NoData (not clipped)",
        ],
        effective_resolution_note="TIRS native resolution is 100 m; delivered on a 30 m grid. Real detail is about 100 m.",
    )
    print("OK ->", out, stats, f"{time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
