"""Build the terrain columns + water flow paths for a set of H3 cells.

Outputs (in --out):
    terrain_columns.parquet      master_table terrain columns for these cells (QA + preview, not published)
    flow_paths.parquet           GeoParquet, EPSG:28992   -> gold/hydro/flow_paths
    flow_paths_4326.geojson      same, EPSG:4326, for M5 / MapLibre / deck.gl
    outlets.parquet              GeoParquet, EPSG:28992   -> gold/hydro/outlets
    product_*.json, qa_report.json

Example (golden tile, local files):
    python -m src.m3_fusion.run_terrain_flow --dtm dtm.tif --waterways waterways.parquet \
        --waterbodies waterbodies.parquet --cells golden --out out/ --dtm-run-id <run_id>

Add --publish to upload gold/hydro/flow_paths and gold/hydro/outlets with lake.publish (needs AZURE_SAS_GOLD).
RUN_MODE (default sample) decides gold/samples/hydro vs gold/hydro; prod also needs --confirm-prod, and inputs must be
published runs (not local:<sha> / unknown). Never overwrites: every publish is a new run_id.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import h3
import pandas as pd
import rasterio

from src.m3_fusion import hydro, terrain

PROCESSING_VERSION = "m3-terrain-flow-0.1.0"


def _cells(arg: str) -> list[str]:
    if arg == "golden":
        from src.common.tiles import golden_cells

        kids: set[str] = set()
        for c in golden_cells():
            kids |= set(h3.cell_to_children(c, terrain.H3_RES))
        return sorted(kids)
    p = Path(arg)
    if p.suffix == ".json":
        return sorted(json.loads(p.read_text()))
    return sorted(x.strip() for x in p.read_text().split() if x.strip())


def _read_vec(path: str | None):
    if not path:
        return None
    p = Path(path)
    gdf = gpd.read_parquet(p) if p.suffix == ".parquet" else gpd.read_file(p)
    return gdf.to_crs(28992) if gdf.crs is not None and gdf.crs.to_epsg() != 28992 else gdf


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _product(dataset_id: str, data_file: Path, source_runs: dict, notes: str, extra: dict) -> dict:
    return {
        "dataset_id": dataset_id,
        "owner_module": "m3",
        "source_id": source_runs,
        "crs": "EPSG:28992",
        "temporal_reference": "AHN DTM (see source run)",
        "retrieval_date": datetime.now(UTC).date().isoformat(),
        "version": "v1",
        "processing_version": PROCESSING_VERSION,
        "license": "CC BY 4.0 (AHN / derived)",
        "checksum_sha256": _sha(data_file),
        "qa_report_ref": "qa_report.json",
        "notes": notes,
        **extra,
    }


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dtm", required=True, help="DTM GeoTIFF, EPSG:28992, 5 m, nodata -9999")
    ap.add_argument("--waterways", help="M1 silver/water/waterways (LineString)")
    ap.add_argument("--waterbodies", help="M1 silver/water/waterbodies (Polygon)")
    ap.add_argument("--cells", default="golden", help="'golden', or a .json/.txt list of res-9 h3 ids")
    ap.add_argument("--out", required=True)
    ap.add_argument("--threshold-km2", type=float, default=hydro.HydroParams.threshold_km2)
    ap.add_argument("--burn-depth-m", type=float, default=hydro.HydroParams.burn_depth_m)
    ap.add_argument("--dtm-run-id", default="unknown")
    ap.add_argument("--waterways-run-id", default=None)
    ap.add_argument("--waterbodies-run-id", default=None)
    ap.add_argument("--skip-flow", action="store_true", help="terrain columns only (Part A)")
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--confirm-prod", action="store_true", help="required to publish with RUN_MODE=prod")
    a = ap.parse_args(argv)
    run_mode = os.getenv("RUN_MODE", "sample").strip().lower()
    if a.publish:
        if run_mode not in ("sample", "prod"):
            raise SystemExit(f"RUN_MODE must be sample or prod, got {run_mode!r}")
        if a.skip_flow:
            raise SystemExit("--publish needs the flow paths: drop --skip-flow")
        if run_mode == "prod" and not a.confirm_prod:
            raise SystemExit("RUN_MODE=prod publishes to gold/hydro (the production path): add --confirm-prod")
        used = [a.dtm_run_id, a.waterways_run_id] + ([a.waterbodies_run_id] if a.waterbodies else [])
        unpublished = [r for r in used if r is None or r == "unknown" or str(r).startswith("local:")]
        if unpublished:
            raise SystemExit(f"inputs {unpublished} are not published silver runs: publish them first")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with rasterio.open(a.dtm) as src:
        assert src.crs.to_epsg() == 28992, "DTM must be EPSG:28992"
        dem, tr, nodata = src.read(1), src.transform, src.nodata
    dem = dem.astype("float32")
    if nodata is not None and nodata != terrain.NODATA:
        dem[dem == nodata] = terrain.NODATA

    source_runs = {"dtm": a.dtm_run_id}
    if a.waterways:
        source_runs["waterways"] = a.waterways_run_id or "unknown"
    if a.waterbodies:                       # burned into the DTM as well, so it is an input like the waterways
        source_runs["waterbodies"] = a.waterbodies_run_id or "unknown"
    qa: dict = {"created_at": datetime.now(UTC).isoformat(), "run_mode": run_mode, "source_run_ids": source_runs}

    # ---- Part A: terrain columns ------------------------------------------------------
    cells = _cells(a.cells)
    tcols = terrain.build_terrain_columns(dem, tr, cells)
    tcols["source_run_ids"] = json.dumps(source_runs)
    qa["terrain"] = terrain.qa_terrain(tcols)
    tiled = terrain.terrain_stats_tiled(dem, tr, cells)
    mono = tcols[tiled.columns]
    pd.testing.assert_frame_equal(mono, tiled, check_exact=False, rtol=1e-6)
    qa["terrain"]["tiled_equals_monolithic"] = True
    assert qa["terrain"]["tiled_equals_monolithic"], "tiled != monolithic"
    tpath = out / "terrain_columns.parquet"
    tcols.to_parquet(tpath, index=False)
    files = [tpath]
    products = {
        "terrain_columns": _product(
            "gold/master/master_table#terrain", tpath, source_runs,
            "master_table terrain columns (same rules as build_master, SCHEMA 3.1); join on h3_id. "
            "Coverage-weighted DTM statistics (exactextract), not all_touched.",
            {"aggregation_method": terrain.AGGREGATION_METHODS},
        )
    }

    # ---- Part B: flow paths -------------------------------------------------------------
    if not a.skip_flow:
        params = hydro.HydroParams(threshold_km2=a.threshold_km2, burn_depth_m=a.burn_depth_m)
        res = hydro.build_flow_paths(dem, tr, _read_vec(a.waterways), _read_vec(a.waterbodies), params)
        fp, outlets = res["flow_paths"], res["outlets"]
        qa["flow_paths"] = {**hydro.qa_flow_paths(fp, outlets, raster_bounds=res["raster_bounds"],
                                                  pixel_m=abs(tr.a)), **res["stats"]}
        if not res["stats"]["burning_applied"]:
            qa["flow_paths"]["warning"] = "no waterways burned: paths follow bare terrain only"
        fpath, opath = out / "flow_paths.parquet", out / "outlets.parquet"
        fp.to_parquet(fpath, index=False)
        outlets.to_parquet(opath, index=False)
        gj = out / "flow_paths_4326.geojson"
        fp.to_crs(4326).to_file(gj, driver="GeoJSON")
        files += [fpath, opath, gj]
        note = ("Screening only. D8 (pysheds) on AHN DTM with nodata filled and M1 waterways burned "
                f"{params.burn_depth_m} m. Ignores pumps, weirs, culvert capacity and sewers: in polders "
                "this is gravity flow, not the managed water system. Lines are digitised in flow "
                "direction (first vertex upstream).")
        meta = {"params": params.as_dict(), "burning_applied": res["stats"]["burning_applied"],
                "display_hint": "vertical exaggeration x15-x30 (Randstad relief is only ~-7..+60 m)"}
        products["flow_paths"] = _product("gold/hydro/flow_paths", fpath, source_runs, note, meta)
        products["outlets"] = _product("gold/hydro/outlets", opath, source_runs, note, meta)

    for name, prod in products.items():
        p = out / f"product_{name}.json"
        p.write_text(json.dumps(prod, indent=2))
        files.append(p)
    qpath = out / "qa_report.json"
    qpath.write_text(json.dumps(qa, indent=2, default=str))
    files.append(qpath)

    if a.publish:
        from src.common import lake

        # terrain_columns.parquet is not published: the terrain columns are part of gold/master/master_table
        # (build_master.py, SCHEMA 3.1). Here they only feed the QA and the preview.
        # each run folder holds its data files, product.json and qa_report.json (repo convention)
        groups = {
            "hydro/flow_paths": ("flow_paths", ["flow_paths.parquet", "flow_paths_4326.geojson"]),
            "hydro/outlets": ("outlets", ["outlets.parquet"]),
        }
        assert qa["terrain"]["status"] == "PASS" and qa["flow_paths"]["status"] == "PASS", "QA not PASS"
        qa["published"] = {}
        for product, (name, names) in groups.items():
            stage = out / "publish" / name
            stage.mkdir(parents=True, exist_ok=True)
            for n in names:
                shutil.copy2(out / n, stage / n)
            shutil.copy2(out / f"product_{name}.json", stage / "product.json")
            shutil.copy2(qpath, stage / "qa_report.json")
            fs = [stage / n for n in names + ["product.json", "qa_report.json"]]
            m = lake.publish("gold", product, fs, owner="M3", run_mode=run_mode,
                             extra={"source_run_ids": source_runs, "processing_version": PROCESSING_VERSION})
            qa["published"][product] = m["prefix"]
        qpath.write_text(json.dumps(qa, indent=2, default=str))
    print(json.dumps(qa, indent=2, default=str))
    return qa


if __name__ == "__main__":
    main()
