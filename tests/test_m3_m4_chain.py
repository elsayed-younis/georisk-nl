"""M3 -> M4 chain runner and the pre-publish M4 check on a local master table. Nothing here touches the lake or
runs a build: subprocess.run is replaced by a recorder."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "m3_fusion"))
sys.path.insert(0, str(ROOT / "src" / "m4_risk"))
import fetch_master  # noqa: E402
import publish_m4  # noqa: E402
import run_pipeline as rp  # noqa: E402
from m4_utils import model_version  # noqa: E402


@pytest.fixture
def chain(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(rp.subprocess, "run", lambda cmd, **kw: calls.append([Path(cmd[1]).name, *cmd[2:]]))
    monkeypatch.setattr(rp, "DATA", tmp_path / "m3")
    monkeypatch.setattr(rp, "OUT", tmp_path / "m3" / "out")
    monkeypatch.setattr(rp, "M4_DATA", tmp_path / "m4")
    return calls, tmp_path


def qa(tmp, m3="PASS", m4="PASS", table=b"PAR1-new", checked=None):
    """Release folders of a check stage: M4 was built on the master table `checked` (default: the current one)."""
    m3d, m4d = tmp / "m3" / "out" / "master_table", tmp / "m4" / "out" / "final_livability_table"
    for d, st in ((m3d, m3), (m4d, m4)):
        d.mkdir(parents=True, exist_ok=True)
        (d / "qa_report.json").write_text(json.dumps({"checks": {"status": st}}))
    (m3d / "master_table.parquet").write_bytes(table)
    sha = rp.sha256(m3d / "master_table.parquet")[:12] if checked is None else checked
    (m4d / "product.json").write_text(json.dumps({"source_run_ids": {"master_table": f"local:{sha}"}}))


def test_check_stage_uploads_nothing(chain):
    calls, _ = chain
    rp.main([])
    assert [c[0] for c in calls] == ["fetch_inputs.py", "build_cells.py", "build_master.py", "publish_m3.py",
                                     "fetch_master.py", "build_risk.py", "report_m4.py"]
    assert calls[3] == ["publish_m3.py"] and calls[4] == ["fetch_master.py", "--local"]     # dry run, local table
    assert not any("--upload" in c for c in calls)


def test_upload_needs_pass_on_both_and_uses_the_published_run(chain, monkeypatch):
    calls, tmp = chain
    qa(tmp, m4="FAIL")
    with pytest.raises(SystemExit, match="upload refused: QA is not PASS"):
        rp.main(["--upload"])
    assert not any("--upload" in c for c in calls)            # the check stage ran, nothing went up
    calls.clear()
    qa(tmp)
    (tmp / "m3" / "work").mkdir(parents=True)
    (tmp / "m3" / "work" / "run_ids.json").write_text(json.dumps(
        [{"requested": "master/h3_cells", "run_id": "cells-run"},
         {"requested": "master/master_table", "run_id": "old-run"},
         {"requested": "master/master_table", "run_id": "new-run"}]))
    # M4 PASS, but checked on an older master table: refused
    qa(tmp, checked="0" * 12)
    with pytest.raises(SystemExit, match="M4 was checked on 'local:000000000000'"):
        rp.main(["--upload", "--only", "m3_publish"])
    assert calls == []
    qa(tmp)
    rp.main(["--upload", "--supersede", "--m3-only", "master_table"])
    up = calls[7:]
    assert up[0] == ["publish_m3.py", "--upload", "--supersede", "--only", "master_table"]
    assert up[1] == ["fetch_master.py", "--run-id", "new-run"]
    assert [c[0] for c in up[2:]] == ["build_risk.py", "report_m4.py", "publish_m4.py"]
    assert up[-1] == ["publish_m4.py", "--upload", "--supersede"]
    assert json.loads((tmp / "m3" / "work" / "chain_run_ids.json").read_text())["m3"][-1]["run_id"] == "new-run"


def test_prod_and_flag_rules(chain, monkeypatch, capsys):
    calls, _ = chain
    with pytest.raises(SystemExit, match="--confirm-prod requires --upload"):
        rp.main(["--confirm-prod"])
    with pytest.raises(SystemExit, match="need --upload"):
        rp.main(["--only", "m3_publish"])
    with pytest.raises(SystemExit, match="unknown steps"):
        rp.main(["--only", "m5"])
    monkeypatch.setattr(rp, "RUN_MODE", "prod")
    with pytest.raises(SystemExit, match="add --confirm-prod"):
        rp.main(["--upload"])
    with pytest.raises(SystemExit, match="sample only"):
        rp.main(["--allow-local-inputs"])
    assert calls == []
    rp.main(["--upload", "--confirm-prod", "--dry-run"])       # prints the plan, runs nothing, needs no files
    out = capsys.readouterr().out
    assert calls == [] and "publish_m3.py --upload --confirm-prod" in out and "<master_table run_id>" in out
    rp.main(["--only", "m3_master", "m4_local", "m4_build"])
    assert [c[0] for c in calls] == ["build_master.py", "fetch_master.py", "build_risk.py"]


def test_fetch_master_local_is_marked_and_not_publishable(tmp_path, monkeypatch):
    src = tmp_path / "data" / "m3" / "out" / "master_table"
    src.mkdir(parents=True)
    (src / "master_table.parquet").write_bytes(b"PAR1-local")
    (src / "product.json").write_text("{}")
    (src / "qa_report.json").write_text(json.dumps({"run_mode": "sample"}))
    monkeypatch.setattr(fetch_master, "ROOT", tmp_path)
    monkeypatch.setattr(fetch_master, "paths", lambda mode: (tmp_path / "in", tmp_path / "out", tmp_path / "work"))
    monkeypatch.setenv("RUN_MODE", "sample")
    monkeypatch.setattr(sys, "argv", ["fetch_master.py", "--local"])
    fetch_master.main()
    marker = json.loads((tmp_path / "in" / "master_table" / "_source.json").read_text())
    assert marker["run_id"].startswith("local:") and marker["run_mode"] == "sample"
    assert (tmp_path / "in" / "master_table" / "master_table.parquet").read_bytes() == b"PAR1-local"
    # a table built in the other mode is refused
    monkeypatch.setenv("RUN_MODE", "prod")
    (tmp_path / "data" / "m3" / "prod" / "out").mkdir(parents=True)
    src.rename(tmp_path / "data" / "m3" / "prod" / "out" / "master_table")
    with pytest.raises(SystemExit, match="rebuild in this mode"):
        fetch_master.main()
    monkeypatch.setattr(sys, "argv", ["fetch_master.py", "--local", "--run-id", "x"])
    with pytest.raises(SystemExit, match="exclude each other"):
        fetch_master.main()

    # publish_m4 refuses a release built on the local table
    out = tmp_path / "rel"
    out.mkdir()
    (out / f"{publish_m4.NAME}.parquet").write_bytes(b"x")
    (out / "qa_report.json").write_text(json.dumps({"checks": {"status": "PASS"}, "run_mode": "sample"}))
    (out / "product.json").write_text(json.dumps({"model_version": model_version(),
                                                  "source_run_ids": {"master_table": marker["run_id"]}}))
    with pytest.raises(SystemExit, match="built on a local master table"):
        publish_m4.plan(out, [], supersede=False)
