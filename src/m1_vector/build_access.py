"""silver/network/road_graph (road_graph_drive, SCHEMA 1.5) and silver/access/hospital_drive (SCHEMA 1.6).

Graph: OSM drive network for the study area + buffer (config/services.yaml area.buffer_km, = aoi.yaml
buffer_km_for_networks). RUN_MODE: sample = Golden Tile, prod = silver/aoi/randstad_land (M3 decision D2).
Speeds: OSM maxspeed where tagged, otherwise the mean maxspeed of the same highway class (osmnx).
Access: drive time from each CBS 100 m square centroid (silver/vector/population_100m) to the nearest
hospital (silver/vector/services, service_type = hospital), multi-source Dijkstra on travel_time_s.

Needs: <mode data>/out/population_100m and <mode data>/out/services (run build_population.py, build_services.py
in the same RUN_MODE first). <mode data> = data/m1 (sample) or data/m1/prod (prod).
Output: <mode data>/out/road_graph_drive/ and <mode data>/out/hospital_drive/
Run from the repo root:
  sample:  .venv\\Scripts\\python.exe src\\m1_vector\\build_access.py
  prod:    $env:RUN_MODE="prod"; .venv\\Scripts\\python.exe src\\m1_vector\\build_access.py; Remove-Item Env:RUN_MODE
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geopandas as gpd
import networkx as nx
import numpy as np
import osmnx as ox
import pandas as pd
import yaml
from scipy.spatial import cKDTree

import m1_utils  # noqa: F401  (puts src/ on sys.path so that `common` can be imported)
from m1_utils import (MODE_DATA, OUT, OWNER, PROCESSING_VERSION, ROOT, RUN_MODE, VERSION, area_note, file_date,
                      now_iso, sha256, write_release)

SNAP_MAX_M = 300          # SCHEMA 1.6: reachable = false if snap_dist_m > 300
LIMIT_S = 900             # SCHEMA 1.6: within_15min = travel_time_s <= 900
RAW = MODE_DATA / "bronze" / "osm_network"


def load_graph(area_wgs):
    raw = RAW / "drive_raw.graphml"
    if raw.exists():
        return ox.load_graphml(raw)
    RAW.mkdir(parents=True, exist_ok=True)
    G = ox.graph_from_polygon(area_wgs, network_type="drive", simplify=True, retain_all=False)
    ox.save_graphml(G, raw)
    return G


def main():
    # build_services.py no longer has BUFFER_M / study_area() (PR #22): the area now comes from m1_utils
    # and the buffer from config/services.yaml, the same values build_services.py uses
    cfg = yaml.safe_load((ROOT / "config" / "services.yaml").read_text(encoding="utf-8"))
    buffer_km = cfg["area"]["buffer_km"]
    area_wgs, area_rd = m1_utils.query_area(buffer_km)
    note_area = area_note(buffer_km)
    print(f"run mode: {RUN_MODE} | area with buffer km2: {round(area_rd.area / 1e6)} | output: {OUT}", flush=True)
    G = load_graph(area_wgs)
    snapshot = file_date(RAW / "drive_raw.graphml")      # OSM download date, not the build date
    G = ox.add_edge_speeds(G)          # speed_kph: maxspeed, else mean of the highway class
    G = ox.add_edge_travel_times(G)    # travel_time (s)
    G = ox.project_graph(G, to_crs="EPSG:28992")
    n_imputed = 0
    for _, _, d in G.edges(data=True):
        d["length_m"] = float(d["length"])
        d["speed_kmh"] = float(d["speed_kph"])
        d["travel_time_s"] = float(d["travel_time"])
        d["mode"] = "drive"
        n_imputed += "maxspeed" not in d

    out_g = OUT / "road_graph_drive"
    out_g.mkdir(parents=True, exist_ok=True)
    gfile = out_g / "road_graph_drive.graphml"
    ox.save_graphml(G, gfile)
    g_stats = {
        "nodes": G.number_of_nodes(), "edges": G.number_of_edges(),
        "edges_speed_imputed_from_highway_class": n_imputed,
        "total_length_km": round(sum(d["length_m"] for _, _, d in G.edges(data=True)) / 1000, 1),
        "crs": str(G.graph["crs"]),
        "strongly_connected_components": nx.number_strongly_connected_components(G),
    }
    write_release(out_g, gfile, {
        "dataset_id": "silver/network/road_graph", "owner_module": OWNER,
        "source_id": f"OpenStreetMap via Overpass API (osmnx {ox.__version__}, network_type=drive)",
        "crs": "EPSG:28992", "temporal_reference": f"OSM snapshot {snapshot}", "retrieval_date": snapshot,
        "version": VERSION, "processing_version": PROCESSING_VERSION, "license": "ODbL 1.0",
        "notes": [
            "file road_graph_drive.graphml (networkx MultiDiGraph, osmnx GraphML); road_graph_walk not built "
            "in this stage (not used by M3 master_table)",
            note_area,
            "edge attributes: length_m, speed_kmh, travel_time_s, mode (+ original OSM tags)",
            "speed_kmh = OSM maxspeed if tagged, otherwise the mean tagged maxspeed of the same highway class "
            "(osmnx add_edge_speeds); free-flow, no congestion",
        ],
    }, {"dataset_id": "silver/network/road_graph", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {"status": "PASS", "crs": "EPSG:28992"}, "stats": g_stats})
    print("graph:", g_stats, flush=True)

    # ---- hospital_drive ----------------------------------------------------------------------------
    pop = gpd.read_parquet(OUT / "population_100m" / "population_100m.parquet")
    svc = gpd.read_parquet(OUT / "services" / "services.parquet")
    hosp = svc[svc["service_type"] == "hospital"]
    assert len(hosp) > 0, "no hospitals"

    nodes = ox.graph_to_gdfs(G, edges=False)[["x", "y"]]
    tree = cKDTree(nodes[["x", "y"]].to_numpy())
    node_ids = nodes.index.to_numpy()

    cen = pop.geometry.centroid
    snap_d, snap_i = tree.query(np.c_[cen.x, cen.y])
    h_d, h_i = tree.query(np.c_[hosp.geometry.x, hosp.geometry.y])
    h_nodes = set(node_ids[h_i[h_d <= SNAP_MAX_M]])
    assert h_nodes, "no hospital within 300 m of the network"

    # travel time from every node TO the nearest hospital: Dijkstra from hospitals on the reversed graph
    dist = nx.multi_source_dijkstra_path_length(G.reverse(copy=False), h_nodes, weight="travel_time_s")
    t = np.array([dist.get(n, np.nan) for n in node_ids[snap_i]], dtype="float64")
    reachable = (snap_d <= SNAP_MAX_M) & np.isfinite(t)
    t = np.where(reachable, t, np.nan)

    acc = pd.DataFrame({
        "grid_id": pop["grid_id"].astype(str).values,
        "travel_time_s": t.astype("float32"),
        "snap_dist_m": snap_d.astype("float32"),
        "reachable": reachable,
        "within_15min": reachable & (t <= LIMIT_S),
    })
    assert acc["grid_id"].is_unique
    out_a = OUT / "hospital_drive"
    out_a.mkdir(parents=True, exist_ok=True)
    afile = out_a / "hospital_drive.parquet"
    acc.to_parquet(afile, index=False)
    a_stats = {
        "rows": int(len(acc)),
        "hospitals_used": int(len(h_nodes)), "hospitals_total": int(len(hosp)),
        "reachable": int(acc["reachable"].sum()),
        "unreachable_snap_gt_300m": int((snap_d > SNAP_MAX_M).sum()),
        "unreachable_no_path": int(((snap_d <= SNAP_MAX_M) & ~np.isfinite(
            np.array([dist.get(n, np.nan) for n in node_ids[snap_i]]))).sum()),
        "within_15min": int(acc["within_15min"].sum()),
        "travel_time_s_p50": round(float(np.nanmedian(t)), 1),
        "travel_time_s_p95": round(float(np.nanpercentile(t, 95)), 1),
        "travel_time_s_max": round(float(np.nanmax(t)), 1),
    }
    write_release(out_a, afile, {
        "dataset_id": "silver/access/hospital_drive", "owner_module": OWNER,
        "source_id": "silver/vector/population_100m (origins) + silver/vector/services hospital (destinations) "
                     "+ silver/network/road_graph road_graph_drive",
        "crs": "EPSG:28992", "temporal_reference": f"OSM snapshot {snapshot}; CBS 100 m 2024",
        "retrieval_date": snapshot, "version": VERSION, "processing_version": PROCESSING_VERSION,
        "license": "ODbL 1.0 (OSM) + CC BY 4.0 (CBS)",
        "notes": [
            "origin = centroid of the CBS 100 m square, snapped to the nearest graph node (straight line)",
            "destination = hospital point snapped to its nearest graph node; hospitals > 300 m from the "
            "network are ignored",
            "travel_time_s = free-flow network time node to node; snap distance not converted to time",
            f"reachable = false if snap_dist_m > {SNAP_MAX_M} or no directed path; then travel_time_s = NaN",
            f"within_15min = reachable and travel_time_s <= {LIMIT_S}",
            f"only hospitals inside the study area + {buffer_km} km are considered (edge cells may be slightly "
            "pessimistic)",
            f"input checksums: graph {sha256(gfile)[:12]}, population "
            f"{json.loads((OUT / 'population_100m' / 'product.json').read_text())['checksum_sha256'][:12]}",
        ],
    }, {"dataset_id": "silver/access/hospital_drive", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {"status": "PASS", "unique_id": "PASS", "rows_equal_population_100m": len(acc) == len(pop)},
        "stats": a_stats})
    print("hospital_drive:", a_stats, flush=True)


if __name__ == "__main__":
    main()
