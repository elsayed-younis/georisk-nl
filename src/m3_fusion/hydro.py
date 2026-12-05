"""Water flow paths toward the outlet ("every drop has a journey").

Pipeline (EPSG:28992, 5 m DTM):
    1. fill DTM nodata holes (buildings, water surfaces) by interpolation
    2. stream burning: lower the DTM along M1 waterways / waterbodies (NL polders: water
       follows ditches and canals, not the bare terrain)
    3. pysheds D8: fill pits -> fill depressions -> flow direction; remaining flats drained by
       breadth-first search toward the nearest outflow; then accumulation
    4. stream cells = contributing area >= threshold
    5. vectorise into segments between confluences, digitised in flow direction
       (first vertex = upstream, last vertex = downstream), with Strahler order and outlet id

Screening only: D8 on a conditioned DTM. It ignores pumping stations, weirs and sewers, so in
polders the paths show where water would go by gravity, not where the water board moves it.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio import features
from rasterio.fill import fillnodata
from rasterio.transform import Affine
from shapely.geometry import LineString, Point

NODATA = -9999.0
CRS = "EPSG:28992"

# pysheds default dirmap: N, NE, E, SE, S, SW, W, NW
DIRMAP = (64, 128, 1, 2, 4, 8, 16, 32)
_OFFSETS = {64: (-1, 0), 128: (-1, 1), 1: (0, 1), 2: (1, 1), 4: (1, 0), 8: (1, -1), 16: (0, -1), 32: (-1, -1)}


@dataclass
class HydroParams:
    threshold_km2: float = 0.5          # contributing area that makes a cell a stream
    burn_depth_m: float = 2.0           # how far waterways are lowered into the DTM
    fill_max_search_px: int = 200       # nodata interpolation search distance (5 m px -> 1 km)
    simplify_tolerance_m: float = 2.5   # light simplification, keeps direction

    def as_dict(self) -> dict:
        return dict(self.__dict__)


# --------------------------------------------------------------------------------------
# 1–2. Conditioning
# --------------------------------------------------------------------------------------
def fill_holes(dem: np.ndarray, nodata: float = NODATA, max_search_px: int = 200) -> np.ndarray:
    """Interpolate nodata holes. Pixels still empty afterwards stay nodata."""
    dem = np.asarray(dem, dtype="float32").copy()
    mask = (np.isfinite(dem) & (dem != nodata)).astype("uint8")
    if mask.all():
        return dem
    out = fillnodata(dem, mask=mask, max_search_distance=max_search_px, smoothing_iterations=0)
    out[~np.isfinite(out)] = nodata
    return out


def burn_waterways(
    dem: np.ndarray,
    transform: Affine,
    waterways: gpd.GeoDataFrame | None,
    waterbodies: gpd.GeoDataFrame | None = None,
    depth_m: float = 2.0,
    nodata: float = NODATA,
) -> tuple[np.ndarray, int]:
    """Lower the DTM by ``depth_m`` along waterways (all_touched, so lines stay connected)."""
    dem = dem.copy()
    burn = np.zeros(dem.shape, dtype=bool)
    for gdf, touched in ((waterways, True), (waterbodies, False)):
        if gdf is None or gdf.empty:
            continue
        gdf = gdf.to_crs(CRS) if gdf.crs is not None and gdf.crs.to_epsg() != 28992 else gdf
        geoms = [g for g in gdf.geometry if g is not None and not g.is_empty]
        if not geoms:
            continue
        burn |= features.rasterize(
            ((g, 1) for g in geoms), out_shape=dem.shape, transform=transform,
            fill=0, all_touched=touched, dtype="uint8",
        ).astype(bool)
    burn &= dem != nodata
    dem[burn] -= depth_m
    return dem, int(burn.sum())


# --------------------------------------------------------------------------------------
# 3. Routing (pysheds, same library M2 used for flow_acc)
# --------------------------------------------------------------------------------------
def route(dem: np.ndarray, transform: Affine, nodata: float = NODATA):
    """Return (conditioned_dem, fdir, acc_cells) as numpy arrays."""
    from pysheds.grid import Grid

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "dem.tif"
        prof = {"driver": "GTiff", "dtype": "float32", "count": 1, "crs": CRS, "transform": transform,
                "width": dem.shape[1], "height": dem.shape[0], "nodata": nodata}
        with rasterio.open(p, "w", **prof) as dst:
            dst.write(dem.astype("float32"), 1)
        grid = Grid.from_raster(str(p))
        r = grid.read_raster(str(p))
    r = grid.fill_pits(r)
    r = grid.fill_depressions(r)
    # Flats (filled polders/ditch networks) are drained by our own BFS below, on the filled DEM.
    # pysheds' resolve_flats leaves interior pits on very large Dutch flats (seen on the golden
    # tile), which made streams stop in the middle of a polder.
    fdir = grid.flowdir(r, dirmap=DIRMAP)
    z = np.asarray(r, dtype="float64")
    # On dead-flat cells pysheds may point two cells at each other (seen on the golden tile).
    # Keep only links that go strictly downhill; every other cell is re-drained below.
    raw = np.asarray(fdir).copy()
    raw[~_strictly_downhill(raw, z)] = -2
    fixed, n_fixed = drain_unresolved_flats(raw, z)
    from pysheds.sview import Raster

    fdir = Raster(fixed.astype(np.asarray(fdir).dtype), viewfinder=fdir.viewfinder)
    acc = grid.accumulation(fdir, dirmap=DIRMAP)
    route.last_flats_drained = n_fixed
    return np.asarray(r, dtype="float32"), np.asarray(fdir), np.asarray(acc, dtype="float64")


def _strictly_downhill(fdir: np.ndarray, z: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    """True where the D8 link points to a strictly lower cell, or out of the raster."""
    h, w = fdir.shape
    ok = np.zeros(fdir.shape, dtype=bool)
    rows, cols = np.indices((h, w))
    for code, (dr, dc) in _OFFSETS.items():
        m = fdir == code
        nr, nc = rows[m] + dr, cols[m] + dc
        inside = (nr >= 0) & (nr < h) & (nc >= 0) & (nc < w)
        res = np.ones(nr.shape, dtype=bool)  # pointing out of the raster = outlet
        res[inside] = z[nr[inside], nc[inside]] < z[rows[m][inside], cols[m][inside]] - eps
        ok[m] = res
    return ok


def drain_unresolved_flats(fdir: np.ndarray, z: np.ndarray, tol: float = 1e-4) -> tuple[np.ndarray, int]:
    """Give a direction to cells without a usable one (codes <= 0: big flats / pits).

    Priority-flood order: draining cells are expanded lowest first (FIFO within one elevation),
    and each unresolved cell points to the already-draining neighbour that reached it, which is
    never higher. So a flat drains toward its lowest outflow (e.g. the canal, not an arbitrary
    raster edge), along the shortest route. Every new link goes to a cell resolved earlier, so
    no cycles can appear. Raster-edge cells act as outlets.
    """
    import heapq

    fdir = fdir.copy()
    h, w = fdir.shape
    bad = fdir <= 0
    edge = np.zeros_like(bad)
    edge[0, :] = edge[-1, :] = edge[:, 0] = edge[:, -1] = True
    bad &= ~edge
    if not bad.any():
        return fdir, 0
    code_of = {off: code for code, off in _OFFSETS.items()}
    pad = np.pad(bad, 1)
    near_bad = np.zeros_like(bad)
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr or dc:
                near_bad |= pad[1 + dr : 1 + dr + h, 1 + dc : 1 + dc + w]
    seeds = np.argwhere(~bad & near_bad)
    # tie-break at equal elevation: a real spill path (cell with a downhill link) beats a
    # raster-edge cell without one, so flats drain to their true outflow, not to the tile edge
    edge_only = (fdir[seeds[:, 0], seeds[:, 1]] <= 0).astype(int)
    heap = [(float(z[r, c]), int(f), i, int(r), int(c)) for i, ((r, c), f) in enumerate(zip(seeds, edge_only))]
    heapq.heapify(heap)
    counter = len(heap)
    offsets = list(_OFFSETS.values())
    n = 0
    while heap:
        zr, flag, _, r, c = heapq.heappop(heap)
        for dr, dc in offsets:
            nr, nc = r + dr, c + dc
            if 0 <= nr < h and 0 <= nc < w and bad[nr, nc] and zr <= z[nr, nc] + tol:
                fdir[nr, nc] = code_of[(-dr, -dc)]
                bad[nr, nc] = False
                n += 1
                heapq.heappush(heap, (max(zr, float(z[nr, nc])), flag, counter, nr, nc))
                counter += 1
    return fdir, n


# --------------------------------------------------------------------------------------
# 4–5. Streams -> directed segments
# --------------------------------------------------------------------------------------
def _downstream_index(fdir: np.ndarray) -> np.ndarray:
    h, w = fdir.shape
    rows, cols = np.indices((h, w))
    nr = np.full((h, w), -1)
    nc = np.full((h, w), -1)
    for code, (dr, dc) in _OFFSETS.items():
        m = fdir == code
        nr[m] = rows[m] + dr
        nc[m] = cols[m] + dc
    inside = (nr >= 0) & (nr < h) & (nc >= 0) & (nc < w)
    return np.where(inside, nr * w + nc, -1).ravel()


def extract_segments(
    fdir: np.ndarray,
    acc_cells: np.ndarray,
    cond_dem: np.ndarray,
    transform: Affine,
    params: HydroParams,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Vectorise the stream network. Returns (flow_paths, outlets)."""
    px_area = abs(transform.a * transform.e)
    thr_cells = params.threshold_km2 * 1e6 / px_area
    h, w = fdir.shape
    stream = (acc_cells >= thr_cells).ravel()
    down = _downstream_index(fdir)
    down = np.where(stream & (down >= 0), down, -1)
    down = np.where((down >= 0) & stream[np.clip(down, 0, None)], down, -1)

    idx = np.flatnonzero(stream)
    indeg = np.bincount(down[down >= 0], minlength=h * w)
    heads = idx[indeg[idx] != 1]
    acc = acc_cells.ravel()
    z = cond_dem.ravel()

    head_to_seg = {int(hd): i for i, hd in enumerate(sorted(heads))}
    recs = []
    for hd, sid in head_to_seg.items():
        path = [hd]
        nxt = down[hd]
        while nxt >= 0 and indeg[nxt] == 1:
            path.append(int(nxt))
            nxt = down[nxt]
        down_seg = head_to_seg.get(int(nxt)) if nxt >= 0 else None
        verts = path + ([int(nxt)] if down_seg is not None else [])
        recs.append((sid, verts, down_seg))

    # a confluence pixel sitting on the raster edge gives a 1-vertex "segment": drop it and
    # make the segments flowing into it terminal (their last vertex is that edge pixel)
    single = {sid for sid, verts, _ in recs if len(verts) < 2}
    recs = [(sid, verts, None if ds in single else ds) for sid, verts, ds in recs if sid not in single]

    # coordinates (pixel centres), Strahler order, outlet id
    seg_down = {sid: ds for sid, _, ds in recs}
    upstream: dict[int, list[int]] = {}
    for sid, ds in seg_down.items():
        if ds is not None:
            upstream.setdefault(ds, []).append(sid)
    order: dict[int, int] = {}
    for sid, verts, _ in sorted(recs, key=lambda r: acc[r[1][0]]):  # acc grows downstream
        ups = [order[u] for u in upstream.get(sid, [])]
        if not ups:
            order[sid] = 1
        else:
            m = max(ups)
            order[sid] = m + 1 if ups.count(m) >= 2 else m
    outlet: dict[int, int] = {}
    for sid in seg_down:
        chain = []
        s = sid
        while s is not None and s not in outlet:
            chain.append(s)
            s = seg_down[s]
        o = outlet[s] if s is not None else chain[-1]
        for c in chain:
            outlet[c] = o

    rows_, cols_ = np.divmod(np.arange(h * w), w)
    geoms, data = [], []
    for sid, verts, ds in recs:
        v = np.asarray(verts)
        xs = transform.c + (cols_[v] + 0.5) * transform.a
        ys = transform.f + (rows_[v] + 0.5) * transform.e
        line = LineString(np.column_stack([xs, ys]))
        if params.simplify_tolerance_m > 0:
            line = line.simplify(params.simplify_tolerance_m, preserve_topology=False)
        geoms.append(line)
        data.append(
            {
                "segment_id": sid,
                "downstream_segment_id": ds,
                "strahler_order": order[sid],
                "flow_acc_m2": float(acc[v[-1]] * px_area),
                "length_m": float(line.length),
                "outlet_id": outlet[sid],
                "z_start_m": float(z[v[0]]),
                "z_end_m": float(z[v[-1]]),
            }
        )
    fp = gpd.GeoDataFrame(data, geometry=geoms, crs=CRS)
    if not fp.empty:
        fp["downstream_segment_id"] = fp["downstream_segment_id"].astype("Int64")
        fp = fp.astype({"segment_id": "int64", "strahler_order": "int16", "outlet_id": "int64"})

    term = fp[fp["downstream_segment_id"].isna()] if not fp.empty else fp
    outlets = gpd.GeoDataFrame(
        {
            "outlet_id": term["outlet_id"].to_numpy() if not fp.empty else [],
            "flow_acc_m2": term["flow_acc_m2"].to_numpy() if not fp.empty else [],
            "strahler_order": term["strahler_order"].to_numpy() if not fp.empty else [],
        },
        geometry=[Point(g.coords[-1]) for g in term.geometry] if not fp.empty else [],
        crs=CRS,
    )
    return fp, outlets


