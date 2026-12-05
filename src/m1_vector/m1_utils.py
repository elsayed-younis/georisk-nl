"""Shared helpers for the M1 vector scripts (paths, checksum, release files, run mode, study area)."""
import datetime
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))        # so that `import common...` works from any script

# Run mode, as in M2/M3: set RUN_MODE=prod in the environment for the full Randstad.
# Default is sample (Golden Tile), so every existing command keeps working unchanged.
RUN_MODE = os.environ.get("RUN_MODE", "sample").strip().lower()
if RUN_MODE not in ("sample", "prod"):
    raise SystemExit(f"RUN_MODE must be 'sample' or 'prod', not {RUN_MODE!r}")

DATA = ROOT / "data" / "m1"                   # inside data/, ignored by Git
MODE_DATA = DATA if RUN_MODE == "sample" else DATA / "prod"   # prod keeps its own bronze/out/work
OUT = MODE_DATA / "out"                       # where the scripts write their results
AOI_FILE = DATA / "out" / "aoi_randstad_land" / "randstad_land.parquet"   # built once by build_aoi.py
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


def randstad_land():
    """silver/aoi/randstad_land (ADR-017, 4 provinces, land only), as built by build_aoi.py, in EPSG:28992."""
    import geopandas as gpd

    if not AOI_FILE.exists():
        raise SystemExit(f"{AOI_FILE} is missing: run src/m1_vector/build_aoi.py first")
    return gpd.read_parquet(AOI_FILE).to_crs(28992)


def study_area():
    """The area of the current run mode: Golden Tile (sample) or Randstad land (prod)."""
    return golden_tile() if RUN_MODE == "sample" else randstad_land()


def area_note(buffer_km):
    """One line for product.json / qa_report.json that says which area a run covers."""
    if RUN_MODE == "sample":
        return ("area: Golden Tile (12 contiguous H3 res 6 cells around Utrecht) buffered by "
                f"{buffer_km} km, so services just outside the tile count; sample, not the full Randstad")
    return ("area: silver/aoi/randstad_land (Noord-Holland, Zuid-Holland, Utrecht, Flevoland, land only, "
            f"ADR-017) buffered by {buffer_km} km, so services just outside the AOI count (M3 decision D2)")


def query_area(buffer_km):
    """(polygon in EPSG:4326 to send to Overpass, exact buffered area in EPSG:28992) for the current run mode.

    prod: the Randstad outline follows the coast and has thousands of vertices, which makes every Overpass
    query slow, so Overpass gets a simpler shape that is slightly bigger (+500 m, simplified by 250 m, so it
    still covers the whole area). Results must still be clipped to the exact area (the second value).
    """
    import geopandas as gpd

    area = study_area().geometry.union_all().buffer(buffer_km * 1000)
    ask = area if RUN_MODE == "sample" else area.buffer(500).simplify(250)
    return gpd.GeoSeries([ask], crs=28992).to_crs(4326).iloc[0], area


PROD_MARGIN_M = 500   # prod margin for the per-cell layers: an H3 res 9 cell is about 400 m across


def coverage_area():
    """Area (one shapely geometry, EPSG:28992) for the per-cell layers: buildings and population_100m.

    sample: the Golden Tile (its res 9 cells lie fully inside it).
    prod:   Randstad land + PROD_MARGIN_M, so that an H3 res 9 cell that crosses the AOI border still gets all
            its buildings and squares (M3 keeps every cell that overlaps the AOI).
    """
    area = study_area().geometry.union_all()
    return area if RUN_MODE == "sample" else area.buffer(PROD_MARGIN_M)


def coverage_note():
    if RUN_MODE == "sample":
        return "Golden Tile sample (12 contiguous H3 res 6 cells around Utrecht), not the full Randstad"
    return ("prod: silver/aoi/randstad_land (4 provinces, land only, ADR-017) + "
            f"{PROD_MARGIN_M} m, so that H3 res 9 cells on the AOI border are complete")
