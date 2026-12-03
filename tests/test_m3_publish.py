"""publish_m3 in prod (prod design step 5): dry run plans gold/master, uploads need --confirm-prod and a PASS
qa_report of the same run mode; nothing here touches the lake (lake.publish is replaced by a fake)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "m3_fusion"))
import publish_m3 as pub  # noqa: E402


def release(out, mode="prod", status="PASS", run_ids=None):
    for name, (_, data_name) in pub.PRODUCTS.items():
        d = out / name
        d.mkdir(parents=True, exist_ok=True)
        (d / data_name).write_bytes(b"PAR1")
        (d / "product.json").write_text(json.dumps({"source_run_ids": run_ids or {"buildings": "bld-run"}}))
        (d / "qa_report.json").write_text(json.dumps({"run_mode": mode, "checks": {"status": status}}))


@pytest.fixture
def prod(tmp_path, monkeypatch):
    monkeypatch.setattr(pub, "RUN_MODE", "prod")
    monkeypatch.setattr(pub, "OUT", tmp_path / "out")
    monkeypatch.setattr(pub, "LOG", tmp_path / "work" / "run_ids.json")
    return tmp_path


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["publish_m3.py", *args])
    pub.main()


def test_prod_dry_run_plans_gold_master(prod, monkeypatch, capsys):
    release(prod / "out")
    run(monkeypatch)
    out = capsys.readouterr().out
    for product in ("master/h3_cells", "master/master_table", "master/building_cell_map"):
        assert f"gold / {product}/run_id=<new>/" in out
    assert "samples/" not in out and "DRY RUN" in out
    assert not (prod / "work" / "run_ids.json").exists()


def test_prod_upload_needs_confirm(prod, monkeypatch):
    release(prod / "out")
    with pytest.raises(SystemExit, match="--confirm-prod"):
        run(monkeypatch, "--upload")


def test_prod_refuses_wrong_mode_or_failed_qa_or_local(prod, monkeypatch):
    release(prod / "out", mode="sample")
    with pytest.raises(SystemExit, match="run_mode='sample'"):
        run(monkeypatch)
    release(prod / "out", status="INCOMPLETE")
    with pytest.raises(SystemExit, match="prod needs PASS"):
        run(monkeypatch)
    with pytest.raises(SystemExit, match="sample only"):
        run(monkeypatch, "--allow-local-inputs")


def test_prod_upload_with_confirm_goes_to_prod_once(prod, monkeypatch, capsys):
    import common.lake as lake
    calls = []

    def fake_publish(container, product, files, owner, extra=None, run_mode=None):
        calls.append((container, product, run_mode))
        return {"product": product, "run_id": f"run{len(calls)}", "prefix": f"{container}/{product}/run_id=x/"}

    monkeypatch.setattr(lake, "publish", fake_publish)
    release(prod / "out")
    run(monkeypatch, "--only", "master_table", "--upload", "--confirm-prod")
    assert calls == [("gold", "master/master_table", "prod")]
    run(monkeypatch, "--only", "master_table", "--upload", "--confirm-prod")   # never twice
    assert len(calls) == 1 and "ALREADY UPLOADED" in capsys.readouterr().out


def test_sample_refuses_prod_release(tmp_path, monkeypatch):
    monkeypatch.setattr(pub, "OUT", tmp_path / "out")
    monkeypatch.setattr(pub, "LOG", tmp_path / "work" / "run_ids.json")
    release(tmp_path / "out", mode="prod")
    with pytest.raises(SystemExit, match="RUN_MODE='sample'"):
        run(monkeypatch)


def test_prod_upload_without_confirm_stops_before_reading_files():
    r = subprocess.run([sys.executable, "src/m3_fusion/publish_m3.py", "--upload"], cwd=ROOT,
                       env={**os.environ, "RUN_MODE": "prod"}, capture_output=True, text=True)
    assert r.returncode != 0 and "--confirm-prod" in r.stderr
