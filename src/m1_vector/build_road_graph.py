"""silver/network/road_graph: road_graph_drive and road_graph_walk from OpenStreetMap (M1, SCHEMA 1.5).

Area (RUN_MODE): sample = Golden Tile, prod = silver/aoi/randstad_land; both + config area.buffer_km.
Settings: config/services.yaml (road_graph section).
Each graph is a networkx MultiDiGraph projected to EPSG:28992, saved as GraphML (M0: never pickle),
whose edges have exactly length_m, speed_kmh, travel_time_s and mode.
Output: <mode data>/out/road_graph/ (two graph files, product.json, qa_report.json)
        <mode data> = data/m1 (sample) or data/m1/prod (prod: set $env:RUN_MODE="prod" first)

Run from the repo root (the walk graph is much bigger than the drive graph):
    .venv\\Scripts\\python.exe src\\m1_vector\\build_road_graph.py
    .venv\\Scripts\\python.exe src\\m1_vector\\build_road_graph.py --only drive
"""
import argparse
import datetime
import gc
import hashlib
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import networkx as nx
import yaml
from pyproj import CRS

import m1_utils  # noqa: F401  (puts src/ on sys.path so that `common` can be imported)
import osm_utils
from m1_utils import OUT, OWNER, PROCESSING_VERSION, ROOT, RUN_MODE, VERSION, area_note, now_iso, sha256, write_release

ODBL = "OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright)"


def load_config():
    return yaml.safe_load((ROOT / "config" / "services.yaml").read_text(encoding="utf-8"))


def download_graph(poly, mode, ov):
    """ox.graph_from_polygon with retries; finished Overpass pieces stay in the local cache."""
    import osmnx as ox

    for attempt in range(1, ov["retries"] + 1):
        try:
            t = time.time()
            G = ox.graph_from_polygon(poly, network_type=mode, simplify=True, retain_all=False)
            print(f"[overpass] {mode} graph: {len(G.nodes)} nodes, {len(G.edges)} edges | {time.time() - t:.0f} s",
                  flush=True)
            time.sleep(ov["pause_s"])
            return G
        except Exception as e:
            wait = ov["retry_wait_s"] * attempt
            print(f"[overpass] {mode}: attempt {attempt}/{ov['retries']} failed: {type(e).__name__} "
                  f"{str(e)[:150]} | waiting {wait} s", flush=True)
            time.sleep(wait)
    raise SystemExit(f"Overpass failed for the {mode} graph: stopped. Run again later (the cache keeps finished pieces).")


def add_travel_times(G, mode, rc):
    """drive: speeds from maxspeed (missing ones imputed by osmnx, then the fallback); walk: one constant speed."""
    import osmnx as ox

    if mode == "drive":
        G = ox.routing.add_edge_speeds(G, fallback=rc["drive"]["fallback_speed_kmh"])
        G = ox.routing.add_edge_travel_times(G)
    else:
        kmh = rc["walk"]["speed_kmh"]
        for _, _, d in G.edges(data=True):
            d["speed_kph"] = kmh
            d["travel_time"] = d["length"] / (kmh * 1000 / 3600)
    return G


def finalize(G, mode):
    """Project to EPSG:28992 and keep only the contract attributes on the edges."""
    import osmnx as ox

    highway = Counter()
    for _, _, d in G.edges(data=True):
        h = d.get("highway")
        highway[str(h[0] if isinstance(h, list) else h)] += 1
    Gp = ox.projection.project_graph(G, to_crs="EPSG:28992")
    for _, _, d in Gp.edges(data=True):
        new = {"length_m": float(d["length"]), "speed_kmh": float(d["speed_kph"]),
               "travel_time_s": float(d["travel_time"]), "mode": mode}
        d.clear()
        d.update(new)
    Gp.graph["name"] = f"road_graph_{mode}"
    Gp.graph["mode"] = mode
    return Gp, dict(highway.most_common(8))


def check(Gp, mode):
    """Checks of the graph itself (qa_vector is for tables); returns the statistics for qa_report.json."""
    assert CRS.from_user_input(Gp.graph["crs"]).to_epsg() == 28992, "graph is not in EPSG:28992"
    assert len(Gp.nodes) > 0 and len(Gp.edges) > 0, "empty graph"
    lengths, speeds, times = [], [], []
    for _, _, d in Gp.edges(data=True):
        assert set(d) == {"length_m", "speed_kmh", "travel_time_s", "mode"}, f"unexpected edge attributes {set(d)}"
        lengths.append(d["length_m"])
        speeds.append(d["speed_kmh"])
        times.append(d["travel_time_s"])
    assert min(lengths) >= 0 and min(times) >= 0 and min(speeds) > 0, "negative or zero values"
    biggest = max(nx.strongly_connected_components(Gp), key=len)
    return {
        "nodes": int(len(Gp.nodes)), "edges": int(len(Gp.edges)),
        "total_length_km": round(sum(lengths) / 1000, 1),
        "median_speed_kmh": round(statistics.median(speeds), 1),
        "zero_length_edges": int(sum(1 for x in lengths if x == 0)),
        "strongly_connected_node_share": round(len(biggest) / len(Gp.nodes), 4),
    }


