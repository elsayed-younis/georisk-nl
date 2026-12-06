"""Shared helpers for M3 (H3 fusion): run mode, paths, inputs, cell universe, release files.

RUN_MODE (environment variable, as in M1/M2) chooses the stage:
  sample  Golden Tile (default): 4116 res 9 cells, inputs from silver/samples, outputs to gold/samples
  prod    full Randstad: res 9 cells overlapping silver/aoi/randstad_land (config/randstad_tiles.yaml),
          inputs from silver prod runs, outputs to gold/ (docs/m3_prod_design.md)
Sample paths are unchanged; prod keeps its own data folder (data/m3/prod) so the two never mix.
"""
import datetime
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

MODES = ("sample", "prod")
# .env may set RUN_MODE (as in .env.example); a value in the shell wins (no override), same as M2's config.py
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
RUN_MODE = os.getenv("RUN_MODE", "sample").strip().lower()
if RUN_MODE not in MODES:
    raise RuntimeError(f"RUN_MODE must be one of {MODES}, got {RUN_MODE!r}")

DATA = ROOT / "data" / "m3"          # sample: unchanged
if RUN_MODE == "prod":
    DATA = DATA / "prod"
IN = DATA / "in"            # inputs fetched from the lake (or copied from local builds)
OUT = DATA / "out"          # release folders
OWNER, VERSION, PROCESSING_VERSION = "M3", "v1", "m3_fusion_v1"
RES = 9                     # master table resolution (SCHEMA 3.1)
TILE_RES = 5                # processing tiles (config/randstad_tiles.yaml)
CRS = "EPSG:28992"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def inputs_cfg(mode=None):
    """Input pins for the run mode: top-level vector/raster = sample (Golden Tile), `prod:` = full Randstad."""
    cfg = yaml.safe_load((ROOT / "config" / "m3_inputs.yaml").read_text(encoding="utf-8"))
    return cfg["prod"] if (mode or RUN_MODE) == "prod" else {k: cfg[k] for k in ("vector", "raster")}


def vector_path(name):
    return IN / "vector" / name / inputs_cfg()["vector"][name]["file"]


def raster_path(name):
    return IN / "raster" / name / f"{name}.tif"


def unavailable_rasters(mode=None):
    """raster -> missing_reason for rasters the config declares unavailable (`unavailable: <reason>`, run_id null).

    A declared raster is an upstream product that does not exist for this run (source outage), stated on purpose
    in config/m3_inputs.yaml. Its master columns are NULL for every cell with that missing_reason. A raster that
    is merely absent (no declaration) still gives input_raster_not_available and an unpublishable table."""
    out = {}
    for name, v in inputs_cfg(mode)["raster"].items():
        reason = v.get("unavailable")
        if reason is None:
            continue
        if not isinstance(reason, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", reason):
            raise RuntimeError(f"config/m3_inputs.yaml raster {name}: unavailable must be a snake_case reason, "
                               f"got {reason!r}")
        if v.get("run_id"):
            raise RuntimeError(f"config/m3_inputs.yaml raster {name}: declared unavailable ({reason}) but pinned to "
                               f"run_id {v['run_id']}; keep one of the two")
        out[name] = reason
    return out


def source_run_ids():
    """dataset -> run_id actually used (read from the marker fetch_inputs.py wrote next to each file)."""
    out = {}
    for kind in ("vector", "raster"):
        for name in inputs_cfg()[kind]:
            marker = IN / kind / name / "_source.json"
            if marker.exists():
                out[name] = json.loads(marker.read_text(encoding="utf-8"))["run_id"]
    return out


def aoi_cells(aoi):
    """Every res 9 cell that overlaps the AOI land polygon (h3 contain="overlap").

    The land is unioned in its own CRS, where it is valid, and each polygon part goes to H3 on its own. Reprojected
    to WGS84 two of the four provinces are no longer valid polygons, and a union of invalid polygons gives a
    different result on different machines (GEOS on arm64 macOS vs x86-64 Linux: 102,982 vs 102,945 cells, both
    short of the 103,065 cells that intersect the land). Part by part there is nothing to union after the
    reprojection, so the result is the same everywhere and equals the geometric test in EPSG:28992."""
    import geopandas as gpd
    import h3

    land = aoi.geometry.union_all()
    parts = gpd.GeoSeries(list(getattr(land, "geoms", [land])), crs=aoi.crs).to_crs(4326)
    cells = set()
    for part in parts:
        shape = h3.geo_to_h3shape(part.__geo_interface__)
        cells.update(h3.h3shape_to_cells_experimental(shape, RES, contain="overlap"))
    return cells


def randstad_tiles_cfg():
    return yaml.safe_load((ROOT / "config" / "randstad_tiles.yaml").read_text(encoding="utf-8"))


def universe(mode=None):
    """Cells of the master table for the run mode -> (description dict, sorted res 9 cells).

    sample: res 9 children of the 12 Golden Tile res 6 cells (4116).
    prod:   res 9 cells overlapping silver/aoi/randstad_land; must match config/randstad_tiles.yaml
            (same rule as generate_tiles.py), otherwise the AOI run changed and the tiles must be regenerated.
    """
    import h3

    if (mode or RUN_MODE) == "sample":
        parents, cells = golden_cells_res9()
        return {"name": "utrecht_golden_tile", "res6_cells": parents}, cells
    import geopandas as gpd

    cells = sorted(aoi_cells(gpd.read_parquet(vector_path("aoi"))))
    cfg = randstad_tiles_cfg()
    tiles = sorted({h3.cell_to_parent(c, TILE_RES) for c in cells})
    if tiles != cfg["tiles_res5"] or len(cells) != cfg["res9_cells_overlapping_aoi"]:
        raise RuntimeError(f"AOI cells ({len(cells)} cells, {len(tiles)} tiles) do not match "
                           "config/randstad_tiles.yaml: re-run generate_tiles.py")
    return {"name": "randstad", "aoi_run_id": source_run_ids().get("aoi")}, cells


def golden_cells_res9():
    """Res 9 children of the 12 Golden Tile res 6 cells (common.tiles.golden_cells)."""
    import h3

    from common.tiles import golden_cells

    parents = golden_cells()
    return parents, sorted(c for p in parents for c in h3.cell_to_children(p, RES))


def cells_gdf(cells, crs=CRS):
    import geopandas as gpd
    import h3
    from shapely.geometry import Polygon

    polys = [Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(c)]) for c in cells]
    return gpd.GeoDataFrame({"h3_id": list(cells)}, geometry=polys, crs="EPSG:4326").to_crs(crs)


def write_release(folder, data_file, product, qa_report):
    folder = Path(folder)
    product = {**product, "checksum_sha256": sha256(data_file), "qa_report_ref": "qa_report.json"}
    (folder / "product.json").write_text(json.dumps(product, indent=2), encoding="utf-8")
    (folder / "qa_report.json").write_text(json.dumps(qa_report, indent=2, default=str), encoding="utf-8")
    return product
