"""publish_m4.plan(): dry-run guards (no lake access)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m4_risk"))
import publish_m4 as pub  # noqa: E402
from m4_utils import PRODUCT, model_version  # noqa: E402


def release(tmp_path, status="PASS", mv=None, mode="sample"):
    (tmp_path / f"{pub.NAME}.parquet").write_bytes(b"x")
    (tmp_path / "product.json").write_text(json.dumps({"model_version": mv or model_version()}))
    (tmp_path / "qa_report.json").write_text(json.dumps({"checks": {"status": status}, "run_mode": mode}))
    return tmp_path


def test_plan_ok(tmp_path):
    files, prev, skip = pub.plan(release(tmp_path), [], supersede=False)
    assert len(files) == 3 and prev is None and skip is None


def test_never_uploads_twice(tmp_path):
    log = [{"requested": PRODUCT, "run_id": "r1"}]
    _, prev, skip = pub.plan(release(tmp_path), log, supersede=False)
    assert "ALREADY UPLOADED r1" in skip
    _, prev, skip = pub.plan(release(tmp_path), log, supersede=True)
    assert skip is None and prev["run_id"] == "r1"


def test_refuses_failed_qa(tmp_path):
    with pytest.raises(SystemExit, match="not publishable"):
        pub.plan(release(tmp_path, status="FAIL"), [], supersede=False)


def test_refuses_stale_model_version(tmp_path):
    with pytest.raises(SystemExit, match="model_version differs"):
        pub.plan(release(tmp_path, mv="0" * 16), [], supersede=False)


def test_refuses_missing_build(tmp_path):
    with pytest.raises(SystemExit, match="run build_risk.py first"):
        pub.plan(tmp_path, [], supersede=False)


def test_refuses_build_from_other_mode(tmp_path):
    with pytest.raises(SystemExit, match="rebuild in this mode"):
        pub.plan(release(tmp_path, mode="sample"), [], supersede=False, mode="prod")


def test_prod_upload_needs_confirm(monkeypatch):
    monkeypatch.setenv("RUN_MODE", "prod")
    monkeypatch.setattr(sys, "argv", ["publish_m4.py", "--upload"])
    with pytest.raises(SystemExit, match="--confirm-prod"):
        pub.main()


def test_bad_run_mode(monkeypatch):
    import m4_utils
    monkeypatch.setenv("RUN_MODE", "production")
    with pytest.raises(SystemExit, match="RUN_MODE"):
        m4_utils.run_mode()


def test_prod_fetch_stops_while_run_id_null(monkeypatch):
    """A mode whose master_table is not pinned stops before any lake access (the shipped config pins both now)."""
    import fetch_master
    monkeypatch.setenv("RUN_MODE", "prod")
    monkeypatch.setattr(sys, "argv", ["fetch_master.py"])
    unpinned = {"prod": {"master_table": {"product": "master/master_table", "run_id": None,
                                          "file": "master_table.parquet"}}}
    monkeypatch.setattr(fetch_master, "load_yaml", lambda name: unpinned)
    with pytest.raises(SystemExit, match="run_id is null"):
        fetch_master.main()
