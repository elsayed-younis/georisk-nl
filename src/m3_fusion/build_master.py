"""M3 step 2: gold/master/master_table (SCHEMA 3.1) and gold/master/building_cell_map (SCHEMA 3.3).

Reads only data/m3/in/ (fetch_inputs.py) and data/m3/out/h3_cells (build_cells.py).
QA: tiled (per res 5 processing tile) == monolithic, population conserved within +-1 %.

Run from the repo root:  .venv/bin/python src/m3_fusion/build_master.py [--skip-tiled-check]
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geopandas as gpd
import h3
import networkx as nx
import numpy as np
import osmnx as ox
import pandas as pd
import rasterio.features
import shapely
from scipy.spatial import cKDTree

import zonal
from m3_utils import (DATA, OUT, OWNER, PROCESSING_VERSION, RES, ROOT, RUN_MODE, TILE_RES, VERSION, now_iso,
                      raster_path, source_run_ids, unavailable_rasters, vector_path, write_release)

SNAP_MAX_M = 300           # hospital -> node snap, same rule as silver/access/hospital_drive (SCHEMA 1.6)
CELL_SNAP_MAX_M = 1000     # cell centroid -> node; beyond this there is no drivable road near the cell
MIN_RING_POP = 1.0         # green per capita undefined below one inhabitant in the k=1 ring

# master column -> (raster, inclusion mode, statistic, scale)
RASTER_COLS = {
    "ndvi_mean":       ("ndvi", "weighted", "mean", 1.0),
    "lst_mean_c":      ("lst_c", "center", "mean", 1.0),
    "bluespot_max_m":  ("bluespot_depth", "weighted", "max", 1.0),
    "bluespot_mean_m": ("bluespot_depth", "weighted", "mean", 1.0),
    "flow_acc_p90":    ("flow_acc", "weighted", ("quantile", 0.9), 1.0),
    "ndsm_p90":        ("ndsm", "weighted", ("quantile", 0.9), 1.0),
    "canopy_fraction": ("canopy_fraction", "weighted", "mean", 1.0),
    "imperv_frac":     ("imperviousness", "weighted", "mean", 0.01),
    "no2_ugm3":        ("air_no2", "touched", "mean", 1.0),
    "pm25_ugm3":       ("air_pm25", "touched", "mean", 1.0),
    "rain_annual_mm":  ("rain_annual_mm", "touched", "mean", 1.0),
}

# terrain (3D hex view, downstream neighbour): AHN DTM 5 m, the grid bluespot_depth and flow_acc were built on.
# Both columns share one set of coverage columns (suffix "dem"), since they read the same pixels.
DEM_RASTER, DEM_MODE, DEM_KEY = "dtm", "weighted", "dem"
DEM_COLS = {"dem_mean_m": "mean", "dem_min_m": "min"}
RASTERS = sorted({v[0] for v in RASTER_COLS.values()} | {DEM_RASTER})

AGGREGATION = {
    "area_m2": "hexagon area in EPSG:28992",
    "coverage_fraction": "share of hexagon inside silver/aoi/randstad_land",
    "pop_total": "area-weighted sum of published CBS 100 m squares (inhabitants x overlap/10000); "
                 "suppressed squares (-99997) contribute NULL, not 0; NaN if every overlapping square is "
                 "suppressed; 0 if no square overlaps (CBS publishes inhabited squares only)",
    "pop_suppressed_squares": "count of suppressed squares overlapping the cell",
    "n_buildings": "buildings whose centroid falls in the cell (h3.latlng_to_cell of the centroid)",
    "built_ratio": "footprint area intersecting the cell / cell area (geometric overlay)",
    "mean_height_m": "unweighted mean height_m of the cell's buildings (centroid rule); NaN heights skipped",
    "building_volume_m3": "sum footprint_m2 x height_m of the cell's buildings (centroid rule)",
    "svc_hospital_m": "straight-line snap (cell centroid -> nearest graph node) + shortest drive-network "
                      "distance (length_m) to the nearest hospital node (multi-source Dijkstra; hospitals snapped "
                      "<= 300 m); NaN if the centroid is > 1000 m from any node or no path exists",
    "pop_share_within_15min": "population-weighted share of the cell's CBS squares with "
                              "silver/access/hospital_drive.within_15min = true (published squares only)",
    "green_m2_per_capita": "green_public area (dissolved) inside the k=1 ring (7 cells) / pop_total of the ring; "
                           "NaN if ring population < 1 person (fractional slivers from area weighting); "
                           "ring cells outside the study area: prod counts them as 0 population / 0 green (D1), "
                           "sample gives NaN (ring_outside_study_area); flagged by ring_partly_outside_aoi",
}
for col, (r, mode, stat, scale) in RASTER_COLS.items():
    AGGREGATION[col] = (f"{r}: {stat if isinstance(stat, str) else f'p{int(stat[1] * 100)}'} over pixels, "
                        f"inclusion={mode}" + (" (all_touched=True)" if mode == "touched" else "")
                        + (f", x{scale}" if scale != 1 else "")
                        + (", buildings masked with silver/vector/buildings" if col == "canopy_fraction" else ""))
for col, stat in DEM_COLS.items():
    AGGREGATION[col] = (f"{DEM_RASTER}: {stat} over pixels, inclusion={DEM_MODE} (coverage-weighted, not all_touched); "
                        f"coverage in valid_pixel_frac_{DEM_KEY} / n_contrib_{DEM_KEY} / missing_reason_{DEM_KEY}")
AGGREGATION["downstream_h3_id"] = (
    "among the cell's 6 res 9 neighbours (h3.grid_disk k=1 minus the cell) that are master_table rows with non-NULL "
    "dem_min_m: the one with the lowest dem_min_m (ties -> smallest h3_id), only if strictly lower than the cell's "
    "dem_min_m; NULL if the cell is a local sink (missing_reason local_sink) or its own dem_min_m is NULL "
    "(dem_not_available). Strictly decreasing, so following it never loops")


def load_vectors():
    """Vectors, the road graph, and which rasters exist (rasters themselves are not read here)."""
    need = [OUT / "h3_cells" / "h3_cells.parquet"] + [vector_path(n) for n in
                                                       ("population_100m", "buildings", "green_public", "services",
                                                        "hospital_drive", "road_graph_drive")]
    absent = [str(f) for f in need if not f.exists()]
    if absent:
        raise SystemExit("missing inputs (run fetch_inputs.py and build_cells.py first; in prod every input must be "
                         "a published silver run):\n  " + "\n  ".join(absent))
    cells = gpd.read_parquet(OUT / "h3_cells" / "h3_cells.parquet")
    pop = gpd.read_parquet(vector_path("population_100m"))
    bld = gpd.read_parquet(vector_path("buildings"))
    green = gpd.read_parquet(vector_path("green_public"))
    svc = gpd.read_parquet(vector_path("services"))
    acc = pd.read_parquet(vector_path("hospital_drive"))
    G = ox.load_graphml(vector_path("road_graph_drive"))
    unavailable = declared_unavailable()
    present, missing = [], []
    for r in RASTERS:
        if r in unavailable:
            if raster_path(r).exists():
                raise SystemExit(f"raster {r} is declared unavailable ({unavailable[r]}) in config/m3_inputs.yaml "
                                 f"but {raster_path(r)} exists: remove the declaration or the file")
            print(f"NOTE: input raster {r} declared unavailable ({unavailable[r]}) -> its columns are NULL for "
                  f"every cell (missing_reason={unavailable[r]}), never 0", flush=True)
            continue
        (present if raster_path(r).exists() else missing).append(r)
    for r in missing:
        print(f"WARNING: input raster {r} not available -> its columns are NULL "
              "(missing_reason=input_raster_not_available); publish_m3.py refuses such a table", flush=True)
    return dict(missing_inputs=missing, rasters_present=present, unavailable=unavailable, cells=cells, pop=pop,
                bld=bld, green=green, svc=svc, acc=acc, G=G)


def declared_unavailable():
    """Rasters M3 aggregates that config/m3_inputs.yaml declares unavailable -> their missing_reason.
    The DTM cannot be declared: dem_* and downstream_h3_id (the 3D view and the flow paths) depend on it."""
    out = {r: reason for r, reason in unavailable_rasters().items() if r in RASTERS}
    if DEM_RASTER in out:
        raise SystemExit(f"raster {DEM_RASTER} cannot be declared unavailable: the terrain columns need it")
    return out


def load_inputs():
    """Monolithic (Golden Tile): vectors + every raster read whole."""
    inp = load_vectors()
    inp["rasters"] = {r: zonal.read(raster_path(r)) for r in inp["rasters_present"]}
    return inp


def building_mask(bld, meta):
    """True where the canopy pixel centre lies inside a building footprint (all_touched=False)."""
    return rasterio.features.rasterize(((g, 1) for g in bld.geometry), out_shape=meta["shape"],
                                       transform=meta["transform"], fill=0, all_touched=False,
                                       dtype="uint8").astype(bool)


def population(cells, pop, acc):
    ov = gpd.overlay(cells[["h3_id", "geometry"]], pop[["grid_id", "aantal_inwoners", "pop_status", "geometry"]],
                     how="intersection", keep_geom_type=True)
    ov["share"] = ov.geometry.area / 10000.0
    ov = ov.merge(acc[["grid_id", "within_15min"]], on="grid_id", how="left")
    pub = ov["pop_status"] == "published"
    ov["pop_part"] = np.where(pub, ov["aantal_inwoners"] * ov["share"], np.nan)
    ov["pop_15"] = np.where(pub, ov["pop_part"] * ov["within_15min"].fillna(False).astype(float), np.nan)
    g = ov.groupby("h3_id")
    res = pd.DataFrame({
        "pop_published": g["pop_part"].sum(min_count=1),
        "pop_15": g["pop_15"].sum(min_count=1),
        "n_pub": g["pop_status"].apply(lambda s: int((s == "published").sum())),
        "pop_suppressed_squares": g["pop_status"].apply(lambda s: int((s == "suppressed").sum())),
    }).reindex(cells["h3_id"])
    out = pd.DataFrame(index=cells["h3_id"])
    out["pop_suppressed_squares"] = res["pop_suppressed_squares"].fillna(0).astype("int32")
    only_supp = (res["n_pub"].fillna(0) == 0) & (out["pop_suppressed_squares"] > 0)
    none = res["n_pub"].isna()
    out["pop_total"] = np.where(only_supp, np.nan, np.where(none, 0.0, res["pop_published"])).astype("float32")
    out["missing_reason_pop_total"] = np.where(only_supp, "all_source_squares_suppressed", None)
    share = res["pop_15"] / res["pop_published"]
    out["pop_share_within_15min"] = np.where(res["pop_published"] > 0, share, np.nan).astype("float32")
    out["missing_reason_pop_share_within_15min"] = np.where(
        res["pop_published"] > 0, None, np.where(only_supp, "all_source_squares_suppressed", "no_population"))
    return out, ov


def buildings(cells, bld):
    cen = gpd.GeoSeries(bld.geometry.centroid, crs=28992).to_crs(4326)
    h = [h3.latlng_to_cell(y, x, RES) for x, y in zip(cen.x, cen.y)]
    m = pd.DataFrame({"identificatie": bld["identificatie"].values, "h3_id": h,
                      "footprint_m2": bld["footprint_m2"].values.astype("float64"),
                      "height_m": bld["height_m"].values.astype("float64")})
    m = m[m["h3_id"].isin(set(cells["h3_id"]))]
    m["vol"] = m["footprint_m2"] * m["height_m"]
    g = m.groupby("h3_id")
    out = pd.DataFrame(index=cells["h3_id"])
    out["n_buildings"] = g.size().reindex(out.index).fillna(0).astype("int32")
    out["mean_height_m"] = g["height_m"].mean().reindex(out.index).astype("float32")
    out["building_volume_m3"] = g["vol"].sum(min_count=1).reindex(out.index)
    out.loc[out["n_buildings"] == 0, "building_volume_m3"] = 0.0     # genuinely no building
    out["building_volume_m3"] = out["building_volume_m3"].astype("float32")
    out["missing_reason_mean_height_m"] = np.where(
        out["n_buildings"] == 0, "no_buildings", np.where(out["mean_height_m"].isna(), "all_heights_missing", None))
    out["missing_reason_mean_height_m"] = out["missing_reason_mean_height_m"].where(out["mean_height_m"].isna(), None)
    ov = gpd.overlay(cells[["h3_id", "area_m2", "geometry"]], bld[["identificatie", "geometry"]],
                     how="intersection", keep_geom_type=True)
    built = ov.geometry.area.groupby(ov["h3_id"]).sum().reindex(out.index).fillna(0.0)
    out["built_ratio"] = (built / cells.set_index("h3_id")["area_m2"]).clip(0, 1).astype("float32")
    return out, m[["identificatie", "h3_id"]].reset_index(drop=True)


def hospital_network(svc, G):
    """Node KD-tree + drive distance (m) from every node to its nearest hospital (one multi-source Dijkstra).
    Independent of the cells, so prod computes it once for all tiles."""
    nodes = ox.graph_to_gdfs(G, edges=False)[["x", "y"]]
    tree, ids = cKDTree(nodes[["x", "y"]].to_numpy()), nodes.index.to_numpy()
    hosp = svc[svc["service_type"] == "hospital"]
    hd, hi = tree.query(np.c_[hosp.geometry.x, hosp.geometry.y])
    sources = set(ids[hi[hd <= SNAP_MAX_M]])
    for _, _, d in G.edges(data=True):
        d["length_m"] = float(d["length_m"])
    dist = nx.multi_source_dijkstra_path_length(G.reverse(copy=False), sources, weight="length_m")
    return {"tree": tree, "ids": ids, "dist": dist}


def hospital_distance(cells, svc, G, net=None):
    net = net or hospital_network(svc, G)
    tree, ids, dist = net["tree"], net["ids"], net["dist"]
    c = cells.geometry.centroid
    sd, si = tree.query(np.c_[c.x, c.y])
    v = np.array([dist.get(n, np.nan) for n in ids[si]]) + sd     # straight snap + network distance
    out = pd.DataFrame(index=cells["h3_id"])
    out["svc_hospital_m"] = np.where(sd <= CELL_SNAP_MAX_M, v, np.nan).astype("float32")
    out["missing_reason_svc_hospital_m"] = np.where(
        sd > CELL_SNAP_MAX_M, "centroid_more_than_1000m_from_road_network",
        np.where(np.isnan(v), "no_network_path", None))
    return out


def green_per_capita(cells, green, pop_total, universe, outside_as_zero=False):
    """Green per capita over the k=1 ring. Ring cells outside `universe` (the study area):
    outside_as_zero=False (sample): the value is NaN, reason ring_outside_study_area (the neighbours have people,
        but no data in this run);
    outside_as_zero=True (prod, decision D1): they count as population 0 and green 0 (the AOI is the study area),
        so the ring is reduced to its cells inside the universe.
    ring_partly_outside_aoi flags the cells whose ring leaves the universe in both modes."""
    # dissolve first: area is measured on the union, so overlapping polygons are never counted twice
    gu = green.geometry.union_all()
    geom = cells.set_index("h3_id").geometry
    from m3_utils import cells_gdf
    vals, reasons, partial = [], [], []
    for hid in cells["h3_id"]:
        full = h3.grid_disk(hid, 1)
        ring = [r for r in full if r in universe]
        partial.append(len(ring) < len(full))
        if partial[-1] and not outside_as_zero:
            vals.append(np.nan); reasons.append("ring_outside_study_area"); continue
        p = pop_total.reindex(ring)
        if p.isna().any():
            vals.append(np.nan); reasons.append("population_suppressed_in_ring"); continue
        if p.sum() <= 0:
            vals.append(np.nan); reasons.append("no_population"); continue
        if p.sum() < MIN_RING_POP:
            vals.append(np.nan); reasons.append("ring_population_below_1"); continue
        rg = cells_gdf(ring).geometry.union_all() if not all(r in geom.index for r in ring) \
            else geom.reindex(ring).union_all()
        vals.append(rg.intersection(gu).area / p.sum()); reasons.append(None)
    out = pd.DataFrame(index=cells["h3_id"])
    out["green_m2_per_capita"] = np.array(vals, dtype="float32")
    out["missing_reason_green_m2_per_capita"] = reasons
    out["ring_partly_outside_aoi"] = np.array(partial, dtype=bool)
    return out


def raster_columns(cells, rasters, bld, unavailable=None):
    """`unavailable`: raster -> reason for rasters declared unavailable (m3_utils.unavailable_rasters). A raster
    that is absent gives NULL columns either way (never 0); only the missing_reason differs."""
    unavailable = unavailable or {}
    out = pd.DataFrame(index=cells["h3_id"])
    cache = {}
    for col, (r, mode, stat, scale) in RASTER_COLS.items():
        if r not in rasters:
            out[col] = np.full(len(cells), np.nan, dtype="float32")
            out[f"valid_pixel_frac_{col}"] = np.zeros(len(cells), dtype="float32")
            out[f"n_contrib_{col}"] = np.zeros(len(cells), dtype="int32")
            out[f"missing_reason_{col}"] = unavailable.get(r, "input_raster_not_available")
            continue
        arr, meta = rasters[r]
        key = (r, mode)
        if key not in cache:
            mask = building_mask(bld, meta) if r == "canopy_fraction" else None
            cache[key] = zonal.pixel_arrays(arr, meta, cells, extra_mask=mask)
        name = stat if isinstance(stat, str) else f"q{int(stat[1] * 100)}"
        vals, frac, ncon = zonal.cell_stats(cache[key], cells, meta["nodata"], meta["res"] ** 2, mode, [stat])
        out[col] = (vals[name] * scale).astype("float32")
        out[f"valid_pixel_frac_{col}"] = frac.astype("float32")
        out[f"n_contrib_{col}"] = ncon
        out[f"missing_reason_{col}"] = np.where(np.isnan(vals[name]), "no_valid_pixels", None)
    out = pd.concat([out, dem_columns(cells, rasters)], axis=1)
    return out


def dem_columns(cells, rasters):
    """dem_mean_m / dem_min_m from the DTM, one set of coverage columns for both (they read the same pixels)."""
    out = pd.DataFrame(index=cells["h3_id"])
    if DEM_RASTER not in rasters:
        for col in DEM_COLS:
            out[col] = np.full(len(cells), np.nan, dtype="float32")
        out[f"valid_pixel_frac_{DEM_KEY}"] = np.zeros(len(cells), dtype="float32")
        out[f"n_contrib_{DEM_KEY}"] = np.zeros(len(cells), dtype="int32")
        out[f"missing_reason_{DEM_KEY}"] = "input_raster_not_available"
        return out
    arr, meta = rasters[DEM_RASTER]
    px = zonal.pixel_arrays(arr, meta, cells)
    vals, frac, ncon = zonal.cell_stats(px, cells, meta["nodata"], meta["res"] ** 2, DEM_MODE,
                                        list(DEM_COLS.values()))
    for col, stat in DEM_COLS.items():
        out[col] = vals[stat].astype("float32")
    out[f"valid_pixel_frac_{DEM_KEY}"] = frac.astype("float32")
    out[f"n_contrib_{DEM_KEY}"] = ncon
    out[f"missing_reason_{DEM_KEY}"] = np.where(np.isnan(vals["mean"]), "no_valid_pixels", None)
    return out


def downstream(table):
    """downstream_h3_id over the whole table (needs neighbours in other tiles, so it runs after the tiles are joined).
    Neighbours outside the table or with NULL dem_min_m are ignored; ties go to the smallest h3_id."""
    z = dict(zip(table["h3_id"], table["dem_min_m"].astype("float64")))
    down, reason = [], []
    for hid in table["h3_id"]:
        own = z[hid]
        if np.isnan(own):
            down.append(None); reason.append("dem_not_available"); continue
        nb = sorted((z[n], n) for n in h3.grid_disk(hid, 1) if n != hid and n in z and not np.isnan(z[n]))
        if nb and nb[0][0] < own:
            down.append(nb[0][1]); reason.append(None)
        else:
            down.append(None); reason.append("local_sink")
    return pd.Series(down, index=table.index, dtype="string"), pd.Series(reason, index=table.index, dtype="string")


def compute(cells, inp, universe):
    """All master columns for `cells` (a subset of `universe`). Pure per-cell logic -> tileable."""
    pop_df, _ = population(cells, inp["pop"], inp["acc"])
    b_df, bmap = buildings(cells, inp["bld"])
    s_df = hospital_distance(cells, inp["svc"], inp["G"], inp.get("net"))
    # ring population needs neighbours' pop_total: computed from the full universe of cells
    # D1: prod treats ring cells outside the AOI as 0 population / 0 green; sample keeps NaN (the Golden Tile
    # edge is not the study-area edge)
    g_df = green_per_capita(cells, inp["green"], inp["pop_total_all"], universe, outside_as_zero=RUN_MODE == "prod")
    r_df = raster_columns(cells, inp["rasters"], inp.get("bld_mask", inp["bld"]), inp.get("unavailable"))
    base = cells.set_index("h3_id")[["area_m2", "coverage_fraction"]]
    df = pd.concat([base, pop_df, b_df, s_df, g_df, r_df], axis=1).reset_index()
    df.insert(1, "h3_resolution", np.int8(RES))
    return df, bmap


# ---- tile driver (prod design step 3) ------------------------------------------------------------------------
GREEN_BUFFER_M = 1000      # a k=1 ring reaches ~1.5 cell widths (~525 m at res 9) beyond its cell; 1 km is safe
TILE_CACHE_VERSION = 2     # bump when the per-tile output format changes (2: dem columns)


def _subset(gdf, geom):
    """Rows intersecting `geom`, in their original order (sorted index -> deterministic sums and overlays)."""
    return gdf.iloc[np.sort(gdf.sindex.query(geom, predicate="intersects"))]


def tile_inputs(inp, cells_t):
    """Inputs restricted to one tile: vectors by spatial index, rasters by pixel window. Shared items (road graph,
    hospital network, ring population, access table) are passed through unchanged."""
    bounds = tuple(cells_t.total_bounds)
    bb = shapely.box(*bounds)
    t = dict(inp)
    t["pop"] = _subset(inp["pop"], bb)
    t["bld"] = _subset(inp["bld"], bb)                 # centroid rule and footprint overlay need only these
    t["green"] = _subset(inp["green"], bb.buffer(GREEN_BUFFER_M))
    t["rasters"] = {r: zonal.read(raster_path(r), bounds=bounds) for r in inp["rasters_present"]}
    if "canopy_fraction" in t["rasters"]:
        # the mask needs every building covering a pixel centre of the window, which can lie outside the cells' bbox
        t["bld_mask"] = _subset(inp["bld"], shapely.box(*t["rasters"]["canopy_fraction"][1]["bounds"]))
    return t


def _tile_key(tile, cells_t, run_ids, unavailable=None):
    key = {"tile": tile, "cells": list(cells_t["h3_id"]), "run_ids": run_ids,
           "processing_version": PROCESSING_VERSION, "cache": TILE_CACHE_VERSION}
    if unavailable:          # a declared outage changes the tile's content without changing any run_id
        key["unavailable"] = unavailable
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def run_tiles(inp, cells, universe, run_ids, work=None, log=print, qa=None):
    """Master table tile by tile (res 5 parents). Never holds a whole raster in memory.

    pass 1: pop_total of every cell (per tile), so a cell's k=1 ring can read neighbours in other tiles
    global: one hospital Dijkstra for all tiles
    pass 2: per tile, compute() on tile inputs; with `work`, each tile is saved as <tile>.parquet (+ building map)
            with a key of its cells and input run ids, and an unchanged tile is read back instead of recomputed
    Returns (finalized master table, building_cell_map) - the same as compute() on all cells at once.
    With a `qa` dict, pass 1 also stores qa["pop_ref"][tile] = published squares x overlap share over the tile.
    """
    tiles = {}
    for i, c in enumerate(cells["h3_id"]):
        tiles.setdefault(h3.cell_to_parent(c, TILE_RES), []).append(i)
    parts = {t: cells.iloc[ix].reset_index(drop=True) for t, ix in sorted(tiles.items())}

    pops = []
    for t, cells_t in parts.items():
        pop_t = _subset(inp["pop"], shapely.box(*cells_t.total_bounds))
        pop_df, ov = population(cells_t, pop_t, inp["acc"])
        pops.append(pop_df["pop_total"])
        if qa is not None:
            qa.setdefault("pop_ref", {})[t] = published_share_sum(ov)
    shared = {**inp, "pop_total_all": pd.concat(pops), "net": hospital_network(inp["svc"], inp["G"])}

    if work is not None:
        Path(work).mkdir(parents=True, exist_ok=True)
    tables, maps = [], []
    for n, (t, cells_t) in enumerate(parts.items(), 1):
        t0 = time.time()
        key = _tile_key(t, cells_t, run_ids, inp.get("unavailable"))
        f_tab, f_map, f_key = (Path(work) / f"{t}{ext}" for ext in (".parquet", ".bmap.parquet", ".json")) \
            if work is not None else (None, None, None)
        if f_key is not None and f_key.exists() and json.loads(f_key.read_text(encoding="utf-8")).get("key") == key:
            df, bmap = pd.read_parquet(f_tab), pd.read_parquet(f_map)
            how = "cached"
        else:
            df, bmap = compute(cells_t, tile_inputs(shared, cells_t), universe)
            if f_key is not None:
                df.to_parquet(f_tab, index=False)
                bmap.to_parquet(f_map, index=False)
                f_key.write_text(json.dumps({"key": key, "tile": t, "cells": len(cells_t)}))
            how = "computed"
        tables.append(df)
        maps.append(bmap)
        log(f"tile {n}/{len(parts)} {t}: {len(cells_t)} cells, {how}, {time.time() - t0:.1f} s")
    bmap = pd.concat(maps, ignore_index=True).sort_values("identificatie").reset_index(drop=True)
    return finalize(pd.concat(tables, ignore_index=True), run_ids), bmap


# ---- QA helpers (prod design step 4) --------------------------------------------------------------------------
def published_share_sum(ov):
    """Reference population: published CBS squares x their overlap share with the cells (suppressed squares out)."""
    pub = ov["pop_status"] == "published"
    return float(np.nansum(ov.loc[pub, "aantal_inwoners"] * ov.loc[pub, "share"]))


def json_safe(x):
    """NaN / inf -> None, so the report stays strict JSON (an all-NULL column makes describe() return NaN)."""
    if isinstance(x, dict):
        return {k: json_safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [json_safe(v) for v in x]
    if isinstance(x, (float, np.floating)) and not np.isfinite(x):
        return None
    return x


def pct_diff(got, ref):
    if ref == 0:
        return 0.0 if got == 0 else float("inf")
    return round(100 * (got - ref) / ref, 6)


def population_by_tile(table, pop_ref):
    """tile -> % difference between the tile's sum of pop_total and its reference (pop_ref from run_tiles)."""
    tiles = table["h3_id"].map(lambda c: h3.cell_to_parent(c, TILE_RES))
    got = table["pop_total"].groupby(tiles).sum()          # NaN cells (all squares suppressed) count 0
    return {t: pct_diff(float(got.get(t, 0.0)), ref) for t, ref in sorted(pop_ref.items())}


