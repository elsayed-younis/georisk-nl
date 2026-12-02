"""Shared helpers for M3 (H3 fusion): paths, inputs, Golden Tile cells, release files."""
import datetime
import hashlib
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

DATA = ROOT / "data" / "m3"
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


def inputs_cfg():
    return yaml.safe_load((ROOT / "config" / "m3_inputs.yaml").read_text(encoding="utf-8"))


def vector_path(name):
    return IN / "vector" / name / inputs_cfg()["vector"][name]["file"]


def raster_path(name):
    return IN / "raster" / name / f"{name}.tif"


def source_run_ids():
    """dataset -> run_id actually used (read from the marker fetch_inputs.py wrote next to each file)."""
    out = {}
    for kind in ("vector", "raster"):
        for name in inputs_cfg()[kind]:
            marker = IN / kind / name / "_source.json"
            if marker.exists():
                out[name] = json.loads(marker.read_text())["run_id"]
    return out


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
