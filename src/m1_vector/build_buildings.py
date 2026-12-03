"""Buildings for the Golden Tile from 3D BAG LOD1.3 (M1).

Produces two release folders under data/m1/out/:
  bag3d_lod13_extract/  bronze sample extract: same rows, columns, CRS and Z as the source file
  buildings/            silver/vector/buildings (SCHEMA 1.2)

Input: data/m1/bronze/3dbag/3dbag-lod13.parquet (national file, downloaded with resume if missing).
Run from the repo root:  .venv\\Scripts\\python.exe src\\m1_vector\\build_buildings.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import duckdb
import geopandas as gpd
import pandas as pd
import requests
import shapely

import m1_utils  # noqa: F401  (puts src/ on sys.path so that `common` can be imported)
from common.qa import qa_vector
from m1_utils import DATA, OUT, OWNER, PROCESSING_VERSION, VERSION, file_date, golden_tile, now_iso, write_release

FILE_URL = "https://data.source.coop/cholmes/portolan-nl/tudelft/3dbag/3dbag-lod13.parquet"
PAGE_URL = "https://source.coop/cholmes/portolan-nl/tudelft/3dbag"
PAD_M = 50


def download_3dbag(dest):
    """Download the national file once, with resume (about 783 MB)."""
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".parquet.part")
    total = int(requests.head(FILE_URL, allow_redirects=True, timeout=60).headers["Content-Length"])
    fails, last = 0, 0
    while True:
        have = part.stat().st_size if part.exists() else 0
        if have >= total:
            break
        try:
            with requests.get(FILE_URL, headers={"Range": f"bytes={have}-"}, stream=True, timeout=60) as r:
                r.raise_for_status()
                if r.status_code != 206:          # server ignored Range: start again
                    have = 0
                with open(part, "ab" if have else "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        have += len(chunk)
                        if have - last >= 50 << 20:
                            last = have
                            print(f"{have / 1e6:.0f}/{total / 1e6:.0f} MB", flush=True)
            fails = 0
        except requests.RequestException as e:
            fails += 1
            print("interrupted:", type(e).__name__, "| retry", fails, flush=True)
            if fails > 20:
                raise
            time.sleep(5)
    assert part.stat().st_size == total, "size mismatch"
    part.replace(dest)


def main():
    src = DATA / "bronze" / "3dbag" / "3dbag-lod13.parquet"
    download_3dbag(src)
    download_date = file_date(src)
    source_version = "3dbag_lod13_" + download_date[:7]       # no version tag is published: month of download (M0 rule)
    source_id = ("3D BAG LOD1.3 GeoParquet (TU Delft 3D geoinformation / 3DGI), "
                 f"source.coop mirror: {FILE_URL}")
    temporal = f"snapshot downloaded {download_date}; the source publishes no release date or version tag"

    tile = golden_tile()
    tile_union = tile.geometry.union_all()
    xmin, ymin, xmax, ymax = tile.total_bounds

    # ---- 1) bronze: raw sample extract (nothing cleaned) -------------------------------------------
    raw_dir = OUT / "bag3d_lod13_extract"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw = raw_dir / "bag3d_lod13_utrecht_golden_tile_extract.parquet"
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    t = time.time()
    con.execute(f"""
        COPY (
            SELECT * FROM read_parquet('{src.as_posix()}')
            WHERE ST_XMax(geom) >= {xmin - PAD_M} AND ST_XMin(geom) <= {xmax + PAD_M}
              AND ST_YMax(geom) >= {ymin - PAD_M} AND ST_YMin(geom) <= {ymax + PAD_M}
        ) TO '{raw.as_posix()}' (FORMAT parquet, COMPRESSION zstd)
    """)
    n_raw = con.execute(f"SELECT count(*) FROM read_parquet('{raw.as_posix()}')").fetchone()[0]
    raw_gdf = gpd.read_parquet(raw)
    print(f"raw extract: {n_raw} parts | {raw.stat().st_size / 1e6:.1f} MB | {time.time() - t:.0f} s | "
          f"Z: {bool(raw_gdf.geometry.has_z.any())}", flush=True)
    b_product = {
        "dataset_id": "bronze/bag3d_lod13", "owner_module": OWNER, "source_id": source_id,
        "crs": "EPSG:7415", "temporal_reference": temporal, "retrieval_date": download_date,
        "version": VERSION, "processing_version": "raw_extract", "license": "CC BY 4.0",
        "notes": [
            "SAMPLE EXTRACT: rows of the national file 3dbag-lod13.parquet (747 MiB) whose bounding box touches "
            "the Utrecht Golden Tile bbox (+50 m)",
            "same columns, values, CRS and Z as the source; nothing cleaned",
            "the national file is not uploaded from the laptop; it will be uploaded from the Azure VM at prod",
            f"download page: {PAGE_URL}",
        ],
    }
    b_qa = {
        "dataset_id": "bronze/bag3d_lod13", "generated_at": now_iso(), "run_mode": "sample",
        "checks": {"crs": "EPSG:7415 (RD New + NAP height)", "has_z": bool(raw_gdf.geometry.has_z.any())},
        "stats": {"rows": int(n_raw), "columns": int(len(raw_gdf.columns))},
        "notes": ["raw data: not cleaned, silver QA rules do not apply"],
    }
    write_release(raw_dir, raw, b_product, b_qa)

    # ---- 2) silver: clean, starting from the extract -----------------------------------------------
    df = con.execute(f"""
        SELECT identificatie, height, base_height, bouwjaar, status, ST_AsWKB(geom) AS wkb
        FROM read_parquet('{raw.as_posix()}')
    """).df()
    parts = gpd.GeoDataFrame(df.drop(columns="wkb"),
                             geometry=shapely.from_wkb([bytes(x) for x in df["wkb"]]), crs="EPSG:7415")
    parts["geometry"] = parts.geometry.force_2d()
    parts = parts.to_crs(28992)
    parts = parts[parts.intersects(tile_union)].copy()
    n_parts = len(parts)
    n_repaired = int((~parts.geometry.is_valid).sum())
    parts["geometry"] = parts.geometry.make_valid()
    print("parts in the tile:", n_parts, "| repaired geometries:", n_repaired, flush=True)

    # one row per building: highest part, lowest ground
    t = time.time()
    dup = parts["identificatie"].duplicated(keep=False)
    multi = parts[dup].dissolve(
        by="identificatie",
        aggfunc={"height": "max", "base_height": "min", "bouwjaar": "first", "status": "first"},
    ).reset_index()
    b = gpd.GeoDataFrame(pd.concat([parts[~dup], multi], ignore_index=True), geometry="geometry", crs=28992)
    print("buildings:", len(b), "| dissolve", round(time.time() - t), "s", flush=True)

    # contract table (SCHEMA 1.2); height is relative to the ground in LOD1.3
    n_nan = int(b["height"].isna().sum())
    n_clipped = int((b["height"] < 0).sum())
    year = pd.to_numeric(b["bouwjaar"], errors="coerce")
    assert year.dropna().between(-32768, 32767).all()
    g = gpd.GeoDataFrame(
        {
            "identificatie": b["identificatie"].astype(str),
            "height_m": b["height"].clip(lower=0).astype("float32"),
            "footprint_m2": b.geometry.area.astype("float32"),
            "bouwjaar": year.astype("Int16"),
            "pand_status": b["status"].astype("string"),
            "source_version": source_version,
        },
        geometry=b.geometry.values, crs=28992,
    )
    assert (g["footprint_m2"] > 0).all()

    qa = qa_vector(g, "buildings", "identificatie")
    n_multi = int((g.geom_type == "MultiPolygon").sum())
    share_aoi = round(float(g.intersects(tile_union).mean()), 4)
    assert share_aoi >= 0.99, "less than 99% of the buildings intersect the AOI"
    height_def = ("max(height) over building parts, clip(lower=0); representative LOD1.3 height, "
                  "not the highest roof point")
    print(qa, "| clipped:", n_clipped, "| NaN:", n_nan, "| MultiPolygon:", n_multi, flush=True)

    out = OUT / "buildings"
    out.mkdir(parents=True, exist_ok=True)
    data_file = out / "buildings.parquet"
    g.to_parquet(data_file)
    product = {
        "dataset_id": "silver/vector/buildings", "owner_module": OWNER, "source_id": source_id,
        "crs": "EPSG:28992", "temporal_reference": temporal, "retrieval_date": download_date,
        "version": VERSION, "processing_version": PROCESSING_VERSION, "license": "CC BY 4.0",
        "notes": [
            f"source_version = {source_version} (no version number on the download page: month of download)",
            f"download page: {PAGE_URL}",
            "height_m = max(height) over building parts, clip(lower=0): a representative LOD1.3 height, "
            "not the highest roof point (confirmed by M0)",
            "Golden Tile sample (12 contiguous H3 res 6 cells around Utrecht), not the full Randstad",
            f"{n_multi} MultiPolygon buildings kept as they are (M0 decision)",
        ],
    }
    qa_report = {
        "dataset_id": "silver/vector/buildings", "generated_at": now_iso(), "run_mode": "sample",
        "checks": {**{k: qa[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]},
                   "share_intersecting_aoi": share_aoi},
        "stats": {
            "rows": qa["rows"], "source_parts_in_tile": n_parts, "repaired_geometries": n_repaired,
            "height_nan": n_nan, "height_clipped_to_zero": n_clipped, "multipolygon_buildings": n_multi,
            "height_m": {k: round(float(v), 2) for k, v in g["height_m"].describe().items()},
        },
        "notes": [height_def],
    }
    write_release(out, data_file, product, qa_report)
    print("saved:", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