def coverage_checks(table, universe):
    ids = set(table["h3_id"])
    return {"unique_id": bool(table["h3_id"].is_unique),
            "h3_valid_res9": all(h3.is_valid_cell(c) and h3.get_resolution(c) == RES for c in table["h3_id"]),
            "covers_universe": ids == set(universe),
            "cells_missing": len(set(universe) - ids), "cells_extra": len(ids - set(universe))}


def edge_cells(table, below=0.5):
    """Cells with valid_pixel_frac_<x> < `below`, per raster column (coast, AOI border, raster edge)."""
    return {c.removeprefix("valid_pixel_frac_"): int((table[c] < below).sum())
            for c in table if c.startswith("valid_pixel_frac_")}


def golden_cross_check(table, sample):
    """Prod values on the Golden Tile cells vs the published sample table, per value column. Reported, not
    pass/fail: inputs differ (Randstad mosaics vs Golden Tile runs, lst_c range 60 -> 70 C)."""
    a = table.set_index("h3_id")
    b = sample.set_index("h3_id")
    common = a.index.intersection(b.index)
    out = {"cells_compared": int(len(common))}
    for c in ORDER[4:]:
        if c not in a or c not in b or not len(common) or not pd.api.types.is_numeric_dtype(a[c]):
            continue
        x, y = a.loc[common, c].astype("float64"), b.loc[common, c].astype("float64")
        both = x.notna() & y.notna()
        d = (x[both] - y[both]).abs()
        out[c] = {"n": int(both.sum()), "nan_mismatch": int((x.isna() != y.isna()).sum()),
                  "abs_diff_median": round(float(d.median()), 6) if len(d) else None,
                  "abs_diff_p95": round(float(d.quantile(0.95)), 6) if len(d) else None,
                  "abs_diff_max": round(float(d.max()), 6) if len(d) else None}
    return out


