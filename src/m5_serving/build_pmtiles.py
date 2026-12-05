import hashlib
import json
import os
import subprocess
from pathlib import Path

import geopandas as gpd
import pandas as pd
from dotenv import load_dotenv

from common.lake import get_container

load_dotenv(override=True)

ROOT = Path(__file__).resolve().parents[2]
RELEASE_PATH = ROOT / "release.json"
CACHE_DIR = ROOT / "outputs" / "m5_cache"
TILES_DIR = ROOT / "outputs" / "tiles"

BUILDINGS_PREFIX = "samples/vector/buildings/run_id=20261120T235825612Z-0acc/"

PG_HOST = os.getenv("POSTGRES_HOST", "postgis")
PG_PORT = os.getenv("POSTGRES_PORT", "5432")
PG_DB = os.getenv("POSTGRES_DB", "georisk")
PG_USER = os.getenv("API_READER_USER", "api_reader")
PG_PASS = os.getenv("API_READER_PASSWORD", "api_reader_dev_pw")

PG_DSN = f"PG:host={PG_HOST} port={PG_PORT} dbname={PG_DB} user={PG_USER} password={PG_PASS}"

CELLS_SQL = """
SELECT
    c.h3_id,
    s.livability_score,
    s.risk_class,
    s.flood_domain_score,
    (
        SELECT AVG(v) FROM (VALUES (s.lst_mean_c_score), (s.imperv_frac_score), (s.canopy_fraction_score)) AS t(v)
        WHERE v IS NOT NULL
    ) AS heat_domain_score,
    (
        SELECT AVG(v) FROM (VALUES (s.no2_ugm3_score), (s.pm25_ugm3_score)) AS t(v)
        WHERE v IS NOT NULL
    ) AS air_domain_score,
    (
        SELECT AVG(v) FROM (VALUES (s.svc_hospital_m_score), (s.pop_share_within_15min_score)) AS t(v)
        WHERE v IS NOT NULL
    ) AS access_domain_score,
    (
        SELECT AVG(v) FROM (VALUES (s.ndvi_mean_score), (s.green_m2_per_capita_score)) AS t(v)
        WHERE v IS NOT NULL
    ) AS green_domain_score,
    c.geom_4326
FROM cells c
JOIN scores s ON s.h3_id = c.h3_id
ORDER BY c.h3_id
"""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_cells_pmtiles() -> Path:
    TILES_DIR.mkdir(parents=True, exist_ok=True)
    out_path = TILES_DIR / "cells.pmtiles"
    if out_path.exists():
        out_path.unlink()

    cmd = [
        "ogr2ogr",
        "-f", "PMTiles",
        str(out_path),
        PG_DSN,
        "-sql", CELLS_SQL,
        "-nln", "cells",
        "-t_srs", "EPSG:4326",
        "-dsco", "MINZOOM=8",
        "-dsco", "MAXZOOM=14",
    ]
    subprocess.run(cmd, check=True)
    print(f"Generated {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    return out_path


def build_buildings_pmtiles() -> Path:
    TILES_DIR.mkdir(parents=True, exist_ok=True)
    b_dir = CACHE_DIR / "buildings" / "run_id=20261120T235825612Z-0acc"
    b_dir.mkdir(parents=True, exist_ok=True)
    b_parquet = b_dir / "buildings.parquet"
    manifest_path = b_dir / "_manifest.json"

    if not b_parquet.exists() or not manifest_path.exists():
        cc = get_container("silver")
        for blob in cc.list_blobs(name_starts_with=BUILDINGS_PREFIX):
            rel = blob.name[len(BUILDINGS_PREFIX):]
            if not rel:
                continue
            dest = b_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(dest, "wb") as f:
                f.write(cc.get_blob_client(blob.name).download_blob().readall())
            print(f"  downloaded silver: {rel}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        if _sha256(b_dir / entry["name"]) != entry["sha256"]:
            raise RuntimeError(f"Checksum mismatch for {entry['name']}")
    print("  silver buildings checksum OK")

    release = json.loads(RELEASE_PATH.read_text(encoding="utf-8"))
    bmap_info = release["products"]["building_cell_map"]
    scores_info = release["products"]["final_livability_table"]

    bmap = pd.read_parquet(CACHE_DIR / "building_cell_map" / f"run_id={bmap_info['run_id']}" / bmap_info["file"])
    scores = pd.read_parquet(
        CACHE_DIR / "final_livability_table" / f"run_id={scores_info['run_id']}" / scores_info["file"],
        columns=["h3_id", "risk_class", "livability_score"],
    )

    b_gdf = gpd.read_parquet(b_parquet)
    if b_gdf.crs is None:
        b_gdf = b_gdf.set_crs("EPSG:28992")

    # Join to Golden Tile cell ids + risk_class (clips to Golden Tile AOI)
    merged = b_gdf[["identificatie", "geometry"]].merge(bmap, on="identificatie", how="inner")
    merged = merged.merge(scores, on="h3_id", how="left")
    merged = merged.to_crs("EPSG:4326")

    tmp_gpkg = b_dir / "buildings_golden.gpkg"
    if tmp_gpkg.exists():
        tmp_gpkg.unlink()
    merged.to_file(tmp_gpkg, driver="GPKG", layer="buildings")

    out_path = TILES_DIR / "buildings.pmtiles"
    if out_path.exists():
        out_path.unlink()

    cmd = [
        "ogr2ogr",
        "-f", "PMTiles",
        str(out_path),
        str(tmp_gpkg),
        "-nln", "buildings",
        "-dsco", "MINZOOM=12",
        "-dsco", "MAXZOOM=15",
    ]
    subprocess.run(cmd, check=True)
    tmp_gpkg.unlink(missing_ok=True)
    print(f"Generated {out_path} ({out_path.stat().st_size / 1024:.1f} KB, {len(merged)} buildings)")
    return out_path


def main() -> None:
    build_cells_pmtiles()
    if os.getenv("AZURE_SAS_SILVER"):
        build_buildings_pmtiles()
    else:
        print("NOTE: AZURE_SAS_SILVER not set — skipping buildings.pmtiles.")


if __name__ == "__main__":
    main()