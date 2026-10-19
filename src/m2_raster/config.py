"""Shared constants for M2 raster pipeline."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

TARGET_CRS = "EPSG:28992"          # RD New, required by the team contract
MUNICIPALITY = "Utrecht"
DATA_DIR = Path("data/m2")
AOI_PATH = DATA_DIR / "utrecht_aoi_28992.geojson"
OUT_DIR = DATA_DIR / "silver"

GEE_PROJECT_ID = os.getenv("GEE_PROJECT_ID")
AZURE_SAS_URL = os.getenv("AZURE_SAS_URL")
AZURE_CONTAINER_SILVER = os.getenv("AZURE_CONTAINER_SILVER", "silver")

for d in (DATA_DIR, OUT_DIR):
    d.mkdir(parents=True, exist_ok=True)
