"""Shared helpers for M4 (risk & livability): paths, configs, model version, release files."""
import datetime
import hashlib
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

CONFIG = ROOT / "config"
DATA = ROOT / "data" / "m4"
OWNER, VERSION, PROCESSING_VERSION = "M4", "v1", "m4_risk_v1"
PRODUCT = "risk/final_livability_table"
MODES = ("sample", "prod")


def run_mode():
    """RUN_MODE from the shell, else .env, else sample (shell value wins, same rule as M3)."""
    import os

    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
    mode = os.getenv("RUN_MODE", "sample").strip().lower()
    if mode not in MODES:
        raise SystemExit(f"RUN_MODE={mode!r}: expected one of {MODES}")
    return mode


def paths(mode):
    """(in, out, work) folders: sample = data/m4/..., prod = data/m4/prod/... (never mixed)."""
    base = DATA if mode == "sample" else DATA / "prod"
    return base / "in", base / "out", base / "work"


def lake_prefix(product, mode, run_id):
    return f"{'samples/' if mode == 'sample' else ''}{product}/run_id={run_id}/"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def load_yaml(name, config_dir=CONFIG):
    return yaml.safe_load((Path(config_dir) / name).read_text(encoding="utf-8"))


def model_version(config_dir=CONFIG):
    """SCHEMA 4.1: hash of config/scoring.yaml (raw bytes, so any edit changes it)."""
    return sha256(Path(config_dir) / "scoring.yaml")[:16]


def write_release(folder, data_file, product, qa_report):
    folder = Path(folder)
    product = {**product, "checksum_sha256": sha256(data_file), "qa_report_ref": "qa_report.json"}
    (folder / "product.json").write_text(json.dumps(product, indent=2), encoding="utf-8")
    (folder / "qa_report.json").write_text(json.dumps(qa_report, indent=2, default=str), encoding="utf-8")
    return product
