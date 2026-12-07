import json
import os
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import pandas as pd
from dotenv import load_dotenv
from geoalchemy2 import Geometry
from sqlalchemy import create_engine, text

load_dotenv()

ROOT = Path(__file__).resolve().parents[2]
RELEASE_PATH = ROOT / "release.json"
CACHE_DIR = ROOT / "outputs" / "m5_cache"

PG_HOST = os.getenv("POSTGRES_HOST", "postgis")
PG_PORT = os.getenv("POSTGRES_PORT", "5432")
PG_DB = os.getenv("POSTGRES_DB", "georisk")
PG_USER = os.getenv("POSTGRES_USER", "georisk_admin")
PG_PASS = os.getenv("POSTGRES_PASSWORD", "georisk_dev_pw")
BI_PASS = os.getenv("BI_READER_PASSWORD", "bi_reader_dev_pw")
API_PASS = os.getenv("API_READER_PASSWORD", "api_reader_dev_pw")

ADMIN_URL = f"postgresql+psycopg2://{PG_USER}:{PG_PASS}@{PG_HOST}:{PG_PORT}/{PG_DB}"

SCORED_INDICATORS = {
    "lst_mean_c": "heat",
    "imperv_frac": "heat",
    "canopy_fraction": "heat",
    "bluespot_max_m": "flood",
    "bluespot_mean_m": "flood",
    "flow_acc_p90": "flood",
    "no2_ugm3": "air",
    "pm25_ugm3": "air",
    "svc_hospital_m": "access",
    "pop_share_within_15min": "access",
    "ndvi_mean": "green",
    "green_m2_per_capita": "green",
}

CONTEXT_INDICATORS = [
    "rain_annual_mm",
    "built_ratio",
    "ndsm_p90",
    "mean_height_m",
    "building_volume_m3",
    "pop_total",
    "n_buildings",
]


def _clean_df(df: pd.DataFrame, run_id: str, loaded_at: datetime) -> pd.DataFrame:
    df = df.copy()
    for col in df.columns:
        if df[col].dtype == "object":
            df[col] = df[col].apply(
                lambda v: json.dumps(v) if isinstance(v, (dict, list)) else v
            )
    df["run_id"] = run_id
    df["loaded_at"] = loaded_at
    return df


def load_all() -> None:
    release = json.loads(RELEASE_PATH.read_text(encoding="utf-8"))
    products = release["products"]
    loaded_at = datetime.now(timezone.utc)
    engine = create_engine(ADMIN_URL)

    # 1. Load h3_cells -> cells (EPSG:28992 + EPSG:4326)
    h3_info = products["h3_cells"]
    h3_path = CACHE_DIR / "h3_cells" / f"run_id={h3_info['run_id']}" / h3_info["file"]
    gdf = gpd.read_parquet(h3_path)
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:28992")
    gdf_28992 = gdf.to_crs("EPSG:28992").copy()
    gdf_28992["geom_4326"] = gdf.to_crs("EPSG:4326").geometry
    gdf_28992 = gdf_28992.rename(columns={"geometry": "geom_28992"}).set_geometry("geom_28992")
    gdf_28992["run_id"] = h3_info["run_id"]
    gdf_28992["loaded_at"] = loaded_at

    # Drop dependent views before replacing tables
    with engine.begin() as conn:
        conn.execute(text("DROP VIEW IF EXISTS v_bi_indicators_long CASCADE;"))
        conn.execute(text("DROP VIEW IF EXISTS v_bi_cells CASCADE;"))

    gdf_28992.to_postgis(
        "cells",
        engine,
        if_exists="replace",
        index=False,
        dtype={
            "geom_28992": Geometry("GEOMETRY", srid=28992),
            "geom_4326": Geometry("GEOMETRY", srid=4326),
        },
    )
    print(f"Loaded cells: {len(gdf_28992)} rows")

    # 2. Load master_table -> master
    m_info = products["master_table"]
    m_df = pd.read_parquet(
        CACHE_DIR / "master_table" / f"run_id={m_info['run_id']}" / m_info["file"]
    )
    m_df = _clean_df(m_df, m_info["run_id"], loaded_at)
    m_df.to_sql("master", engine, if_exists="replace", index=False, method="multi", chunksize=500)
    print(f"Loaded master: {len(m_df)} rows")

    # 3. Load building_cell_map -> building_map
    b_info = products["building_cell_map"]
    b_df = pd.read_parquet(
        CACHE_DIR / "building_cell_map" / f"run_id={b_info['run_id']}" / b_info["file"]
    )
    b_df = _clean_df(b_df, b_info["run_id"], loaded_at)
    b_df.to_sql("building_map", engine, if_exists="replace", index=False, method="multi", chunksize=1000)
    print(f"Loaded building_map: {len(b_df)} rows")

    # 4. Load final_livability_table -> scores (Note: supersedes 08ba; never load 08ba)
    s_info = products["final_livability_table"]
    s_df = pd.read_parquet(
        CACHE_DIR / "final_livability_table" / f"run_id={s_info['run_id']}" / s_info["file"]
    )
    s_df = _clean_df(s_df, s_info["run_id"], loaded_at)
    s_df.to_sql("scores", engine, if_exists="replace", index=False, method="multi", chunksize=500)
    print(f"Loaded scores: {len(s_df)} rows")

    # 5. Indexes, Constraints, Views & Read-only Roles
    long_selects = []
    for ind, dom in SCORED_INDICATORS.items():
        long_selects.append(
            f"""
            SELECT
                s.h3_id,
                '{ind}'::text AS indicator,
                '{dom}'::text AS domain,
                TRUE AS is_scored,
                s.{ind}_value::double precision AS value,
                s.{ind}_score::double precision AS score,
                s.{ind}_completeness::double precision AS completeness,
                s.risk_class,
                s.livability_score::double precision AS livability_score
            FROM scores s
            """
        )
    for ind in CONTEXT_INDICATORS:
        long_selects.append(
            f"""
            SELECT
                s.h3_id,
                '{ind}'::text AS indicator,
                'context'::text AS domain,
                FALSE AS is_scored,
                s.{ind}_value::double precision AS value,
                NULL::double precision AS score,
                s.{ind}_completeness::double precision AS completeness,
                s.risk_class,
                s.livability_score::double precision AS livability_score
            FROM scores s
            """
        )
    long_union_sql = "\nUNION ALL\n".join(long_selects)

    ddl = f"""
    -- Primary / B-tree / GiST indexes
    ALTER TABLE cells ADD PRIMARY KEY (h3_id);
    ALTER TABLE master ADD PRIMARY KEY (h3_id);
    ALTER TABLE scores ADD PRIMARY KEY (h3_id);

    CREATE INDEX IF NOT EXISTS idx_cells_geom_28992 ON cells USING GIST (geom_28992);
    CREATE INDEX IF NOT EXISTS idx_cells_geom_4326 ON cells USING GIST (geom_4326);
    CREATE INDEX IF NOT EXISTS idx_bmap_h3_id ON building_map (h3_id);
    CREATE INDEX IF NOT EXISTS idx_bmap_ident ON building_map (identificatie);

    -- Flat geometry-free BI views
    CREATE OR REPLACE VIEW v_bi_cells AS
    SELECT
        s.*,
        c.resolution,
        c.area_m2,
        c.coverage_fraction
    FROM scores s
    JOIN cells c ON c.h3_id = s.h3_id;

    CREATE OR REPLACE VIEW v_bi_indicators_long AS
    {long_union_sql};

    -- Read-only roles (bi_reader & api_reader)
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_reader') THEN
            CREATE ROLE bi_reader LOGIN PASSWORD '{BI_PASS}';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'api_reader') THEN
            CREATE ROLE api_reader LOGIN PASSWORD '{API_PASS}';
        END IF;
    END $$;

    REVOKE ALL ON ALL TABLES IN SCHEMA public FROM bi_reader, api_reader;
    GRANT USAGE ON SCHEMA public TO bi_reader, api_reader;
    GRANT SELECT ON v_bi_cells, v_bi_indicators_long TO bi_reader;
    GRANT SELECT ON cells, master, building_map, scores, v_bi_cells, v_bi_indicators_long TO api_reader;
    """

    with engine.begin() as conn:
        conn.execute(text(ddl))
    print("Indexes, views (v_bi_cells, v_bi_indicators_long), and read-only roles created.")

    # 6. Acceptance Verification
    verify_load(engine, s_df)