def build_flow_paths(
    dem: np.ndarray,
    transform: Affine,
    waterways: gpd.GeoDataFrame | None = None,
    waterbodies: gpd.GeoDataFrame | None = None,
    params: HydroParams | None = None,
    nodata: float = NODATA,
) -> dict:
    """Full pipeline. Returns dict with flow_paths, outlets, conditioned dem, acc and stats."""
    params = params or HydroParams()
    filled = fill_holes(dem, nodata=nodata, max_search_px=params.fill_max_search_px)
    burned, n_burned = burn_waterways(filled, transform, waterways, waterbodies,
                                      depth_m=params.burn_depth_m, nodata=nodata)
    cond, fdir, acc = route(burned, transform, nodata=nodata)
    flats_drained = getattr(route, "last_flats_drained", 0)
    fp, outlets = extract_segments(fdir, acc, cond, transform, params)
    h, w = dem.shape
    bounds = (transform.c, transform.f + h * transform.e, transform.c + w * transform.a, transform.f)
    return {
        "flow_paths": fp,
        "outlets": outlets,
        "conditioned_dem": cond,
        "raster_bounds": bounds,
        "acc_cells": acc,
        "stats": {
            "burned_pixels": n_burned,
            "flat_cells_drained": int(flats_drained),
            "burning_applied": bool(n_burned),
            "segments": len(fp),
            "outlets": len(outlets),
            "total_length_km": round(float(fp["length_m"].sum()) / 1000, 2) if len(fp) else 0.0,
            "max_strahler": int(fp["strahler_order"].max()) if len(fp) else 0,
            "params": params.as_dict(),
        },
    }


