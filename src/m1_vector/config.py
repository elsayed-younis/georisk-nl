from pathlib import Path

# Project root = two levels above this file (src/m1_vector/config.py)
ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = ROOT / "data" / "m1"
AOI_PATH = DATA_DIR / "utrecht_aoi_28992.geojson"

MUNICIPALITY = "Utrecht"
TARGET_CRS = "EPSG:28992"