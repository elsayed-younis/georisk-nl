"""silver/vector/landuse from OpenStreetMap (M1, SCHEMA 1.8).

Area (RUN_MODE): sample = Golden Tile, prod = silver/aoi/randstad_land; both + config area.buffer_km.
Classes: config/services.yaml (landuse section).
Raw:    <mode data>/bronze/osm_landuse/m1_landuse.parquet (all OSM tags, kept and reused; delete it to download again)
Output: <mode data>/out/landuse/ (landuse.parquet, product.json, qa_report.json)
        <mode data> = data/m1 (sample) or data/m1/prod (prod)
Run from the repo root:
  sample:  .venv\\Scripts\\python.exe src\\m1_vector\\build_landuse.py
  prod:    RUN_MODE=prod .venv/bin/python src/m1_vector/build_landuse.py      (on the VM)
"""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geopandas as gpd
import pandas as pd
import shapely
import yaml

import m1_utils  # noqa: F401  (puts src/ on sys.path so that `common` can be imported)
import osm_utils
from common.qa import qa_vector
from m1_utils import (MODE_DATA, OUT, OWNER, PROCESSING_VERSION, ROOT, RUN_MODE, VERSION, area_note, file_date,
                      now_iso, write_release)

ODBL = "OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright)"
RAW = MODE_DATA / "bronze" / "osm_landuse"


def load_config():
    return yaml.safe_load((ROOT / "config" / "services.yaml").read_text(encoding="utf-8"))


def fetch_cached(poly, tags, ov):
    """Download once through osm_utils (pause + retries) and keep the raw result in bronze.

    The file is read back in both cases, so a fresh and a cached run see the same data. Object columns are
    stored as strings (parquet cannot store mixed objects); the (element, id) index is kept for osm_ids().
    """
    path = RAW / "m1_landuse.parquet"
    if not path.exists():
        RAW.mkdir(parents=True, exist_ok=True)
        g = osm_utils.fetch_features(poly, tags, ov["pause_s"], ov["retries"], ov["retry_wait_s"], "landuse").copy()
        for c in g.columns:
            if c != "geometry" and g[c].dtype == object:
                g[c] = g[c].astype("string")
        tmp = path.with_suffix(".part.parquet")
        g.to_parquet(tmp)
        tmp.replace(path)
        print(f"downloaded landuse: {len(g)} features -> {path.name}", flush=True)
    else:
        print(f"reusing {path.name} (delete it to download again)", flush=True)
    return gpd.read_parquet(path), path


def classify(g, classes):
    """First matching class wins; a polygon with any other landuse value becomes 'other'."""
    cls = pd.Series([None] * len(g), dtype="object")
    for name, rule in classes.items():
        for key, values in rule.items():
            if key in g.columns:
                m = cls.isna() & g[key].isin(values)
                cls[m] = name
    if "landuse" in g.columns:
        m = cls.isna() & g["landuse"].notna()
        cls[m] = "other"
    return cls


def polygonal(geoms):
    """Keep only polygon parts (make_valid can add lines or points in a GeometryCollection)."""
    out = []
    for g in geoms:
        if g is None or g.is_empty or g.geom_type in ("Polygon", "MultiPolygon"):
            out.append(g)
            continue
        polys = [p for p in shapely.get_parts(g) if p.geom_type in ("Polygon", "MultiPolygon")]
        out.append(shapely.union_all(polys) if polys else shapely.Polygon())
    return out


