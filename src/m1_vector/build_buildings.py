"""Buildings from 3D BAG LOD1.3 (M1).

RUN_MODE: sample = Golden Tile, prod = Randstad land + 500 m (m1_utils.coverage_area).
Produces two release folders under <mode data>/out/  (<mode data> = data/m1 or data/m1/prod):
  bag3d_lod13_extract/  bronze extract: same rows, columns, CRS and Z as the source file
  buildings/            silver/vector/buildings (SCHEMA 1.2)

Input: data/m1/bronze/3dbag/3dbag-lod13.parquet (national file, shared by both modes, downloaded with resume
if missing).
Prod has millions of buildings, so the silver step works in chunks: every part goes to the chunk of its
identificatie (a hash), so all parts of one building are always in the same chunk and the dissolve per
building is the same as on the whole table. Sample uses one chunk (the same result as before).

Run from the repo root:
  sample:  .venv\\Scripts\\python.exe src\\m1_vector\\build_buildings.py
  prod:    $env:RUN_MODE="prod"; .venv\\Scripts\\python.exe src\\m1_vector\\build_buildings.py; Remove-Item Env:RUN_MODE
"""
import shutil
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import requests
import shapely

import m1_utils  # noqa: F401  (puts src/ on sys.path so that `common` can be imported)
from common.qa import qa_vector
from m1_utils import (DATA, MODE_DATA, OUT, OWNER, PROCESSING_VERSION, RUN_MODE, VERSION, coverage_area,
                      coverage_note, file_date, now_iso, write_release)

FILE_URL = "https://data.source.coop/cholmes/portolan-nl/tudelft/3dbag/3dbag-lod13.parquet"
PAGE_URL = "https://source.coop/cholmes/portolan-nl/tudelft/3dbag"
PAD_M = 50
N_CHUNKS = 1 if RUN_MODE == "sample" else 32
KEEP = ["identificatie", "height", "base_height", "bouwjaar", "status", "geom"]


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


def extract(src, raw, bounds):
    """Bronze extract: the rows of the national file whose bbox touches `bounds` (+50 m). Nothing cleaned.

    Kept if it already exists (delete the file to extract again), so a crash later does not repeat this step.
    """
    if raw.exists():
        print("extract already on disk:", raw.name, flush=True)
        return
    import duckdb

    xmin, ymin, xmax, ymax = bounds
    tmp = raw.with_suffix(".part.parquet")
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    t = time.time()
    con.execute(f"""
        COPY (
            SELECT * FROM read_parquet('{src.as_posix()}')
            WHERE ST_XMax(geom) >= {xmin - PAD_M} AND ST_XMin(geom) <= {xmax + PAD_M}
              AND ST_YMax(geom) >= {ymin - PAD_M} AND ST_YMin(geom) <= {ymax + PAD_M}
        ) TO '{tmp.as_posix()}' (FORMAT parquet, COMPRESSION zstd)
    """)
    con.close()
    tmp.replace(raw)
    print(f"extracted {raw.name} | {raw.stat().st_size / 1e6:.1f} MB | {time.time() - t:.0f} s", flush=True)


def split_into_chunks(raw, chunk_dir):
    """Pass 1: stream the extract and write every part to chunk_<k> with k = crc32(identificatie) % N_CHUNKS."""
    if chunk_dir.exists():
        shutil.rmtree(chunk_dir)              # never mix chunks of an older run
    chunk_dir.mkdir(parents=True)
    writers = {}
    try:
        for batch in pq.ParquetFile(raw).iter_batches(batch_size=200_000, columns=KEEP):
            ids = batch.column("identificatie").to_pylist()
            k = np.fromiter((zlib.crc32(str(i).encode()) % N_CHUNKS for i in ids), dtype=np.int64, count=len(ids))
            for c in np.unique(k):
                sub = batch.filter(pa.array(k == c))
                if c not in writers:
                    writers[c] = pq.ParquetWriter(chunk_dir / f"chunk_{c:02d}.parquet", sub.schema)
                writers[c].write_batch(sub)
    finally:
        for w in writers.values():
            w.close()
    return sorted(chunk_dir.glob("chunk_*.parquet"))