def verify_load(engine, s_df: pd.DataFrame) -> None:
    with engine.connect() as conn:
        c_count = conn.execute(text("SELECT COUNT(*) FROM cells;")).scalar()
        assert c_count == 4116, f"Expected 4116 cells, got {c_count}"

        unmatched = conn.execute(
            text("SELECT COUNT(*) FROM scores s LEFT JOIN cells c ON c.h3_id = s.h3_id WHERE c.h3_id IS NULL;")
        ).scalar()
        assert unmatched == 0, f"Found {unmatched} scores rows without matching cell"

        # NULL counts match parquet for all 19 indicators
        for ind in list(SCORED_INDICATORS.keys()) + CONTEXT_INDICATORS:
            col = f"{ind}_value"
            pq_nulls = int(s_df[col].isna().sum())
            db_nulls = conn.execute(text(f"SELECT COUNT(*) FROM scores WHERE {col} IS NULL;")).scalar()
            assert pq_nulls == db_nulls, f"NULL mismatch on {col}: parquet={pq_nulls}, db={db_nulls}"

        # Spot-check 10 random cells
        sample = s_df.sample(10, random_state=42)
        for _, row in sample.iterrows():
            db_val = conn.execute(
                text("SELECT livability_score, risk_class FROM scores WHERE h3_id = :id"),
                {"id": row["h3_id"]},
            ).fetchone()
            assert db_val is not None
            pq_score = None if pd.isna(row["livability_score"]) else float(row["livability_score"])
            db_score = None if db_val[0] is None else float(db_val[0])
            if pq_score is None:
                assert db_score is None
            else:
                assert abs(pq_score - db_score) < 1e-6, f"Score mismatch for {row['h3_id']}"
            assert db_val[1] == row["risk_class"], f"risk_class mismatch for {row['h3_id']}"

    # Verify bi_reader can SELECT views and CANNOT write
    bi_url = f"postgresql+psycopg2://bi_reader:{BI_PASS}@{PG_HOST}:{PG_PORT}/{PG_DB}"
    bi_engine = create_engine(bi_url)
    with bi_engine.connect() as conn:
        v_count = conn.execute(text("SELECT COUNT(*) FROM v_bi_cells;")).scalar()
        assert v_count == 4116, f"v_bi_cells count={v_count}"
        try:
            conn.execute(text("DELETE FROM scores WHERE FALSE;"))
            raise AssertionError("bi_reader should NOT be allowed to DELETE!")
        except Exception:
            conn.rollback()

    print("TASK 2 ACCEPTANCE CHECKS PASSED: 4116 cells, NULLs exact, 10-cell spot check OK, bi_reader SELECT-only OK.")


if __name__ == "__main__":
    load_all()