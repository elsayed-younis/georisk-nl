"""silver/vector/services (SCHEMA 1.4) and silver/vector/green_public (SCHEMA 1.9) from OpenStreetMap (M1).

Merged version: M3's build_services.py as the base, plus the M1 improvements.
  From M3: raw Overpass results kept in bronze and reused, snapshot date = download date,
           green_public clipped to the study area with overlaps removed (planar partition).
  From M1: every definition comes from config/services.yaml, Overpass requests go through
           osm_utils (pause + retries), hospital exclusions, duplicate removal,
           green_space = representative points of large parks / recreation grounds.

Area (RUN_MODE): sample = Golden Tile, prod = silver/aoi/randstad_land; both + config area.buffer_km.
Raw:    <mode data>/bronze/osm_services/m1_*.parquet (all OSM tags, nothing cleaned)
Output: <mode data>/out/services/ and <mode data>/out/green_public/
        <mode data> = data/m1 (sample) or data/m1/prod (prod)
Run from the repo root:
  sample:  .venv\\Scripts\\python.exe src\\m1_vector\\build_services.py
  prod:    $env:RUN_MODE="prod"; .venv\\Scripts\\python.exe src\\m1_vector\\build_services.py; Remove-Item Env:RUN_MODE
To download fresh OSM data, delete <mode data>/bronze/osm_services/m1_*.parquet first.
"""
import sys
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

RAW = MODE_DATA / "bronze" / "osm_services"
ODBL = "OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright)"


