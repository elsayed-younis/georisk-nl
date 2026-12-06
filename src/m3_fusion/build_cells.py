"""M3 step 1: gold/master/h3_cells (SCHEMA 3.2), plus config/golden_tile_cells.json in sample mode.

Cells (m3_utils.universe, chosen by RUN_MODE):
  sample  the res 9 children of the 12 Golden Tile res 6 cells (common.tiles.golden_cells, 12 x 343 = 4116)
  prod    every res 9 cell overlapping silver/aoi/randstad_land (config/randstad_tiles.yaml)
area_m2: geometric area of the hexagon in EPSG:28992.
coverage_fraction: share of the hexagon inside silver/aoi/randstad_land (land only, ADR-017).

Run from the repo root:  .venv/bin/python src/m3_fusion/build_cells.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geopandas as gpd
import h3
import numpy as np
import shapely

from m3_utils import (OUT, OWNER, PROCESSING_VERSION, RES, ROOT, RUN_MODE, TILE_RES, VERSION, cells_gdf,
                      now_iso, source_run_ids, universe, vector_path, write_release)


def build_h3_cells(cells, aoi):
    g = cells_gdf(cells)
    g["resolution"] = np.int8(RES)
    g["area_m2"] = g.geometry.area.astype("float64")
    land = aoi.geometry.union_all()
    g["coverage_fraction"] = (land_area(g.geometry, land) / g["area_m2"]).clip(0, 1).astype("float32")
    return g[["h3_id", "resolution", "area_m2", "coverage_fraction", "geometry"]]


BLOCK_M = 10000     # side of the squares the land is cut into before the cells are intersected with it


def land_area(geoms, land, block_m=BLOCK_M):
    """Area of every geometry that lies inside `land` (m2), = geoms.intersection(land).area.

    Intersecting each cell with the whole land polygon costs one pass over all its vertices per cell (the Randstad
    land has ~290,000 vertices and 103,065 cells: over 20 minutes without finishing on the prod VM). The land is
    cut once into squares of `block_m`, and each cell meets only the pieces of the squares it touches. The squares
    tile the plane, so the areas add up to the same number."""
    minx, miny, maxx, maxy = geoms.total_bounds
    xs = np.arange(np.floor(minx / block_m) * block_m, maxx, block_m)
    ys = np.arange(np.floor(miny / block_m) * block_m, maxy, block_m)
    if len(xs) * len(ys) <= 1:
        return geoms.intersection(land).area.to_numpy("float64")
    boxes = shapely.box(*np.array([(x, y, x + block_m, y + block_m) for x in xs for y in ys]).T)
    pieces = shapely.intersection(land, boxes)
    keep = ~shapely.is_empty(pieces)
    boxes, pieces = boxes[keep], pieces[keep]
    out = np.zeros(len(geoms), dtype="float64")
    cell, box = shapely.STRtree(boxes).query(geoms.to_numpy(), predicate="intersects")
    np.add.at(out, cell, shapely.area(shapely.intersection(geoms.to_numpy()[cell], pieces[box])))
    return out


def notes_for(mode, n_cells, n_tiles):
    if mode == "sample":
        return [
            "Golden Tile sample: 12 res 6 cells x 343 res 9 children = 4116 cells",
            "res 9 children approximate the res 6 hexagon (H3 is not exactly nested); the M1/M2 tile is the "
            "union of the res 6 hexagons, so a thin band of children may fall slightly outside it",
        ]
    return [
        f"Randstad prod: {n_cells} res 9 cells overlapping silver/aoi/randstad_land "
        f"(h3 contain=overlap), {n_tiles} res 5 processing tiles (config/randstad_tiles.yaml)",
        "every row has coverage_fraction > 0; cells on the coast or the AOI border are only partly land",
    ]


def main():
    desc, cells = universe()
    tiles = sorted({h3.cell_to_parent(c, TILE_RES) for c in cells})
    if RUN_MODE == "sample":
        cfg = {
            "name": "utrecht_golden_tile",
            "source": "common.tiles.golden_cells() -> h3.cell_to_children(res 9)",
            "res6_cells": desc["res6_cells"],
            "res9_count": len(cells),
            "res5_processing_tiles": tiles,
            "res9_cells": cells,
        }
        (ROOT / "config" / "golden_tile_cells.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    aoi = gpd.read_parquet(vector_path("aoi"))
    g = build_h3_cells(cells, aoi)
    assert g["h3_id"].is_unique and all(h3.is_valid_cell(c) and h3.get_resolution(c) == RES for c in g["h3_id"])
    out = OUT / "h3_cells"
    out.mkdir(parents=True, exist_ok=True)
    f = out / "h3_cells.parquet"
    g.to_parquet(f)
    union_area = g.geometry.union_all().area
    stats = {
        "rows": len(g), **({"res6_parents": len(desc["res6_cells"])} if RUN_MODE == "sample" else {}),
        "res5_tiles": len(tiles),
        "area_km2_sum": round(g["area_m2"].sum() / 1e6, 3),
        "area_km2_union": round(union_area / 1e6, 3),
        "cell_area_m2_min_max": [round(g["area_m2"].min(), 1), round(g["area_m2"].max(), 1)],
        "coverage_fraction_eq_1": int((g["coverage_fraction"] >= 0.9999).sum()),
        "coverage_fraction_eq_0": int((g["coverage_fraction"] <= 0.0001).sum()),
        "coverage_fraction_mean": round(float(g["coverage_fraction"].mean()), 4),
    }
    assert abs(stats["area_km2_sum"] - stats["area_km2_union"]) < 0.01, "cells overlap"
    checks = {"status": "PASS", "h3_valid_res9": "PASS", "unique_id": "PASS", "no_overlap": "PASS",
              "crs": "EPSG:28992"}
    if RUN_MODE == "prod":
        # the universe is "overlaps land" (selected in EPSG:4326); a sliver can round to ~0 in EPSG:28992
        checks["cells_with_coverage_fraction_0"] = stats["coverage_fraction_eq_0"]
    write_release(out, f, {
        "dataset_id": "gold/master/h3_cells", "owner_module": OWNER,
        "source_id": ("H3 v4 res 9 children of the Golden Tile res 6 cells" if RUN_MODE == "sample" else
                      "H3 v4 res 9 cells overlapping silver/aoi/randstad_land")
                     + "; coverage from silver/aoi/randstad_land",
        "crs": "EPSG:28992", "temporal_reference": "n/a (grid)", "retrieval_date": now_iso()[:10],
        "version": VERSION, "processing_version": PROCESSING_VERSION, "license": "CC BY 4.0 (AOI: PDOK/CBS)",
        "source_run_ids": {"aoi": source_run_ids().get("aoi")},
        "notes": notes_for(RUN_MODE, len(cells), len(tiles)) + [
            "area_m2 = hexagon area in EPSG:28992 (geometric, not h3.cell_area)",
            "coverage_fraction = share of the hexagon inside randstad_land (land only, large inland water removed)",
        ],
    }, {"dataset_id": "gold/master/h3_cells", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": checks, "stats": stats})
    print(stats)


if __name__ == "__main__":
    main()