def terrain_checks(table):
    """downstream_h3_id: every value is a res 9 neighbour that is a row of the table, and following it never loops.
    Plus the terrain numbers for the qa_report (NULL DEM, sinks, ranges in metres)."""
    ids = set(table["h3_id"])
    nxt = {h: d for h, d in zip(table["h3_id"], table["downstream_h3_id"]) if not pd.isna(d)}
    is_nb = all(h3.get_resolution(d) == RES and d in ids and d != h and h3.grid_distance(h, d) == 1
                for h, d in nxt.items())
    z = dict(zip(table["h3_id"], table["dem_min_m"].astype("float64")))
    strictly_down = all(z[d] < z[h] for h, d in nxt.items())
    done, cycle_free, longest = {}, True, 0     # done: cell -> cells on its downstream path (itself included)
    for start in nxt:
        path, on_path, h = [], set(), start
        while h in nxt and h not in done:
            if h in on_path:
                cycle_free = False
                break
            path.append(h); on_path.add(h)
            h = nxt[h]
        if not cycle_free:
            break
        n = done.get(h, 1)                      # h is a terminal cell (no downstream) or already measured
        for c in reversed(path):
            n += 1
            done[c] = n
        longest = max(longest, n)
    dem = table["dem_mean_m"].notna()
    n = len(table)
    stats = {
        "dem_null_pct": round(100 * float((~dem).mean()), 3),
        "downstream_sink_pct": round(100 * float((table["missing_reason_downstream_h3_id"] == "local_sink").sum()) / n, 3),
        "downstream_sink_pct_of_dem_cells": round(100 * float(
            (table["missing_reason_downstream_h3_id"] == "local_sink").sum()) / max(int(dem.sum()), 1), 3),
        "downstream_longest_path_cells": int(longest),
        "dem_min_m_range": [round(float(table["dem_min_m"].min()), 3), round(float(table["dem_min_m"].max()), 3)],
        "dem_mean_m_range": [round(float(table["dem_mean_m"].min()), 3), round(float(table["dem_mean_m"].max()), 3)],
        "dem_mean_m_p1_p99": [round(float(table["dem_mean_m"].quantile(q)), 3) for q in (0.01, 0.99)],
    }
    return {"downstream_is_neighbour_in_table": bool(is_nb), "downstream_strictly_lower": bool(strictly_down),
            "downstream_cycle_free": bool(cycle_free)}, stats