def polygonal(geoms):
    """Keep only the polygon parts of every geometry (make_valid can return a GeometryCollection with lines
    or points next to the polygon). A geometry with no polygon part becomes empty."""
    out = []
    for g in geoms:
        if g is None or g.is_empty or g.geom_type in ("Polygon", "MultiPolygon"):
            out.append(g)
            continue
        polys = [p for p in shapely.get_parts(g) if p.geom_type in ("Polygon", "MultiPolygon")]
        out.append(shapely.union_all(polys) if polys else shapely.Polygon())
    return out


def process_chunk(path, area, source_version):
    """Pass 2 for one chunk: 2D, EPSG:28992, keep parts touching the area, repair, one row per building."""
    df = pq.read_table(path).to_pandas()
    geoms = shapely.from_wkb([bytes(x) for x in df.pop("geom")])
    parts = gpd.GeoDataFrame(df, geometry=geoms, crs="EPSG:7415")
    parts["geometry"] = parts.geometry.force_2d()
    parts = parts.to_crs(28992)
    parts = parts[parts.intersects(area)].copy()
    st = {"parts": int(len(parts)), "repaired": int((~parts.geometry.is_valid).sum())}
    parts["geometry"] = gpd.GeoSeries(polygonal(parts.geometry.make_valid()), index=parts.index, crs=28992)
    empty = parts.geometry.is_empty
    st["no_polygon_part_dropped"] = int(empty.sum())
    parts = parts[~empty]

    # one row per building: highest part, lowest ground
    dup = parts["identificatie"].duplicated(keep=False)
    multi = parts[dup].dissolve(
        by="identificatie",
        aggfunc={"height": "max", "base_height": "min", "bouwjaar": "first", "status": "first"},
    ).reset_index()
    b = gpd.GeoDataFrame(pd.concat([parts[~dup], multi], ignore_index=True), geometry="geometry", crs=28992)
    b["geometry"] = gpd.GeoSeries(polygonal(b.geometry), index=b.index, crs=28992)
    assert b.geom_type.isin(["Polygon", "MultiPolygon"]).all(), "non-polygon building geometry left"

    # contract table (SCHEMA 1.2); height is relative to the ground in LOD1.3
    st["height_nan"] = int(b["height"].isna().sum())
    st["clipped"] = int((b["height"] < 0).sum())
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
    return g, st


