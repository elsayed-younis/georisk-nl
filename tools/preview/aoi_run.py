"""Inputs for a preview of a whole study area, made from published gold tables only.

build_preview.py reads a run folder of run_terrain_flow (5 m DTM, flow paths, terrain columns). For the full Randstad
there is no flow-path product and the 5 m DTM is 1.6 GB, so this script writes a run folder with the same files from
`gold/master/master_table` and `gold/master/h3_cells`:

    dtm_cells.tif             a coarse DTM: every pixel takes the dem_mean_m of the res 9 cell it falls in
    dtm_real.tif              with --dtm: the published 5 m DTM averaged to 25 m over the same extent
    terrain_columns.parquet   the terrain columns of the master table, as they are
    flow_paths.parquet        the cell-to-cell drainage network: cells joined along downstream_h3_id, kept where at
    outlets.parquet           least --threshold-km2 of cells drain through, cut into reaches between confluences
    qa_report.json, product_flow_paths.json

The network is NOT gold/hydro/flow_paths (that is routed on the 5 m DTM with waterways burned in, and exists for the
Golden Tile only). It shows which cell drains to which, at ~350 m steps, and ends where a cell has no lower neighbour.
product_flow_paths.json says so in `flow_kind` / `flow_note`, and the page shows that note.

    python tools/preview/aoi_run.py --master master_table.parquet --cells h3_cells.parquet --out run_dir \
        --master-run-id <run_id> [--threshold-km2 1.0] [--pixel-m 150]
"""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import pyproj
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import LineString, Point

NODATA = -9999.0
NOTE = ("Cell-to-cell drainage from master_table.downstream_h3_id (each res 9 cell drains to its lowest neighbour). "
        "Lines join cell centres, about 350 m apart, and end where a cell has no lower neighbour. This is not the "
        "5 m stream network of gold/hydro/flow_paths, which exists for the Golden Tile only.")


def coarse_dtm(cells: gpd.GeoDataFrame, z: dict, pixel_m: float, path: Path) -> None:
    """Every pixel centre takes the dem_mean_m of the res 9 cell it falls in (NoData outside the cells)."""
    minx, miny, maxx, maxy = cells.total_bounds
    left, top = np.floor(minx / pixel_m) * pixel_m, np.ceil(maxy / pixel_m) * pixel_m
    w, h = int(np.ceil((maxx - left) / pixel_m)), int(np.ceil((top - miny) / pixel_m))
    xs, ys = left + (np.arange(w) + 0.5) * pixel_m, top - (np.arange(h) + 0.5) * pixel_m
    X, Y = np.meshgrid(xs, ys)
    lon, lat = pyproj.Transformer.from_crs(28992, 4326, always_xy=True).transform(X.ravel(), Y.ravel())
    out = np.full(w * h, NODATA, dtype="float32")
    for i, (a, b) in enumerate(zip(lat.tolist(), lon.tolist())):
        v = z.get(h3.latlng_to_cell(a, b, 9))
        if v is not None:
            out[i] = v
    with rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=1, dtype="float32", crs="EPSG:28992",
                       nodata=NODATA, transform=from_origin(left, top, pixel_m, pixel_m), compress="deflate") as dst:
        dst.write(out.reshape(h, w), 1)
    print(f"dtm_cells.tif: {w} x {h} px at {pixel_m:g} m, {100 * float((out != NODATA).mean()):.1f} % inside the cells")