def master_notes(mode, n_cells, n_tiles):
    if mode == "sample":
        return [
            "Golden Tile sample (4116 res 9 cells = children of the 12 res 6 cells)",
            "cells on the outer edge of the tile may be slightly under-covered by M1 vectors (H3 children are not "
            "exactly nested in the res 6 hexagons)",
            "pop_total = 0 where no CBS square overlaps the cell: CBS publishes inhabited squares only (genuine zero)",
            "green_m2_per_capita is NaN for cells whose k=1 ring leaves the Golden Tile (ring_outside_study_area: "
            "the neighbours have people, but no data in this run); ring_partly_outside_aoi = true marks them",
            "canopy_fraction: pixels whose centre lies in a building footprint are excluded (not set to 0); "
            "valid_pixel_frac_canopy_fraction is computed on the non-building area",
            "water_mask and rain_max_daily_mm are not in SCHEMA 3.1 and are not aggregated",
            "source_run_ids values 'local:<sha>' mark inputs not yet published to the lake",
            "dem_*: AHN DTM 5 m (the grid of bluespot_depth / flow_acc); downstream_h3_id ignores neighbours outside "
            "the Golden Tile, so edge cells may be reported as local_sink when their lower neighbour lies outside",
        ]
    return [
        f"Randstad prod: {n_cells} res 9 cells overlapping silver/aoi/randstad_land, processed in {n_tiles} res 5 "
        "tiles (config/randstad_tiles.yaml); tile-by-tile processing equals one-shot processing (verified on the "
        "Golden Tile by the sample run)",
        "pop_total = 0 where no CBS square overlaps the cell: CBS publishes inhabited squares only (genuine zero)",
        "green_m2_per_capita at the AOI edge (decision D1): ring neighbours outside the AOI count as population 0 "
        "and green 0; ring_partly_outside_aoi = true marks these cells",
        "canopy_fraction: pixels whose centre lies in a building footprint are excluded (not set to 0); "
        "valid_pixel_frac_canopy_fraction is computed on the non-building area",
        "coast / AOI-border cells: raster pixels outside the AOI (+500 m) are NoData and lower valid_pixel_frac_*; "
        "see qa_report stats.cells_valid_pixel_frac_lt_0_5",
        "water_mask and rain_max_daily_mm are not in SCHEMA 3.1 and are not aggregated",
        "dem_*: AHN DTM 5 m (the grid of bluespot_depth / flow_acc); downstream_h3_id ignores neighbours outside "
        "the AOI, so coast / AOI-border cells may be reported as local_sink",
    ]