def main():
    src = DATA / "bronze" / "3dbag" / "3dbag-lod13.parquet"
    download_3dbag(src)
    download_date = file_date(src)
    source_version = "3dbag_lod13_" + download_date[:7]       # no version tag is published: month of download (M0 rule)
    source_id = ("3D BAG LOD1.3 GeoParquet (TU Delft 3D geoinformation / 3DGI), "
                 f"source.coop mirror: {FILE_URL}")
    temporal = f"snapshot downloaded {download_date}; the source publishes no release date or version tag"

    area = coverage_area()
    shapely.prepare(area)                     # much faster intersects against the long Randstad outline
    print(f"run mode: {RUN_MODE} | area km2: {round(area.area / 1e6)} | chunks: {N_CHUNKS} | output: {OUT}",
          flush=True)

    # ---- 1) bronze: raw extract (nothing cleaned) -------------------------------------------------
    raw_dir = OUT / "bag3d_lod13_extract"
    raw_dir.mkdir(parents=True, exist_ok=True)
    name = "utrecht_golden_tile" if RUN_MODE == "sample" else "randstad"
    raw = raw_dir / f"bag3d_lod13_{name}_extract.parquet"
    extract(src, raw, area.bounds)
    pf = pq.ParquetFile(raw)
    n_raw, n_cols = pf.metadata.num_rows, pf.metadata.num_columns
    first = next(pf.iter_batches(batch_size=1000, columns=["geom"]))
    has_z = bool(shapely.has_z(shapely.from_wkb([bytes(x) for x in first.column("geom").to_pylist()])).any())
    print(f"raw extract: {n_raw} parts | {raw.stat().st_size / 1e6:.1f} MB | Z: {has_z}", flush=True)
    scope = ("SAMPLE EXTRACT: rows of the national file 3dbag-lod13.parquet (747 MiB) whose bounding box touches "
             "the Utrecht Golden Tile bbox (+50 m)") if RUN_MODE == "sample" else (
             "PROD EXTRACT: rows of the national file 3dbag-lod13.parquet (747 MiB) whose bounding box touches "
             "the bbox of Randstad land + 500 m (+50 m)")
    b_product = {
        "dataset_id": "bronze/bag3d_lod13", "owner_module": OWNER, "source_id": source_id,
        "crs": "EPSG:7415", "temporal_reference": temporal, "retrieval_date": download_date,
        "version": VERSION, "processing_version": "raw_extract", "license": "CC BY 4.0",
        "notes": [
            scope,
            "same columns, values, CRS and Z as the source; nothing cleaned",
            "the national file is not uploaded from the laptop; it will be uploaded from the Azure VM at prod",
            f"download page: {PAGE_URL}",
        ],
    }
    b_qa = {
        "dataset_id": "bronze/bag3d_lod13", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {"crs": "EPSG:7415 (RD New + NAP height)", "has_z": has_z},
        "stats": {"rows": int(n_raw), "columns": int(n_cols)},
        "notes": ["raw data: not cleaned, silver QA rules do not apply"],
    }
    write_release(raw_dir, raw, b_product, b_qa)

    # ---- 2) silver: clean, chunk by chunk ---------------------------------------------------------
    t = time.time()
    chunk_dir = MODE_DATA / "work" / "buildings_chunks"
    chunks = split_into_chunks(raw, chunk_dir)
    print(f"split into {len(chunks)} chunks | {time.time() - t:.0f} s", flush=True)
    results, tot = [], {"parts": 0, "repaired": 0, "no_polygon_part_dropped": 0, "height_nan": 0, "clipped": 0}
    for i, path in enumerate(chunks, 1):
        g_part, st = process_chunk(path, area, source_version)
        results.append(g_part)
        for k in tot:
            tot[k] += st[k]
        print(f"chunk {i}/{len(chunks)}: {st['parts']} parts -> {len(g_part)} buildings", flush=True)
    g = gpd.GeoDataFrame(pd.concat(results, ignore_index=True), geometry="geometry", crs=28992)
    del results
    shutil.rmtree(chunk_dir, ignore_errors=True)
    print("parts in the area:", tot["parts"], "| repaired geometries:", tot["repaired"],
          "| buildings:", len(g), "|", round(time.time() - t), "s", flush=True)

    qa = qa_vector(g, "buildings", "identificatie")
    n_multi = int((g.geom_type == "MultiPolygon").sum())
    share_aoi = round(float(g.intersects(area).mean()), 4)
    assert share_aoi >= 0.99, "less than 99% of the buildings intersect the AOI"
    height_def = ("max(height) over building parts, clip(lower=0); representative LOD1.3 height, "
                  "not the highest roof point")
    print(qa, "| clipped:", tot["clipped"], "| NaN:", tot["height_nan"], "| MultiPolygon:", n_multi, flush=True)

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
            coverage_note(),
            f"{n_multi} MultiPolygon buildings kept as they are (M0 decision)",
            "invalid footprints repaired with make_valid; only their polygon parts are kept (lines or points that "
            "make_valid can add are dropped), so every geometry is Polygon or MultiPolygon",
        ],
    }
    qa_report = {
        "dataset_id": "silver/vector/buildings", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {**{k: qa[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]},
                   "share_intersecting_aoi": share_aoi},
        "stats": {
            "rows": qa["rows"], "source_parts_in_tile": tot["parts"], "repaired_geometries": tot["repaired"],
            "parts_without_polygon_dropped": tot["no_polygon_part_dropped"],
            "height_nan": tot["height_nan"], "height_clipped_to_zero": tot["clipped"],
            "multipolygon_buildings": n_multi,
            "height_m": {k: round(float(v), 2) for k, v in g["height_m"].describe().items()},
        },
        "notes": [height_def],
    }
    write_release(out, data_file, product, qa_report)
    print(f"saved: {out}", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
