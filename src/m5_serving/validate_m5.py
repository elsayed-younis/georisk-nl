import json
import os
import subprocess
from pathlib import Path

import httpx
import pandas as pd
import yaml
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()

ROOT = Path(__file__).resolve().parents[2]
RELEASE_PATH = ROOT / "release.json"
THRESHOLDS_PATH = ROOT / "config" / "thresholds.yaml"
CACHE_DIR = ROOT / "outputs" / "m5_cache"
TILES_DIR = ROOT / "outputs" / "tiles"

PG_HOST = os.getenv("POSTGRES_HOST", "postgis")
PG_PORT = os.getenv("POSTGRES_PORT", "5432")
PG_DB = os.getenv("POSTGRES_DB", "georisk")
API_USER = os.getenv("API_READER_USER", "api_reader")
API_PASS = os.getenv("API_READER_PASSWORD", "api_reader_dev_pw")
DB_URL = f"postgresql+psycopg2://{API_USER}:{API_PASS}@{PG_HOST}:{PG_PORT}/{PG_DB}"
API_URL = "http://localhost:8000"


def run_validation() -> None:
    release = json.loads(RELEASE_PATH.read_text(encoding="utf-8"))
    thresholds = yaml.safe_load(THRESHOLDS_PATH.read_text(encoding="utf-8"))
    engine = create_engine(DB_URL)

    # 1. Gold parquet counts & 08ba check
    s_info = release["products"]["final_livability_table"]
    gold_df = pd.read_parquet(
        CACHE_DIR / "final_livability_table" / f"run_id={s_info['run_id']}" / s_info["file"]
    )
    assert len(gold_df) == 4116, f"Gold count={len(gold_df)}"
    assert (gold_df["model_version"] == "cad694784ec4468b").all()

    # 2. PostGIS counts & no 08ba
    with engine.connect() as conn:
        for tbl in ("cells", "scores", "v_bi_cells"):
            cnt = conn.execute(text(f"SELECT COUNT(*) FROM {tbl};")).scalar()
            assert cnt == 4116, f"{tbl} count={cnt}"
        bad_runs = conn.execute(
            text("SELECT COUNT(*) FROM scores WHERE run_id LIKE '%08ba%';")
        ).scalar()
        assert bad_runs == 0, "Found superseded 08ba in scores!"
        unk_db = conn.execute(
            text("SELECT COUNT(*) FROM scores WHERE risk_class = 'unknown';")
        ).scalar()
        unk_null = conn.execute(
            text("SELECT COUNT(*) FROM scores WHERE risk_class = 'unknown' AND livability_score IS NULL;")
        ).scalar()
        assert unk_db == int((gold_df["risk_class"] == "unknown").sum())
        assert unk_null == int(((gold_df["risk_class"] == "unknown") & gold_df["livability_score"].isna()).sum())

    # 3. PMTiles unique h3_id count
    ogr = subprocess.run(
        ["ogrinfo", "-q", str(TILES_DIR / "cells.pmtiles"), "-sql", "SELECT COUNT(DISTINCT h3_id) AS n FROM cells"],
        capture_output=True, text=True, check=True,
    )
    assert "4116" in ogr.stdout, f"PMTiles count mismatch:\n{ogr.stdout}"

    # 4. API parity + 10-cell spot check
    meta = httpx.get(f"{API_URL}/meta", timeout=10).json()
    assert meta["model_version"] == "cad694784ec4468b"
    api_cells = httpx.get(f"{API_URL}/cells?limit=5000", timeout=20).json()
    assert api_cells["count"] == 4116

    sample = gold_df.sample(10, random_state=7)
    for _, row in sample.iterrows():
        c = httpx.get(f"{API_URL}/cells/{row['h3_id']}", timeout=10).json()
        assert c["risk_class"] == row["risk_class"]
        if pd.isna(row["livability_score"]):
            assert c["livability_score"] is None
        else:
            assert abs(c["livability_score"] - float(row["livability_score"])) < 1e-6

    # 5. Design tokens & Power BI theme parity
    tokens = json.loads((ROOT / "src" / "m5_dashboard" / "tokens.json").read_text(encoding="utf-8"))
    theme = json.loads((ROOT / "src" / "m5_dashboard" / "georisk.theme.json").read_text(encoding="utf-8"))
    for cls, color in thresholds["colors"].items():
        assert tokens["risk_colors"][cls] == color
        assert color in theme["dataColors"]
    assert "pluvial screening proxy (not hydrodynamic)" in tokens["labels"]["flood_domain"]

    print(
        f"TASK 6 E2E VALIDATION PASSED: 4116 cells across Gold/PostGIS/PMTiles/API, "
        f"10-cell spot check exact, unknown={unk_db} (NULL preserved), no 08ba, tokens/theme parity OK."
    )


if __name__ == "__main__":
    run_validation()