ORDER = ["h3_id", "h3_resolution", "area_m2", "coverage_fraction", "pop_total", "pop_suppressed_squares",
         "n_buildings", "built_ratio", "mean_height_m", "building_volume_m3", *RASTER_COLS,
         "svc_hospital_m", "pop_share_within_15min", "green_m2_per_capita", *DEM_COLS, "downstream_h3_id"]


FLAGS = ["ring_partly_outside_aoi"]   # bool, D1: the cell's k=1 ring has neighbours outside the study area


def finalize(df, run_ids):
    df = df.sort_values("h3_id").reset_index(drop=True)
    df["downstream_h3_id"], df["missing_reason_downstream_h3_id"] = downstream(df)
    vals = [c for c in ORDER]
    frac = sorted(c for c in df if c.startswith("valid_pixel_frac_"))
    ncon = sorted(c for c in df if c.startswith("n_contrib_"))
    miss = sorted(c for c in df if c.startswith("missing_reason_"))
    df = df[vals + frac + ncon + miss + FLAGS].copy()
    for c in miss:
        df[c] = df[c].astype("string")
    df["source_run_ids"] = json.dumps(run_ids, sort_keys=True)
    return df.sort_values("h3_id").reset_index(drop=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-tiled-check", action="store_true", help="sample only: skip the tiled == monolithic run")
    args = ap.parse_args()
    t0 = time.time()
    prod = RUN_MODE == "prod"
    inp = load_vectors() if prod else load_inputs()      # prod never reads a whole raster
    cells = inp["cells"]
    universe = set(cells["h3_id"])
    run_ids = source_run_ids()
    n_tiles = len({h3.cell_to_parent(c, TILE_RES) for c in universe})

    if prod:
        tq = {}
        mono, bmap = run_tiles(inp, cells, universe, run_ids, work=DATA / "work" / "tiles",
                               log=lambda m: print(m, flush=True), qa=tq)
        tile_pop = sum(tq["pop_ref"].values())
        print(f"tile driver: {len(mono)} cells in {n_tiles} tiles, {time.time() - t0:.0f} s", flush=True)
    else:
        pop_all, ov = population(cells, inp["pop"], inp["acc"])
        inp["pop_total_all"] = pop_all["pop_total"]
        mono, bmap = compute(cells, inp, universe)
        mono = finalize(mono, run_ids)
        tile_pop = published_share_sum(ov)
        print(f"monolithic: {len(mono)} cells, {time.time() - t0:.0f} s", flush=True)

    # ---- QA ------------------------------------------------------------------------------------------
    cov = coverage_checks(mono, universe)
    checks = {"status": "PASS" if not inp["missing_inputs"] else "INCOMPLETE",
              "missing_inputs": inp["missing_inputs"], "unique_id": cov["unique_id"],
              "h3_valid_res9": cov["h3_valid_res9"]}
    # population conservation: sum over cells vs published squares x share inside the cells
    cell_pop = float(mono["pop_total"].sum(skipna=True))
    pop_all_squares = float(inp["pop"].loc[inp["pop"]["pop_status"] == "published", "aantal_inwoners"].sum())
    checks["population_conserved_pct_diff"] = pct_diff(cell_pop, tile_pop)
    checks["population_conserved"] = abs(checks["population_conserved_pct_diff"]) <= 1.0
    if prod:
        per_tile = population_by_tile(mono, tq["pop_ref"])
        checks["population_tiles_outside_1pct"] = {t: v for t, v in per_tile.items() if abs(v) > 1.0}
        checks["population_conserved"] = (checks["population_conserved"]
                                          and not checks["population_tiles_outside_1pct"])
        checks["covers_universe"] = cov["covers_universe"]
        checks["cells_missing"], checks["cells_extra"] = cov["cells_missing"], cov["cells_extra"]
        checks["tiles_res5"] = n_tiles
    elif not args.skip_tiled_check:
        # the prod tile driver (windowed rasters, per-tile vectors, global Dijkstra) must reproduce the
        # one-shot table exactly: this is the tiled == monolithic check of SCHEMA 3 for the code prod runs
        tiled, tiled_bmap = run_tiles(inp, cells, universe, run_ids)
        pd.testing.assert_frame_equal(tiled, mono, check_exact=False, rtol=1e-6)
        pd.testing.assert_frame_equal(tiled_bmap, bmap.sort_values("identificatie").reset_index(drop=True))
        checks["tiled_equals_monolithic"] = True
        checks["tiles_res5"] = n_tiles
    unavailable = inp.get("unavailable") or {}
    if unavailable:
        # declared outage: the columns must be NULL on every cell with the declared reason (never 0, never a value)
        cols = {c: r for c, (r, *_) in RASTER_COLS.items() if r in unavailable}
        checks["declared_unavailable"] = unavailable
        checks["declared_unavailable_columns_null"] = bool(all(
            mono[c].isna().all() and (mono[f"missing_reason_{c}"] == unavailable[r]).all()
            and (mono[f"valid_pixel_frac_{c}"] == 0).all() and (mono[f"n_contrib_{c}"] == 0).all()
            for c, r in cols.items()))
        assert checks["declared_unavailable_columns_null"], checks
    local = sorted(k for k, v in run_ids.items() if str(v).startswith("local:"))
    checks["local_inputs"] = local
    if prod and local:
        checks["status"] = "INCOMPLETE"
    tchk, tstats = terrain_checks(mono)
    checks.update(tchk)
    assert checks["unique_id"] and checks["h3_valid_res9"] and checks["population_conserved"], checks
    assert all(tchk.values()), tchk
    assert not prod or checks["covers_universe"], checks

    nulls = {c: int(mono[c].isna().sum()) for c in ORDER[4:]}
    reasons = {c: mono[c].value_counts().to_dict() for c in mono if c.startswith("missing_reason_")}
    stats = {
        "rows": len(mono), "columns": len(mono.columns),
        "pop_total_sum": round(cell_pop, 1), "pop_published_squares_in_tile": round(pop_all_squares, 1),
        "nulls_per_value_column": nulls, "missing_reasons": reasons,
        "describe": json_safe(mono[ORDER[4:]].describe().round(4).to_dict()),
        "building_cell_map_rows": len(bmap),
        "green_public_sum_area_km2": round(float(inp["green"].geometry.area.sum()) / 1e6, 4),
        "green_public_dissolved_km2": round(float(inp["green"].geometry.union_all().area) / 1e6, 4),
        "cells_valid_pixel_frac_lt_0_5": edge_cells(mono),
        "cells_ring_partly_outside_aoi": int(mono["ring_partly_outside_aoi"].sum()),
        "terrain": tstats,
    }
    if prod:
        stats["population_pct_diff_by_tile"] = per_tile
        sample_table = ROOT / "data" / "m3" / "out" / "master_table" / "master_table.parquet"
        stats["golden_tile_cross_check"] = (golden_cross_check(mono, pd.read_parquet(sample_table))
                                            if sample_table.exists() else
                                            {"skipped": f"no sample table at {sample_table.relative_to(ROOT)}"})

    out = OUT / "master_table"
    out.mkdir(parents=True, exist_ok=True)
    f = out / "master_table.parquet"
    mono.to_parquet(f, index=False)
    aggregation, notes = dict(AGGREGATION), master_notes(RUN_MODE, len(universe), n_tiles)
    temporal = ["CBS 2024", "3D BAG 2026-11", "OSM 2026-11", "Sentinel-2/Landsat summers 2022-2026",
                "ERA5-Land 2022-2025", "RIVM GCN 2025", "CLMS IMD 2024"]
    extra = {}
    if unavailable:
        for c, (r, *_) in RASTER_COLS.items():
            if r in unavailable:
                aggregation[c] = (f"not computed in this run: input raster {r} unavailable ({unavailable[r]}); NULL "
                                  f"for every cell with missing_reason_{c} = {unavailable[r]}, never 0")
                notes.append(f"{c} is NULL for every cell: silver/rasters/{r} was not delivered for this run "
                             f"(missing_reason_{c} = {unavailable[r]}); it is missing data, not a zero")
        if "imperviousness" in unavailable:
            temporal.remove("CLMS IMD 2024")
        extra["unavailable_inputs"] = unavailable
    write_release(out, f, {
        "dataset_id": "gold/master/master_table", "owner_module": OWNER,
        "source_id": "silver M1 vectors + silver M2 rasters (see source_run_ids)",
        "crs": "n/a (H3 index; geometry in gold/master/h3_cells, EPSG:28992)",
        "temporal_reference": "inputs: " + ", ".join(temporal),
        "retrieval_date": now_iso()[:10], "version": VERSION, "processing_version": PROCESSING_VERSION,
        "license": "CC BY 4.0 + ODbL 1.0 (OSM-derived columns) + Copernicus licences (see docs/ATTRIBUTIONS.md)",
        "aggregation_method": aggregation, "source_run_ids": run_ids, **extra,
        "notes": notes,
    }, {"dataset_id": "gold/master/master_table", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": checks, "stats": stats})

    out_b = OUT / "building_cell_map"
    out_b.mkdir(parents=True, exist_ok=True)
    fb = out_b / "building_cell_map.parquet"
    assert bmap["identificatie"].is_unique
    bmap.to_parquet(fb, index=False)
    where = "a Golden Tile res 9 cell" if not prod else "a Randstad res 9 cell (master_table rows)"
    write_release(out_b, fb, {
        "dataset_id": "gold/master/building_cell_map", "owner_module": OWNER,
        "source_id": "silver/vector/buildings centroid -> h3.latlng_to_cell(res 9)",
        "crs": "n/a", "temporal_reference": "3D BAG snapshot (see source_run_ids)",
        "retrieval_date": now_iso()[:10], "version": VERSION, "processing_version": PROCESSING_VERSION,
        "license": "CC BY 4.0", "source_run_ids": {"buildings": run_ids.get("buildings")},
        "notes": [f"one row per building whose centroid falls in {where}",
                  f"{len(inp['bld']) - len(bmap)} buildings with centroid outside the {len(universe)} cells "
                  "are not mapped"],
    }, {"dataset_id": "gold/master/building_cell_map", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {"status": "PASS", "identificatie_unique": True,
                   "h3_in_master_table": bool(bmap["h3_id"].isin(set(mono["h3_id"])).all())},
        "stats": {"rows": len(bmap), "buildings_in_input": len(inp["bld"])}})
    print(json.dumps({"checks": checks, "nulls": nulls, "terrain": tstats}, indent=1, default=str))
    print(f"done in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
