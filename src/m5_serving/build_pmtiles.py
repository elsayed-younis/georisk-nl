import os
import subprocess
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parents[2]
TILES_DIR = ROOT / "outputs" / "tiles"

PG_HOST = os.getenv("POSTGRES_HOST", "postgis")
PG_PORT = os.getenv("POSTGRES_PORT", "5432")
PG_DB = os.getenv("POSTGRES_DB", "georisk")
PG_USER = os.getenv("API_READER_USER", "api_reader")
PG_PASS = os.getenv("API_READER_PASSWORD", "api_reader_dev_pw")

PG_DSN = f"PG:host={PG_HOST} port={PG_PORT} dbname={PG_DB} user={PG_USER} password={PG_PASS}"

CELLS_SQL = """
SELECT
    c.h3_id,
    s.livability_score,
    s.risk_class,
    s.flood_domain_score,
    (
        SELECT AVG(v) FROM (VALUES (s.lst_mean_c_score), (s.imperv_frac_score), (s.canopy_fraction_score)) AS t(v)
        WHERE v IS NOT NULL
    ) AS heat_domain_score,
    (
        SELECT AVG(v) FROM (VALUES (s.no2_ugm3_score), (s.pm25_ugm3_score)) AS t(v)
        WHERE v IS NOT NULL
    ) AS air_domain_score,
    (
        SELECT AVG(v) FROM (VALUES (s.svc_hospital_m_score), (s.pop_share_within_15min_score)) AS t(v)
        WHERE v IS NOT NULL
    ) AS access_domain_score,
    (
        SELECT AVG(v) FROM (VALUES (s.ndvi_mean_score), (s.green_m2_per_capita_score)) AS t(v)
        WHERE v IS NOT NULL
    ) AS green_domain_score,
    c.geom_4326
FROM cells c
JOIN scores s ON s.h3_id = c.h3_id
ORDER BY c.h3_id
"""


def build_cells_pmtiles() -> Path:
    TILES_DIR.mkdir(parents=True, exist_ok=True)
    out_path = TILES_DIR / "cells.pmtiles"
    if out_path.exists():
        out_path.unlink()

    cmd = [
        "ogr2ogr",
        "-f", "PMTiles",
        str(out_path),
        PG_DSN,
        "-sql", CELLS_SQL,
        "-nln", "cells",
        "-t_srs", "EPSG:4326",
        "-dsco", "MINZOOM=8",
        "-dsco", "MAXZOOM=14",
    ]
    subprocess.run(cmd, check=True)
    size_kb = out_path.stat().st_size / 1024
    print(f"Generated {out_path} ({size_kb:.1f} KB)")

    # Verify feature count via ogrinfo
    info = subprocess.run(
        ["ogrinfo", "-so", "-al", str(out_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    print(info.stdout)
    return out_path


def main() -> None:
    build_cells_pmtiles()
    if not os.getenv("AZURE_SAS_SILVER"):
        print("NOTE: AZURE_SAS_SILVER not set yet — skipping buildings.pmtiles for now.")


if __name__ == "__main__":
    main()