def load_config():
    return yaml.safe_load((ROOT / "config" / "services.yaml").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- raw OSM (bronze)

def fetch_cached(name, tags, label, poly, ov, used):
    """Download once through osm_utils (pause + retries) and keep the raw result in bronze.

    The file is read back from disk in both cases, so a fresh run and a cached run see exactly
    the same data. Object columns are stored as strings (parquet cannot store mixed objects);
    the index (OSM element/id) is kept as it is, because osm_utils.osm_ids() reads it.
    """
    path = RAW / f"m1_{name}.parquet"
    if not path.exists():
        RAW.mkdir(parents=True, exist_ok=True)
        g = osm_utils.fetch_features(poly, tags, ov["pause_s"], ov["retries"], ov["retry_wait_s"], label)
        g = g.copy()
        for c in g.columns:
            if c != "geometry" and g[c].dtype == object:
                g[c] = g[c].astype("string")
        g.to_parquet(path)
        print(f"downloaded {label}: {len(g)} features -> {path.name}", flush=True)
    else:
        print(f"reusing {path.name} (delete it to download again)", flush=True)
    used.append(path)
    return gpd.read_parquet(path)


def snapshot_of(paths):
    """OSM snapshot date = download date of the raw files used (latest one), not the build date."""
    return max(file_date(p) for p in paths)


# ---------------------------------------------------------------- green_public

def remove_overlaps(gr, order):
    """Planar partition (M3): no two rows overlap, so sum(area_m2) == dissolved green area.

    Rows are ranked by `order` (the green_public.types order in services.yaml), then by green_id.
    Each row keeps only the part not covered by a higher-ranked row, so the result does not
    depend on processing order and every square metre keeps exactly one green_id.
    """
    rank = {t: i for i, t in enumerate(order)}
    gr = gr.assign(_r=gr["green_type"].map(rank)).sort_values(["_r", "green_id"]).reset_index(drop=True)
    geoms = gr.geometry.values
    tree = shapely.STRtree(geoms)
    out = []
    for i, g in enumerate(geoms):
        cand = [j for j in tree.query(g, predicate="intersects") if j < i]
        if cand:
            g = shapely.difference(g, shapely.union_all(geoms[cand]))
        polys = [p for p in shapely.get_parts(shapely.make_valid(g)) if p.geom_type in ("Polygon", "MultiPolygon")]
        out.append(shapely.union_all(polys) if polys else shapely.Polygon())
    return gr.set_geometry(gpd.GeoSeries(out, crs=28992)).drop(columns="_r")


def build_green(raw, cfg, area_union):
    """OSM polygons -> green_public.

    Returns (contract table, clipped table before overlap removal with names, stats).
    The second table is used for the green_space service points.
    """
    g = raw.to_crs(28992)
    ids = osm_utils.osm_ids(raw)
    g, ids = g.reset_index(drop=True), ids.reset_index(drop=True)
    stats = {"osm_features": int(len(g))}

    # first matching type in services.yaml order wins (park > garden > recreation_ground > forest)
    gtype = pd.Series([None] * len(g), dtype="object")
    for t in cfg["types"]:
        if t["key"] in g.columns:
            m = gtype.isna() & (g[t["key"]] == t["value"])
            gtype[m] = t["type"]
    is_poly = g.geom_type.isin(["Polygon", "MultiPolygon"])
    stats["not_polygon_dropped"] = int((gtype.notna() & ~is_poly).sum())
    keep = gtype.notna() & is_poly
    if "access" in g.columns:
        private = g["access"].isin(cfg.get("exclude_access", []))
        stats["excluded_access_private"] = int((keep & private).sum())
        keep = keep & ~private
    g, ids, gtype = g[keep].reset_index(drop=True), ids[keep].reset_index(drop=True), gtype[keep].reset_index(drop=True)

    # clean, keep only polygon parts, clip to the study area
    shapes = g.geometry.force_2d().make_valid()
    shapes = gpd.GeoSeries(
        [shapely.union_all([p for p in shapely.get_parts(s) if p.geom_type in ("Polygon", "MultiPolygon")])
         for s in shapes], crs=28992)
    shapes = shapes.intersection(area_union)
    ok = ~shapes.is_empty & shapes.geom_type.isin(["Polygon", "MultiPolygon"]) & (shapes.area > 0)
    stats["outside_area_dropped"] = int((~ok).sum())

    work = gpd.GeoDataFrame(
        {
            "green_id": ids.astype("string"),
            "green_type": gtype.astype("string"),
            "name": g["name"].astype("string") if "name" in g.columns else pd.Series([pd.NA] * len(g), dtype="string"),
        },
        geometry=shapes.to_numpy(), crs=28992,
    )[ok.to_numpy()].reset_index(drop=True)
    work = work.drop_duplicates("green_id", keep="first").reset_index(drop=True)
    work["area_m2"] = work.geometry.area.astype("float32")

    area_before = float(work.geometry.area.sum())
    union_area = float(work.geometry.union_all().area)
    part = remove_overlaps(work, [t["type"] for t in cfg["types"]])
    n_before = len(part)
    part = part[~part.geometry.is_empty & (part.geometry.area > 0)].copy()
    part["area_m2"] = part.geometry.area.astype("float32")
    assert abs(part.geometry.area.sum() - union_area) < 1.0, "overlaps left after remove_overlaps"

    contract = part[["green_id", "green_type", "area_m2", "geometry"]].reset_index(drop=True)
    stats.update({
        "rows": int(len(contract)),
        "overlap_removed_km2": round((area_before - union_area) / 1e6, 4),
        "rows_fully_covered_by_higher_rank_dropped": int(n_before - len(part)),
        "sum_area_km2": round(float(contract["area_m2"].sum()) / 1e6, 4),
        "dissolved_union_km2": round(union_area / 1e6, 4),
        "by_type": contract["green_type"].value_counts().to_dict(),
        "area_km2_by_type": (contract.groupby("green_type")["area_m2"].sum() / 1e6).round(3).to_dict(),
        "geom_types": sorted(contract.geom_type.unique().tolist()),
    })
    return contract, work, stats


# ---------------------------------------------------------------- services

def build_services(cfg, fetched, green_work, area_union, snapshot):
    parts, svc_stats = [], {}
    for stype, d in cfg["services"].items():
        if "tags" not in d:
            continue
        ((key, value),) = d["tags"].items()
        feats = fetched[key]
        sub = feats[feats[key].isin(value if isinstance(value, list) else [value])]
        s = {"osm_features": int(len(sub))}
        sub, ex = osm_utils.apply_exclusions(sub, d.get("exclude"))
        s.update(ex)
        ids = osm_utils.osm_ids(sub)                      # read from the (element, id) index, before reprojecting
        points, outlines, dropped = osm_utils.to_points(sub.to_crs(28992), stype, ids)
        s["other_geometry_dropped"] = dropped
        points, dd = osm_utils.dedupe(points, outlines, cfg["dedupe"]["same_name_distance_m"])
        s.update(dd)
        keep = points.geometry.within(area_union)
        s["outside_area_dropped"] = int((~keep).sum())
        points = points[keep]
        s["rows"] = int(len(points))
        s["from_polygon"] = int(points["is_polygon"].sum())
        if s["rows"] == 0:
            raise SystemExit(f"no {stype} found: refusing to publish an incomplete product")
        # same id format as the version M3 already published: '<osm element>/<osm id>:<service_type>'
        points = points.assign(service_id=points["osm_key"] + ":" + stype)
        svc_stats[stype] = s
        parts.append(points[["service_id", "service_type", "name", "geometry"]])
        print(stype, s, flush=True)

    # green_space: representative points of large parks / recreation grounds (M0 decision).
    # Uses the clipped polygons BEFORE overlap removal, so a park's size is its own full area.
    gcfg = cfg["services"]["green_space"]
    gw = green_work
    if gcfg.get("types"):
        gw = gw[gw["green_type"].isin(gcfg["types"])]
    if gcfg.get("min_area_ha"):
        gw = gw[gw["area_m2"] >= gcfg["min_area_ha"] * 10000]
    gw = gw.reset_index(drop=True)
    gs = gpd.GeoDataFrame(
        {
            "service_id": (gw["green_id"] + ":green_space").to_numpy(),
            "service_type": "green_space",
            "name": gw["name"].to_numpy(),
        },
        geometry=gw.geometry.representative_point().to_numpy(), crs=28992,
    )
    if gs.empty:
        raise SystemExit("no green_space found: refusing to publish an incomplete product")
    svc_stats["green_space"] = {"rows": int(len(gs)), "from": "green_public", "types": gcfg.get("types"),
                                "min_area_ha": gcfg.get("min_area_ha"), "green_public_polygons": int(len(green_work))}

    allsvc = pd.concat(parts + [gs], ignore_index=True)
    svc = gpd.GeoDataFrame(
        {
            "service_id": allsvc["service_id"].astype("string"),
            "service_type": allsvc["service_type"].astype("string"),
            "name": allsvc["name"].astype("string"),
            "snapshot_date": [pd.Timestamp(snapshot).date()] * len(allsvc),
        },
        geometry=gpd.GeoSeries(allsvc.geometry.values, crs=28992).force_2d().values, crs=28992,
    )
    svc = svc[["service_id", "service_type", "name", "geometry", "snapshot_date"]].reset_index(drop=True)
    return svc, svc_stats


# ---------------------------------------------------------------- main

def main():
    cfg = load_config()
    ov = cfg["overpass"]
    osm_utils.setup(ov["timeout_s"])
    tile = m1_utils.study_area()
    poly, area = osm_utils.buffered_area(tile, cfg["area"]["buffer_km"])
    area_union = area.iloc[0]
    if RUN_MODE == "prod":
        # The Randstad outline follows the coast and has many thousands of vertices, which makes every Overpass
        # query long. Ask Overpass for a simpler shape that is slightly bigger (+500 m, then simplified by 250 m,
        # so it still covers the whole area); the results are clipped to the exact area further down.
        poly = gpd.GeoSeries([area_union.buffer(500).simplify(250)], crs=28992).to_crs(4326).iloc[0]
    print(f"run mode: {RUN_MODE} | area with buffer km2: {round(float(area_union.area / 1e6))} | "
          f"output: {OUT}", flush=True)

    # one Overpass request per OSM key (all values of that key together)
    by_key = {}
    for d in cfg["services"].values():
        if "tags" in d:
            ((key, value),) = d["tags"].items()
            by_key.setdefault(key, set()).update(value if isinstance(value, list) else [value])
    svc_files = []
    fetched = {key: fetch_cached(f"service_{key}", {key: sorted(v)}, f"{key}={sorted(v)}", poly, ov, svc_files)
               for key, v in by_key.items()}

    green_tags = {}
    for t in cfg["green_public"]["types"]:
        green_tags.setdefault(t["key"], set()).add(t["value"])
    green_files = []
    green_raw = fetch_cached("green_public", {k: sorted(v) for k, v in green_tags.items()}, "green_public",
                             poly, ov, green_files)

    green, green_work, green_stats = build_green(green_raw, cfg["green_public"], area_union)
    print("green_public:", green_stats, flush=True)
    qa_green = qa_vector(green, "green_public", "green_id")

    svc_snapshot = snapshot_of(svc_files + green_files)   # green_space points come from the green file
    svc, svc_stats = build_services(cfg, fetched, green_work, area_union, svc_snapshot)
    qa_svc = qa_vector(svc, "services", "service_id")
    print("services by type:", svc["service_type"].value_counts().to_dict(), flush=True)

    note_area = area_note(cfg["area"]["buffer_km"])
    raw_note = "raw Overpass results with all OSM tags kept in data/m1/bronze/osm_services/"

    def common(snapshot):
        return {"owner_module": OWNER, "crs": "EPSG:28992", "retrieval_date": str(snapshot),
                "temporal_reference": f"OpenStreetMap snapshot {snapshot} (Overpass API, osmnx)",
                "version": VERSION, "processing_version": PROCESSING_VERSION, "license": "ODbL 1.0"}

    # ---- services release
    h = svc_stats["hospital"]
    out = OUT / "services"
    out.mkdir(parents=True, exist_ok=True)
    f_svc = out / "services.parquet"
    svc.to_parquet(f_svc)
    product = {
        **common(svc_snapshot), "dataset_id": "silver/vector/services",
        "source_id": "OpenStreetMap via the Overpass API: amenity=hospital|school|pharmacy, "
                     f"shop={'|'.join(cfg['services']['grocery']['tags']['shop'])}; "
                     "green_space = representative points of silver/vector/green_public",
        "notes": [
            "definitions are in config/services.yaml; " + ODBL,
            note_area, raw_note,
            "service_id = '<osm element>/<osm id>:<service_type>' (same format as the earlier M3 release) "
            "so that one OSM object can be two services",
            "polygons are converted to one representative point (always inside the shape); duplicates of the same "
            "place are removed (a point inside a polygon of the same type, or the same name closer than "
            f"{cfg['dedupe']['same_name_distance_m']} m); counts are in qa_report.json",
            f"hospital: {h['osm_features']} OSM features; excluded "
            f"{h.get('excluded_by_speciality', 0)} by healthcare:speciality (forensic_psychiatry, mental), "
            f"{h.get('excluded_by_name', 0)} by name (Calamiteitenhospitaal) and "
            f"{h.get('excluded_by_emergency', 0)} with emergency=no (M0: the services must reflect real emergency care)",
            f"grocery = shop={'|'.join(cfg['services']['grocery']['tags']['shop'])} (M0: daily access, so small shops count too)",
            f"green_space = representative points of green_public polygons of type {cfg['services']['green_space'].get('types')} "
            f"with area >= {cfg['services']['green_space'].get('min_area_ha')} ha (M0 decision); "
            "forests and gardens stay only in green_public",
        ],
    }
    qa_report = {
        "dataset_id": "silver/vector/services", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {k: qa_svc[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]},
        "stats": {"rows": qa_svc["rows"], "by_type": svc_stats},
        "notes": [note_area],
    }
    write_release(out, f_svc, product, qa_report)

    # ---- green_public release
    green_snapshot = snapshot_of(green_files)
    out = OUT / "green_public"
    out.mkdir(parents=True, exist_ok=True)
    f_green = out / "green_public.parquet"
    green.to_parquet(f_green)
    product = {
        **common(green_snapshot), "dataset_id": "silver/vector/green_public",
        "source_id": "OpenStreetMap via the Overpass API: "
                     + "|".join(f"{t['key']}={t['value']}" for t in cfg["green_public"]["types"])
                     + " (access != private)",
        "notes": [
            "definitions are in config/services.yaml; " + ODBL,
            note_area, raw_note,
            "OSM features with access=private are excluded (SCHEMA 1.9); a feature with several tags gets the "
            "first matching type in the order " + ", ".join(dict.fromkeys(t["type"] for t in cfg["green_public"]["types"])),
            "polygons clipped to the study area; area_m2 is the area after clipping and overlap removal",
            "overlaps removed (planar partition): where polygons overlap, the area goes to the highest rank "
            "(then lowest green_id); sum(area_m2) equals the dissolved green area, so areas can be summed "
            "without double counting",
        ] + ([
            "supersedes run 20261126T022201464Z-190f, whose polygons overlapped (5.62 km2 double counted)",
        ] if RUN_MODE == "sample" else []) + [
            "leisure=garden includes public gardens only when not tagged private; untagged private gardens "
            "may remain (OSM tagging limit)",
        ],
    }
    qa_report = {
        "dataset_id": "silver/vector/green_public", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {k: qa_green[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]},
        "stats": green_stats,
        "notes": [note_area],
    }
    write_release(out, f_green, product, qa_report)
    print(f"saved: {OUT / 'services'} and {OUT / 'green_public'}")


if __name__ == "__main__":
    main()
