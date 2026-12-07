"""Buildings and waterways of a whole study area as files the preview loads by view.

Millions of buildings do not fit in one page, so they are cut into squares in EPSG:28992 and written one file per
square. The page (served over http, see serve.py) loads the squares in view once the camera is close enough.

    <out>/index.json            what there is: per layer the files, their bounds (EPSG:4326) and counts
    <out>/b_<ix>_<iy>.bin       building parts of one square: the block of build_preview.pack_buildings, gzipped,
                                vertices as uint16 over the square's own bounds (centimetres, not metres)
    <out>/w_<ix>_<iy>.bin       waterway lines of one square, gzipped:
                                u32 n | u16 vertices per line [n] | u16 lon, lat over the bounds [sum]

    python tools/preview/aoi_chunks.py --out chunks --buildings buildings.parquet --waterways waterways.parquet
"""
import argparse
import gzip
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pyproj
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.preview.build_preview import pack_buildings, source_run  # noqa: E402

TO4326 = pyproj.Transformer.from_crs(28992, 4326, always_xy=True)


def bounds4326(minx, miny, maxx, maxy):
    """EPSG:4326 box that holds an EPSG:28992 box (its corners are not enough: the grid is rotated)."""
    xs = np.linspace(minx, maxx, 5)
    ys = np.linspace(miny, maxy, 5)
    lon, lat = TO4326.transform(*np.meshgrid(xs, ys))
    return [float(lon.min()) - 1e-6, float(lat.min()) - 1e-6, float(lon.max()) + 1e-6, float(lat.max()) + 1e-6]


def groups(x, y, size):
    """Indices of the features per square: {(ix, iy): array}."""
    ix, iy = np.floor(x / size).astype("int64"), np.floor(y / size).astype("int64")
    order = np.lexsort((iy, ix))
    key = ix[order] * 100000 + iy[order]
    cut = np.flatnonzero(np.diff(key)) + 1
    return {(int(ix[g[0]]), int(iy[g[0]])): g for g in np.split(order, cut)}


def write_buildings(path, out, size_m, min_m2):
    bd = gpd.read_parquet(path, columns=["height_m", "geometry"])
    assert bd.crs.to_epsg() == 28992
    total = len(bd)
    bd = bd[(bd.area >= min_m2) & bd.height_m.notna() & (bd.height_m > 0)].explode(index_parts=False)
    geoms = shapely.simplify(bd.geometry.values, 0.3)
    keep = ~shapely.is_empty(geoms) & (shapely.get_type_id(geoms) == 3)
    geoms, heights = geoms[keep], bd.height_m.values[keep]
    del bd
    print(f"buildings: {total} in the table, {len(geoms)} parts to draw (>= {min_m2:g} m2, with a height)", flush=True)
    b = shapely.bounds(geoms)
    files, parts = [], 0
    for (ix, iy), g in sorted(groups((b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2, size_m).items()):
        gg = geoms[g]
        box = bounds4326(b[g, 0].min(), b[g, 1].min(), b[g, 2].max(), b[g, 3].max())
        try:
            blob, n, _ = pack_buildings(gg, shapely.constrained_delaunay_triangles(gg), heights[g], "EPSG:28992", box)
        except ValueError:                       # no part of this square could be packed
            continue
        if not n:
            continue
        name = f"b_{ix}_{iy}.bin"
        (out / name).write_bytes(gzip.compress(blob, 6))
        files.append({"f": name, "b": [round(v, 6) for v in box], "n": n})
        parts += n
    print(f"buildings: {parts} parts in {len(files)} files", flush=True)
    return {"files": files, "n": parts, "total": total, "run_id": source_run(path), "square_m": size_m}


def write_waterways(path, out, size_m):
    ww = gpd.read_parquet(path, columns=["geometry"])
    assert ww.crs.to_epsg() == 28992
    geoms = shapely.simplify(ww.geometry.values, 1.5)
    geoms = shapely.get_parts(geoms)                                   # MultiLineString -> its lines
    geoms = geoms[(shapely.get_type_id(geoms) == 1) & ~shapely.is_empty(geoms)]
    npts = shapely.get_num_points(geoms)
    geoms, npts = geoms[(npts >= 2) & (npts <= 65535)], npts[(npts >= 2) & (npts <= 65535)]
    c = shapely.centroid(geoms)
    b = shapely.bounds(geoms)
    files, lines, km = [], 0, float(shapely.length(geoms).sum()) / 1000
    for (ix, iy), g in sorted(groups(shapely.get_x(c), shapely.get_y(c), size_m).items()):
        box = bounds4326(b[g, 0].min(), b[g, 1].min(), b[g, 2].max(), b[g, 3].max())
        xy = shapely.get_coordinates(geoms[g])
        lon, lat = TO4326.transform(xy[:, 0], xy[:, 1])
        q = np.c_[np.clip(np.round((lon - box[0]) / (box[2] - box[0]) * 65535), 0, 65535),
                  np.clip(np.round((box[3] - lat) / (box[3] - box[1]) * 65535), 0, 65535)].astype("<u2")
        blob = b"".join([np.asarray([len(g)], "<u4").tobytes(), npts[g].astype("<u2").tobytes(), q.tobytes()])
        name = f"w_{ix}_{iy}.bin"
        (out / name).write_bytes(gzip.compress(blob, 6))
        files.append({"f": name, "b": [round(v, 6) for v in box], "n": int(len(g))})
        lines += len(g)
    print(f"waterways: {lines} lines, {km:.0f} km in {len(files)} files", flush=True)
    return {"files": files, "n": lines, "km": round(km), "run_id": source_run(path), "square_m": size_m}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--buildings", help="silver/vector/buildings parquet (EPSG:28992, height_m)")
    ap.add_argument("--waterways", help="silver/water/waterways parquet (EPSG:28992 lines)")
    ap.add_argument("--min-building-m2", type=float, default=30.0)
    ap.add_argument("--building-square-m", type=float, default=4000.0)
    ap.add_argument("--waterway-square-m", type=float, default=8000.0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    idx_path = out / "index.json"
    index = json.loads(idx_path.read_text()) if idx_path.exists() else {}
    if a.waterways:
        index["waterways"] = write_waterways(a.waterways, out, a.waterway_square_m)
        idx_path.write_text(json.dumps(index, separators=(",", ":")), encoding="utf-8")
    if a.buildings:
        index["buildings"] = write_buildings(a.buildings, out, a.building_square_m, a.min_building_m2)
        idx_path.write_text(json.dumps(index, separators=(",", ":")), encoding="utf-8")
    size = sum(f.stat().st_size for f in out.iterdir()) / 1e6
    print(f"{idx_path}: {', '.join(f'{k} {len(v['files'])} files' for k, v in index.items())}; {size:.0f} MB in all")


if __name__ == "__main__":
    main()