def main():
    cfg = load_config()
    ov = cfg["overpass"]
    osm_utils.setup(ov["timeout_s"])
    buffer_km = cfg["area"]["buffer_km"]
    poly, area_union = m1_utils.query_area(buffer_km)
    note_area = area_note(buffer_km)
    print(f"run mode: {RUN_MODE} | area with buffer km2: {round(area_union.area / 1e6)} | output: {OUT}", flush=True)

    # one Overpass request: every landuse=* plus the leisure=* values of the classes
    tags = {"landuse": True}
    for rule in cfg["landuse"]["classes"].values():
        for key, values in rule.items():
            if key != "landuse":
                tags.setdefault(key, set()).update(values)
    tags = {k: (v if v is True else sorted(v)) for k, v in tags.items()}
    raw, raw_path = fetch_cached(poly, tags, ov)
    snapshot = file_date(raw_path)          # OSM download date, not the build date

    g = raw.to_crs(28992)
    ids = osm_utils.osm_ids(raw)
    g, ids = g.reset_index(drop=True), ids.reset_index(drop=True)
    stats = {"osm_features": int(len(g))}
    cls = classify(g, cfg["landuse"]["classes"])
    is_poly = g.geom_type.isin(["Polygon", "MultiPolygon"])
    stats["not_polygon_dropped"] = int((cls.notna() & ~is_poly).sum())
    keep = cls.notna() & is_poly
    other_values = Counter(g.loc[keep & (cls == "other"), "landuse"].astype(str)).most_common(10)
    g, ids, cls = g[keep].reset_index(drop=True), ids[keep].reset_index(drop=True), cls[keep].reset_index(drop=True)

    shapes = gpd.GeoSeries(polygonal(g.geometry.force_2d().make_valid()), crs=28992)
    ok = ~shapes.is_empty
    stats["no_polygon_part_dropped"] = int((~ok).sum())
    shapely.prepare(area_union)
    inside = (ok & shapes.intersects(area_union)).to_numpy()
    stats["outside_area_dropped"] = int((ok.to_numpy() & ~inside).sum())
    out_gdf = gpd.GeoDataFrame(
        {"landuse_id": ids.astype("string"), "landuse_class": cls.astype("string")},
        geometry=shapes.to_numpy(), crs=28992,
    )
    out_gdf = out_gdf[inside].reset_index(drop=True)
    assert out_gdf.geom_type.isin(["Polygon", "MultiPolygon"]).all(), "non-polygon landuse geometry left"
    qa = qa_vector(out_gdf, "landuse", "landuse_id")
    area_km2 = (out_gdf.assign(a=out_gdf.area).groupby("landuse_class")["a"].sum() / 1e6).round(1).to_dict()
    stats.update({
        "rows": int(len(out_gdf)),
        "by_class": out_gdf["landuse_class"].value_counts().to_dict(),
        "area_km2_by_class": area_km2,
        "multipolygon": int((out_gdf.geom_type == "MultiPolygon").sum()),
        "most_common_values_in_other": other_values,
    })
    print(stats, flush=True)

    out = OUT / "landuse"
    out.mkdir(parents=True, exist_ok=True)
    data_file = out / "landuse.parquet"
    out_gdf.to_parquet(data_file)
    product = {
        "dataset_id": "silver/vector/landuse", "owner_module": OWNER,
        "source_id": "OpenStreetMap via the Overpass API: landuse=* and leisure=* (see config/services.yaml)",
        "crs": "EPSG:28992", "retrieval_date": snapshot,
        "temporal_reference": f"OpenStreetMap snapshot {snapshot} (Overpass API, osmnx)",
        "version": VERSION, "processing_version": PROCESSING_VERSION, "license": "ODbL 1.0",
        "notes": [
            "class definitions are in config/services.yaml (landuse section); " + ODBL,
            note_area,
            "raw Overpass result with all OSM tags kept in bronze (osm_landuse/m1_landuse.parquet)",
            "recreation comes from leisure=* (not from landuse=recreation_ground); any landuse value that is not "
            "listed in a class becomes 'other'",
            "a feature that matches several classes gets the first one in the order of the config",
            "invalid polygons repaired with make_valid; only their polygon parts are kept",
            f"{stats['multipolygon']} MultiPolygon features kept as they are (splitting would duplicate the PK)",
            "polygons are not clipped to the area and can overlap (OSM objects are not cut against each other)",
        ],
    }
    qa_report = {
        "dataset_id": "silver/vector/landuse", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {k: qa[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]},
        "stats": stats, "notes": [note_area],
    }
    write_release(out, data_file, product, qa_report)
    print(f"saved: {out}", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