# --------------------------------------------------------------------------------------
# QA
# --------------------------------------------------------------------------------------
def qa_flow_paths(
    fp: gpd.GeoDataFrame,
    outlets: gpd.GeoDataFrame,
    tol_m: float = 1e-3,
    raster_bounds: tuple[float, float, float, float] | None = None,
    pixel_m: float = 5.0,
) -> dict:
    assert fp.crs is not None and fp.crs.to_epsg() == 28992, "flow_paths CRS must be EPSG:28992"
    assert fp["segment_id"].is_unique, "segment_id not unique"
    assert fp.geometry.is_valid.all() and (~fp.geometry.is_empty).all(), "invalid/empty geometry"
    assert (fp.geom_type == "LineString").all(), "flow_paths must be LineStrings"

    ids = set(fp["segment_id"])
    ds = fp["downstream_segment_id"].dropna().astype("int64")
    assert ds.isin(ids).all(), "downstream_segment_id points to a missing segment"
    downhill_bad = int((fp["z_end_m"] > fp["z_start_m"] + tol_m).sum())
    assert downhill_bad == 0, f"{downhill_bad} segments flow uphill on the conditioned DTM"

    nxt = dict(zip(fp["segment_id"], fp["downstream_segment_id"].astype("object").where(fp["downstream_segment_id"].notna(), None)))
    seen_ok: set = set()
    for s in nxt:
        path = set()
        cur = s
        while cur is not None and cur not in seen_ok:
            assert cur not in path, f"cycle at segment {cur}"
            path.add(cur)
            cur = nxt.get(cur)
        seen_ok |= path
    term = set(fp.loc[fp["downstream_segment_id"].isna(), "segment_id"])
    assert set(fp["outlet_id"]) <= term, "outlet_id is not a terminal segment"
    assert set(outlets["outlet_id"]) == term, "outlets do not match terminal segments"

    # direction: each segment's last vertex is the first vertex of its downstream segment
    starts = dict(zip(fp["segment_id"], (g.coords[0] for g in fp.geometry)))
    for g, d in zip(fp.geometry, fp["downstream_segment_id"]):
        if pd.notna(d) and int(d) in starts:
            assert np.allclose(g.coords[-1], starts[int(d)]), "segments are not connected head-to-tail"

    interior = 0
    if raster_bounds is not None and len(outlets):
        x0, y0, x1, y1 = raster_bounds
        gx, gy = outlets.geometry.x, outlets.geometry.y
        dist = np.minimum.reduce([gx - x0, x1 - gx, gy - y0, y1 - gy])
        interior = int((dist > pixel_m).sum())
        assert interior == 0, f"{interior} streams end inside the area instead of at its edge"

    return {
        "status": "PASS",
        "outlets_inside_area": interior,
        "segments": len(fp),
        "outlets": len(outlets),
        "uphill_segments": 0,
        "acyclic": True,
        "connected_head_to_tail": True,
        "strahler_counts": {int(k): int(v) for k, v in fp["strahler_order"].value_counts().sort_index().items()},
        "total_length_km": round(float(fp["length_m"].sum()) / 1000, 2),
    }