def save_graph(Gp, path):
    """GraphML only (M0: pickle is not allowed in the data lake). Nodes keep only x and y to keep the file small."""
    import osmnx as ox

    for _, d in Gp.nodes(data=True):
        xy = {"x": d["x"], "y": d["y"]}
        d.clear()
        d.update(xy)
    ox.save_graphml(Gp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["drive", "walk"], default=None)
    args = ap.parse_args()

    cfg = load_config()
    rc, ov = cfg["road_graph"], cfg["overpass"]
    assert rc["format"] == "graphml", "only GraphML is allowed in the data lake (M0)"
    ext = "graphml"
    osm_utils.setup(ov["timeout_s"])
    import osmnx as ox

    ox.settings.max_query_area_size = rc["max_query_area_km2"] * 1000 * 1000
    poly, area = m1_utils.query_area(cfg["area"]["buffer_km"])
    print(f"run mode: {RUN_MODE} | area with buffer km2: {round(area.area / 1e6)} | output: {OUT / 'road_graph'}",
          flush=True)
    out = OUT / "road_graph"
    out.mkdir(parents=True, exist_ok=True)
    today = datetime.date.today()

    stats = {}
    for mode in ([args.only] if args.only else ["drive", "walk"]):
        G = download_graph(poly, mode, ov)
        G = add_travel_times(G, mode, rc)
        Gp, highway = finalize(G, mode)
        del G
        gc.collect()
        s = check(Gp, mode)
        s["most_common_highway_types"] = highway
        path = out / f"road_graph_{mode}.{ext}"
        save_graph(Gp, path)
        s["file_mb"] = round(path.stat().st_size / 1e6, 1)
        stats[mode] = s
        (out / f"stats_{mode}.json").write_text(json.dumps(s, indent=2), encoding="utf-8")
        print(mode, s, flush=True)
        del Gp
        gc.collect()

    files = [out / f"road_graph_{m}.{ext}" for m in ("drive", "walk")]
    if not all(f.exists() for f in files):
        print("only one graph exists so far: release files are written when both are there")
        return
    stats = {m: json.loads((out / f"stats_{m}.json").read_text(encoding="utf-8")) for m in ("drive", "walk")}

    combined = hashlib.sha256()
    for f in files:
        combined.update(sha256(f).encode())
    note_area = area_note(cfg["area"]["buffer_km"])
    product = {
        "dataset_id": "silver/network/road_graph", "owner_module": OWNER,
        "source_id": "OpenStreetMap via the Overpass API (osmnx graph_from_polygon, network_type drive and walk)",
        "crs": "EPSG:28992", "retrieval_date": today.isoformat(),
        "temporal_reference": f"OpenStreetMap snapshot {today.isoformat()} (Overpass API, osmnx)",
        "version": VERSION, "processing_version": PROCESSING_VERSION, "license": "ODbL 1.0",
        "notes": [
            "two graphs in one product: road_graph_drive (hospitals) and road_graph_walk (schools, parks); " + ODBL,
            note_area,
            "format: GraphML (a networkx MultiDiGraph, M0 decision); load it with osmnx.load_graphml(path, "
            "edge_dtypes={'length_m': float, 'speed_kmh': float, 'travel_time_s': float}) so that the numbers are floats",
            "edge attributes: length_m, speed_kmh, travel_time_s, mode; nodes keep only x and y in EPSG:28992",
            "drive speeds come from OSM maxspeed; missing values are imputed by osmnx from the other roads of the same "
            f"type, with a fallback of {rc['drive']['fallback_speed_kmh']} km/h; walk speed is constant at "
            f"{rc['walk']['speed_kmh']} km/h",
            "only the largest weakly connected component is kept (osmnx default); streets are simplified "
            "(intersections only); no turn restrictions or traffic",
            "checksum_sha256 is the SHA-256 of the two file checksums (drive then walk) written one after the other; "
            "the checksum of each file is in _manifest.json",
        ],
    }
    qa_report = {
        "dataset_id": "silver/network/road_graph", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {"status": "PASS", "crs": "EPSG:28992", "edge_attributes": "length_m, speed_kmh, travel_time_s, mode"},
        "stats": stats, "notes": [note_area],
    }
    write_release(out, files[0], product, qa_report)
    pj = json.loads((out / "product.json").read_text(encoding="utf-8"))
    pj["checksum_sha256"] = combined.hexdigest()
    (out / "product.json").write_text(json.dumps(pj, indent=2), encoding="utf-8")
    print(f"saved: {out}", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
