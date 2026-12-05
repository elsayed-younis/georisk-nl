"""Build terrain_rgb.pmtiles (Mapbox Terrain-RGB, zoom 7-12) from the prod dtm product.

Local only: no network, no upload.
Default output: data/m2/work/prod_products/terrain_rgb/{terrain_rgb.pmtiles, qa_report.json}
NoData is written as 0 m because Terrain-RGB has no NoData value (display only).
"""
import argparse
import hashlib
import io
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import WORK  # noqa: E402

DEFAULT_SRC = WORK / "prod_products" / "dtm" / "dtm.tif"
DEFAULT_OUT = WORK / "prod_products" / "terrain_rgb"
MAX_Z, MIN_Z, SIZE = 13, 8, 256
HALF = math.pi * 6378137.0


def encode(h):
    """Mapbox Terrain-RGB: height = -10000 + (R*65536 + G*256 + B) * 0.1"""
    v = np.rint((np.nan_to_num(h.astype("float64"), nan=0.0) + 10000.0) * 10.0).astype("uint32")
    return np.dstack([(v >> 16) & 255, (v >> 8) & 255, v & 255]).astype("uint8")


def decode(rgb):
    r, g, b = (rgb[..., i].astype("float64") for i in range(3))
    return -10000.0 + (r * 65536 + g * 256 + b) * 0.1


def png(h):
    buf = io.BytesIO()
    Image.fromarray(encode(h), "RGB").save(buf, "PNG", optimize=True)
    return buf.getvalue()


def parent(children):
    """children: {(dx, dy): 256x256 array}. 2x2 mean that ignores NaN."""
    big = np.full((SIZE * 2, SIZE * 2), np.nan, "float32")
    for (dx, dy), a in children.items():
        big[dy * SIZE:(dy + 1) * SIZE, dx * SIZE:(dx + 1) * SIZE] = a
    blocks = big.reshape(SIZE, 2, SIZE, 2)
    ok = np.isfinite(blocks)
    n = ok.sum(axis=(1, 3))
    total = np.where(ok, blocks, 0).sum(axis=(1, 3))
    return np.where(n > 0, total / np.maximum(n, 1), np.nan).astype("float32")


def build_terrain_rgb(src_path=DEFAULT_SRC, out_dir=DEFAULT_OUT, min_z=MIN_Z, max_z=MAX_Z):
    import rasterio
    from pmtiles.reader import MmapSource, Reader
    from pmtiles.tile import Compression, TileType, zxy_to_tileid
    from pmtiles.writer import Writer
    from rasterio.transform import from_bounds
    from rasterio.warp import Resampling, reproject, transform_bounds

    src_path, out_dir = Path(src_path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    levels = {}
    with rasterio.open(src_path) as src:
        west, south, east, north = transform_bounds(src.crs, "EPSG:4326", *src.bounds, densify_pts=21)
        mx0, my0, mx1, my1 = transform_bounds(src.crs, "EPSG:3857", *src.bounds, densify_pts=21)
        span = 2 * HALF / 2 ** max_z
        xs = range(int((mx0 + HALF) // span), int((mx1 + HALF) // span) + 1)
        ys = range(int((HALF - my1) // span), int((HALF - my0) // span) + 1)
        total, done, top = len(xs) * len(ys), 0, {}
        for x in xs:
            for y in ys:
                bounds = (-HALF + x * span, HALF - (y + 1) * span, -HALF + (x + 1) * span, HALF - y * span)
                a = np.full((SIZE, SIZE), np.nan, "float32")
                reproject(rasterio.band(src, 1), a, dst_transform=from_bounds(*bounds, SIZE, SIZE),
                          dst_crs="EPSG:3857", src_nodata=src.nodata, dst_nodata=np.nan,
                          resampling=Resampling.average)
                if np.isfinite(a).any():
                    top[(x, y)] = a
                done += 1
                if done % 50 == 0 or done == total:
                    print(f"  zoom {max_z}: {done}/{total}", flush=True)
    levels[max_z] = top

    for z in range(max_z - 1, min_z - 1, -1):
        groups = {}
        for (x, y), a in levels[z + 1].items():
            groups.setdefault((x // 2, y // 2), {})[(x % 2, y % 2)] = a
        levels[z] = {k: parent(v) for k, v in groups.items()}

    path = out_dir / "terrain_rgb.pmtiles"
    tiles = sorted((zxy_to_tileid(z, x, y), a) for z, d in levels.items() for (x, y), a in d.items())
    with open(path, "wb") as f:
        writer = Writer(f)
        for tile_id, a in tiles:
            writer.write_tile(tile_id, png(a))
        e7 = lambda v: int(round(v * 1e7))
        writer.finalize(
            {"tile_type": TileType.PNG, "tile_compression": Compression.NONE,
             "min_zoom": min_z, "max_zoom": max_z,
             "min_lon_e7": e7(west), "min_lat_e7": e7(south), "max_lon_e7": e7(east), "max_lat_e7": e7(north),
             "center_zoom": min(max_z, max(min_z, 9)),
             "center_lon_e7": e7((west + east) / 2), "center_lat_e7": e7((south + north) / 2)},
            {"name": "terrain_rgb", "encoding": "mapbox", "attribution": "AHN via PDOK",
             "description": "AHN DTM, randstad_land + 500 m. NoData written as 0 m."})

    key = max(levels[max_z], key=lambda k: np.isfinite(levels[max_z][k]).sum())
    want = levels[max_z][key]
    with open(path, "rb") as f:
        data = Reader(MmapSource(f)).get(max_z, *key)
        got = decode(np.array(Image.open(io.BytesIO(data)).convert("RGB")))
    err = float(np.nanmax(np.abs(got - want)))

    report = {
        "product": "terrain_rgb",
        "encoding": "mapbox terrain-rgb",
        "zoom": [min_z, max_z],
        "approx_ground_resolution_m_at_max_zoom": round(2 * HALF / 2 ** max_z / SIZE * math.cos(math.radians(52.2)), 1),
        "tiles": len(tiles),
        "size_mb": round(path.stat().st_size / 1e6, 1),
        "bounds_4326": [round(v, 5) for v in (west, south, east, north)],
        "readback_max_error_m": round(err, 3),
        "checksum_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "notes": ["NoData (water gaps and outside the AOI) written as 0 m: display only, not for analysis"],
    }
    (out_dir / "qa_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--min-z", type=int, default=MIN_Z)
    ap.add_argument("--max-z", type=int, default=MAX_Z)
    a = ap.parse_args()
    rep = build_terrain_rgb(a.src, a.out_dir, a.min_z, a.max_z)
    print(json.dumps(rep, indent=2))


if __name__ == "__main__":
    main()