def real_dtm(dtm_path: str, cells_tif: Path, cells: gpd.GeoDataFrame, z: dict, pixel_m: float, path: Path) -> None:
    """The published 5 m DTM averaged to `pixel_m` over the same extent as the cell grid.

    Where the DTM has no data inside the cells (open water, a few gaps) the cell's dem_mean_m is used, so the surface
    has no holes there. Outside the cells it stays NoData (sea, outside the study area). The cells are drawn from
    their polygons at `pixel_m`, so the edge of the study area follows the hexagons and not the coarse cell grid."""
    from rasterio.features import rasterize
    from rasterio.warp import Resampling, reproject

    with rasterio.open(cells_tif) as c:
        left, bottom, right, top = c.bounds
    w, h = int(round((right - left) / pixel_m)), int(round((top - bottom) / pixel_m))
    tr = from_origin(left, top, pixel_m, pixel_m)
    out = np.full((h, w), NODATA, dtype="float32")
    with rasterio.open(dtm_path) as src:
        assert src.crs.to_epsg() == 28992
        reproject(rasterio.band(src, 1), out, dst_transform=tr, dst_crs="EPSG:28992", dst_nodata=NODATA,
                  resampling=Resampling.average)
    cell = rasterize(((g, z[c]) for c, g in zip(cells.h3_id, cells.geometry) if c in z), out_shape=(h, w),
                     transform=tr, fill=NODATA, dtype="float32")
    gap = (out == NODATA) | ~np.isfinite(out)
    out = np.where(cell == NODATA, NODATA, np.where(gap, cell, out)).astype("float32")
    with rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=1, dtype="float32", crs="EPSG:28992",
                       nodata=NODATA, transform=tr, compress="deflate") as dst:
        dst.write(out, 1)
    print(f"{path.name}: {w} x {h} px at {pixel_m:g} m from the 5 m DTM; "
          f"{100 * float((gap & (cell != NODATA)).sum()) / max(int((cell != NODATA).sum()), 1):.1f} % of the land filled from cell means")


