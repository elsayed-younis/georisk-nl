"""Shared helpers for the M1 vector scripts (paths, checksum, release files, Golden Tile)."""
import datetime
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))        # so that `import common...` works from any script

DATA = ROOT / "data" / "m1"                   # inside data/, ignored by Git
OUT = DATA / "out"                            # where the scripts write their results
OWNER, VERSION, PROCESSING_VERSION = "M1", "v1", "m1_vector_v1"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def file_date(path):
    """Date a raw file was downloaded (file time)."""
    return datetime.date.fromtimestamp(Path(path).stat().st_mtime).isoformat()


def write_release(folder, data_file, product, qa_report):
    """Write product.json (with the checksum of the data file) and qa_report.json next to the data."""
    folder = Path(folder)
    product = {**product, "checksum_sha256": sha256(data_file), "qa_report_ref": "qa_report.json"}
    (folder / "product.json").write_text(json.dumps(product, indent=2), encoding="utf-8")
    (folder / "qa_report.json").write_text(json.dumps(qa_report, indent=2), encoding="utf-8")
    return product


def golden_tile():
    """The 12 contiguous H3 res 6 cells of M0's golden_cells(), as polygons in EPSG:28992."""
    import geopandas as gpd
    import h3
    from shapely.geometry import Polygon

    from common.tiles import golden_cells

    cells = golden_cells()
    polys = [Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(c)]) for c in cells]
    return gpd.GeoDataFrame({"h3_res6": cells}, geometry=polys, crs="EPSG:4326").to_crs(28992)
