"""Download a PDOK Luchtfoto (open aerial imagery, CC BY 4.0) mosaic for the preview ground texture.

Tiles the WMS GetMap over the bounds of a raster (EPSG:28992), retries truncated JPEGs and writes one
RGB GeoTIFF plus _source.json. Preview only: nothing here goes to the lake.

    python tools/preview/fetch_luchtfoto.py --like dtm_golden_5m.tif --out data/m3/preview/data/luchtfoto

A whole study area: --land <polygons> fetches only the tiles that touch the land (the rest of the mosaic stays black),
--workers fetches a few tiles at a time, and a stopped run continues where it was (tiles done are kept in
_progress_<res>m.json next to the GeoTIFF).
"""

from __future__ import annotations

import argparse
import io
import json
import math
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.transform import from_origin
from rasterio.windows import Window

WMS = "https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0"
TILE_PX = 2048  # service MaxWidth/MaxHeight is 2500; a multiple of the GeoTIFF block, so each block is written once


def get_tile(layer: str, bbox: tuple[float, float, float, float], w: int, h: int, tries: int = 5) -> np.ndarray:
    q = {"service": "WMS", "version": "1.3.0", "request": "GetMap", "layers": layer, "styles": "",
         "crs": "EPSG:28992", "bbox": ",".join(f"{v:.2f}" for v in bbox), "width": w, "height": h,
         "format": "image/jpeg"}
    url = f"{WMS}?{urllib.parse.urlencode(q)}"
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                if not r.headers.get("Content-Type", "").startswith("image/"):
                    raise OSError(f"not an image: {r.headers.get('Content-Type')}")
                data = r.read()
            img = Image.open(io.BytesIO(data))
            img.load()  # raises on a truncated file
            return np.asarray(img.convert("RGB"))
        except OSError as e:
            print(f"  retry {i + 1}: {e}")
            time.sleep(2 * (i + 1))
    raise SystemExit(f"tile failed after {tries} tries: {bbox}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--like", required=True, help="raster whose EPSG:28992 bounds to cover")
    ap.add_argument("--out", required=True)
    ap.add_argument("--layer", default="2025_ortho25", help="WMS layer (Actueel_ortho25 has gaps here)")
    ap.add_argument("--res", type=float, default=2.0, help="metres per pixel")
    ap.add_argument("--land", help="polygons (EPSG:28992): fetch only the tiles within 300 m of them")
    ap.add_argument("--workers", type=int, default=1, help="tiles fetched at the same time (be kind to the service)")
    a = ap.parse_args(argv)

    with rasterio.open(a.like) as s:
        assert s.crs.to_epsg() == 28992
        left, bottom, right, top = s.bounds
    W, H = math.ceil((right - left) / a.res), math.ceil((top - bottom) / a.res)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    nx, ny = math.ceil(W / TILE_PX), math.ceil(H / TILE_PX)
    tif = out / f"luchtfoto_{a.layer}_{a.res:g}m.tif"
    prog = out / f"_progress_{a.res:g}m.json"

    def geom(i, j):
        c0, r0 = i * TILE_PX, j * TILE_PX
        w, h = min(TILE_PX, W - c0), min(TILE_PX, H - r0)
        x0, y1 = left + c0 * a.res, top - r0 * a.res
        return c0, r0, w, h, (x0, y1 - h * a.res, x0 + w * a.res, y1)

    todo = [(i, j) for j in range(ny) for i in range(nx)]
    if a.land:
        import geopandas as gpd
        import shapely

        land = gpd.read_parquet(a.land)
        assert land.crs.to_epsg() == 28992
        area = land.geometry.union_all().buffer(300)
        shapely.prepare(area)
        todo = [t for t in todo if area.intersects(shapely.box(*geom(*t)[4]))]
    done = set(map(tuple, json.loads(prog.read_text()))) if prog.exists() and tif.exists() else set()
    left_todo = [t for t in todo if t not in done]
    print(f"{W}x{H} px at {a.res} m, layer {a.layer}: {len(todo)} of {nx * ny} tiles wanted, {len(done)} already there",
          flush=True)
    # written tile by tile, so a fine mosaic (gigapixels) never has to fit in memory; r+ continues a stopped run
    kw = dict(driver="GTiff", width=W, height=H, count=3, dtype="uint8", crs="EPSG:28992",
              transform=from_origin(left, top, a.res, a.res), compress="JPEG", jpeg_quality=92, tiled=True,
              blockxsize=512, blockysize=512, photometric="YCBCR", BIGTIFF="IF_SAFER", sparse_ok=True)
    from concurrent.futures import ThreadPoolExecutor

    with (rasterio.open(tif, "r+") if done else rasterio.open(tif, "w", **kw)) as d, \
            ThreadPoolExecutor(max(1, a.workers)) as pool:
        step = max(1, a.workers) * 4
        for k in range(0, len(left_todo), step):
            batch = left_todo[k:k + step]
            tiles = list(pool.map(lambda t: get_tile(a.layer, geom(*t)[4], geom(*t)[2], geom(*t)[3]), batch))
            for t, px in zip(batch, tiles):
                c0, r0, w, h, _ = geom(*t)
                d.write(px.transpose(2, 0, 1), window=Window(c0, r0, w, h))
                done.add(t)
            prog.write_text(json.dumps(sorted(done)))
            print(f"  tile {len(done)}/{len(todo)}", flush=True)
    (out / f"_source_{a.res:g}m.json").write_text(json.dumps({
        "source": "PDOK Luchtfoto RGB (Beeldmateriaal Nederland)", "service": WMS, "layer": a.layer,
        "license": "CC BY 4.0", "res_m": a.res, "bounds_28992": [left, bottom, right, top],
        "tiles_fetched": len(done), "tiles_in_bounds": nx * ny, "land_only": bool(a.land),
        "retrieved_at": datetime.now(UTC).isoformat(), "file": tif.name}, indent=2))
    print(tif, f"{tif.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