def cell_network(m: pd.DataFrame, xy: dict, area: dict, threshold_km2: float):
    """Reaches between confluences of the downstream_h3_id graph, where at least threshold_km2 of cells drain through."""
    ds = {h: d for h, d in zip(m.h3_id, m.downstream_h3_id) if isinstance(d, str)}
    zmin = dict(zip(m.h3_id, m.dem_min_m.astype("float64")))
    acc = {h: area[h] for h in m.h3_id}
    # downstream_h3_id is strictly lower in dem_min_m, so highest-first is a topological order
    for h in sorted(ds, key=lambda c: -zmin[c]):
        acc[ds[h]] += acc[h]
    stream = {h for h, a in acc.items() if a >= threshold_km2 * 1e6}
    ups = defaultdict(list)
    for h in stream:
        if h in ds:                                   # the downstream cell drains more, so it is a stream cell too
            ups[ds[h]].append(h)
    starts = [h for h in stream if len(ups[h]) != 1 and h in ds]      # a source, or a confluence with a way down
    seg_of_start, segs = {}, []
    for sid, s in enumerate(sorted(starts), 1):
        chain, c = [s], ds[s]
        while True:
            chain.append(c)
            if len(ups[c]) != 1 or c not in ds:      # the next confluence, or a cell with no lower neighbour
                break
            c = ds[c]
        seg_of_start[s] = sid
        segs.append({"segment_id": sid, "cells": chain})
    for s in segs:
        end = s["cells"][-1]
        s["downstream_segment_id"] = seg_of_start.get(end)          # None: the end cell is a terminal
    by_id = {s["segment_id"]: s for s in segs}
    into = defaultdict(list)
    for s in segs:
        if s["downstream_segment_id"] is not None:
            into[s["downstream_segment_id"]].append(s["segment_id"])
    order = {}

    def strahler(sid):                                 # iterative: chains can be long
        stack = [sid]
        while stack:
            t = stack[-1]
            todo = [u for u in into[t] if u not in order]
            if todo:
                stack.extend(todo)
                continue
            o = sorted((order[u] for u in into[t]), reverse=True)
            order[t] = 1 if not o else o[0] + 1 if len(o) > 1 and o[1] == o[0] else o[0]
            stack.pop()
    for s in segs:
        if s["segment_id"] not in order:
            strahler(s["segment_id"])
    outlet = {}
    for s in segs:
        t = s
        while t["downstream_segment_id"] is not None:
            t = by_id[t["downstream_segment_id"]]
        outlet[s["segment_id"]] = t["segment_id"]
    rows = []
    for s in segs:
        c = s["cells"]
        g = LineString([xy[h] for h in c])
        rows.append({"segment_id": s["segment_id"], "downstream_segment_id": s["downstream_segment_id"],
                     "strahler_order": order[s["segment_id"]], "flow_acc_m2": float(acc[c[-1]]),
                     "length_m": float(g.length), "outlet_id": outlet[s["segment_id"]],
                     "z_start_m": float(zmin[c[0]]), "z_end_m": float(zmin[c[-1]]), "geometry": g})
    fp = gpd.GeoDataFrame(rows, geometry="geometry", crs=28992)
    fp["downstream_segment_id"] = fp["downstream_segment_id"].astype("Int64")
    fp["strahler_order"] = fp["strahler_order"].astype("int16")
    term = fp[fp.downstream_segment_id.isna()]
    outlets = gpd.GeoDataFrame({"outlet_id": term.segment_id.to_numpy(), "flow_acc_m2": term.flow_acc_m2.to_numpy(),
                                "strahler_order": term.strahler_order.to_numpy()},
                               geometry=[Point(g.coords[-1]) for g in term.geometry], crs=28992)
    return fp, outlets, len(stream)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--master", required=True, help="gold/master/master_table parquet")
    ap.add_argument("--cells", required=True, help="gold/master/h3_cells parquet (EPSG:28992)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--master-run-id", default="unknown")
    ap.add_argument("--threshold-km2", type=float, default=1.0, help="draw a cell link where at least this drains through")
    ap.add_argument("--pixel-m", type=float, default=150.0, help="pixel of the coarse DTM")
    ap.add_argument("--dtm", help="silver/rasters/dtm (5 m): also write dtm_real.tif, the real terrain at --dtm-pixel-m")
    ap.add_argument("--dtm-pixel-m", type=float, default=25.0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cols = ["h3_id", "dem_mean_m", "dem_min_m", "downstream_h3_id", "valid_pixel_frac_dem"]
    m = pd.read_parquet(a.master, columns=cols)
    cells = gpd.read_parquet(a.cells)
    assert cells.crs.to_epsg() == 28992 and set(cells.h3_id) == set(m.h3_id), "cells and master table do not match"
    cen = cells.geometry.centroid
    xy = {h: (x, y) for h, x, y in zip(cells.h3_id, cen.x, cen.y)}
    area = dict(zip(cells.h3_id, cells.area_m2.astype("float64")))

    m.to_parquet(out / "terrain_columns.parquet", index=False)
    z = {h: float(v) for h, v in zip(m.h3_id, m.dem_mean_m) if pd.notna(v)}
    coarse_dtm(cells, z, a.pixel_m, out / "dtm_cells.tif")
    if a.dtm:
        real_dtm(a.dtm, out / "dtm_cells.tif", cells, z, a.dtm_pixel_m, out / "dtm_real.tif")
    fp, outlets, n_stream = cell_network(m, xy, area, a.threshold_km2)
    fp.to_parquet(out / "flow_paths.parquet", index=False)
    outlets.to_parquet(out / "outlets.parquet", index=False)

    # the same checks as the 5 m product: no cycle (ids only go down a strictly lower chain), no uphill reach, reaches joined
    ends = {s: g.coords[-1] for s, g in zip(fp.segment_id, fp.geometry)}
    starts = {s: g.coords[0] for s, g in zip(fp.segment_id, fp.geometry)}
    joined = all(ends[s] == starts[int(d)] for s, d in zip(fp.segment_id, fp.downstream_segment_id) if pd.notna(d))
    uphill = int((fp.z_end_m > fp.z_start_m).sum())
    assert joined and uphill == 0 and fp.segment_id.is_unique, (joined, uphill)
    src = {"master_table": a.master_run_id}
    qa = {"created_at": datetime.now(timezone.utc).isoformat(), "source_run_ids": src,
          "terrain": {"status": "PASS", "rows": int(len(m)), "dem_null_pct": round(100 * float(m.dem_mean_m.isna().mean()), 3),
                      "downstream_sink_pct": round(100 * float((m.downstream_h3_id.isna() & m.dem_min_m.notna()).mean()), 3)},
          "flow_paths": {"status": "PASS", "segments": int(len(fp)), "outlets": int(len(outlets)), "uphill_segments": uphill,
                         "connected_head_to_tail": bool(joined), "stream_cells": int(n_stream),
                         "total_length_km": round(float(fp.length_m.sum()) / 1000, 2),
                         "max_strahler": int(fp.strahler_order.max()), "params": {"threshold_km2": a.threshold_km2}}}
    (out / "qa_report.json").write_text(json.dumps(qa, indent=2), encoding="utf-8")
    (out / "product_flow_paths.json").write_text(json.dumps(
        {"dataset_id": "preview only: cell-to-cell drainage from gold/master/master_table", "source_id": src,
         "flow_kind": "cells", "flow_note": NOTE, "params": {"threshold_km2": a.threshold_km2},
         "terrain_note": f"AHN DTM at {a.dtm_pixel_m:g} m" if a.dtm else "terrain from cell means"}, indent=2), encoding="utf-8")
    print(json.dumps(qa["flow_paths"]))


if __name__ == "__main__":
    main()
